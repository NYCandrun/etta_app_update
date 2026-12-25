"""Flow tests of the shared learner record (docs/design/SYNC.md, section 11.1): whole sittings
played through `sync next` by the tutor of tests/sync_driver.py against the stand-in store of
tests/sync_fake_store.py.

Each test makes real Etta folders with the engine's own commands (init, note, quizzes, a chart
the learner drew), links them to a record in the page, and lets one or two devices load and
save the way a tutor would, step by printed step. What is checked is what matters to the
learner: every device ends up holding the same record, nothing recorded is lost, the store is
never left damaged, and the learner is told plainly what was and was not saved.
"""

import copy
import hashlib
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

from ettalib import constants as C  # noqa: E402
from ettalib import partkeys, replay, replayaside, shape, store, sync, synccmds, syncids, syncjoin  # noqa: E402
from ettalib import syncload, syncpack, syncsave, syncstate  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402
import sync_driver as D  # noqa: E402
from sync_fake_store import FakeStore  # noqa: E402
from ettalib import quizflow  # noqa: E402
from test_quizflow_support import CUR, answers_for, standard_quiz  # noqa: E402


def carried(home):
    """{path: SHA-256} of every file the record carries, the views left out (each device draws
    its own dashboard)."""
    out = {}
    for key, entries in partkeys.carried_files(home)["parts"].items():
        if key == partkeys.VIEWS:
            continue
        for entry in entries:
            with open(os.path.join(home, *entry["path"].split("/")), "rb") as handle:
                out[entry["path"]] = hashlib.sha256(handle.read()).hexdigest()
    return out


def notes_of(home):
    return [event["payload"].get("text") for event in D.events(home) if event["type"] == "note"]


def head_of(fake, rec):
    found = fake.document(syncids.head_path(rec))
    return syncpack.read_head(found["data"], rec=rec) if found else None


class Stopped(BaseException):
    """The process was stopped at this point: not an error any engine code catches."""


class FlowTest(unittest.TestCase):
    """A learner, Ada, whose computer folder is linked to a record in the page and saved once."""

    store_options = {}

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-syncflow-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = FakeStore(**self.store_options)
        self.addCleanup(self.fake.close)
        self.start = self.fake.now()
        self.home = D.new_learner(os.path.join(self.tmp, "Etta"), "Ada", self.start)
        D.link_new(self.home, self.fake.slug, "computer", self.start)
        self.rec = syncstate.read_link(self.home)["rec"]
        self.computer = D.Tutor(self.fake, self.fake.default, home=self.home, now=self.at(1))
        self.assertEqual(self.computer.next()["step"], "ready")
        self.sandbox = os.path.join(self.tmp, "sandbox")
        os.makedirs(self.sandbox)

    def at(self, minutes=0, days=0):
        return self.start + timedelta(days=days, minutes=minutes)

    def phone(self, name="phone", when=None, **options):
        """A claude.ai chat on another device: its tools, and a tutor with no working copy yet."""
        surface = self.fake.surface(name, **options)
        return D.Tutor(self.fake, surface, kind="chat", now=when or self.at(60), choose="Ada")

    def note_and_save(self, tutor, text, when):
        """A note recorded on a device, and the save its reply carries."""
        tutor.now = when
        D.note(tutor.home, text, when)
        field, last = tutor.save_recorded()
        self.assertIsInstance(field, dict, field)
        self.assertEqual(last["step"], "ready", tutor.steps[-3:])
        return last

    def assertSameRecord(self, *homes):
        first = carried(homes[0])
        for other in homes[1:]:
            self.assertEqual(first, carried(other))

    def assertStoreHolds(self, home):
        """A fresh chat loading the record now gets exactly what `home` holds."""
        reader = self.phone("reader-%d" % len(self.fake.surfaces), when=self.at(600))
        reader.choose = "Ada"
        self.assertEqual(reader.start(slug=self.fake.slug, root=os.path.join(self.tmp, "reader-%d"
                                                                             % len(self.fake.surfaces)))["step"],
                         "ready")
        self.assertSameRecord(home, reader.home)
        return reader


# --- loading ------------------------------------------------------------------------------------------

class Loading(FlowTest):

    def test_a_fresh_chat_loads_the_whole_record_into_its_working_copy(self):
        D.quiz(self.home, self.at(5))
        D.chart(self.home, "parabola", "y = x squared", self.at(8))
        self.note_and_save(self.computer, "Ask about vectors next time.", self.at(10))
        phone = self.phone()
        ready = phone.start(slug=self.fake.slug, root=self.sandbox)
        self.assertEqual(ready["step"], "ready")
        self.assertEqual(phone.home, os.path.join(self.sandbox, syncstate.RECORDS_DIR, self.rec))
        self.assertSameRecord(self.home, phone.home)
        self.assertEqual(D.events(self.home), D.events(phone.home))
        link = syncstate.read_link(phone.home)
        self.assertEqual((link["slug"], link["rec"]), (self.fake.slug, self.rec))
        self.assertNotEqual(link["device"], syncstate.read_link(self.home)["device"])
        self.assertEqual(sync.status_brief(phone.home), {"linked": True, "unsaved": False, "unknown_outcome": False})
        # One listing of the learners in the page, and one of the record's documents.
        self.assertEqual([entry["tool"] for entry in self.fake.calls(surface="phone")], ["db_list", "db_list"])
        # The chat's printed steps carry no Claude Code tool names.
        self.assertFalse(any("code_tool" in step for step in phone.steps))

    def test_a_kept_folder_loads_only_what_changed(self):
        phone = self.phone()
        phone.start(slug=self.fake.slug, root=self.sandbox)
        before = len(self.fake.calls(surface="phone"))
        # Nothing changed: the head alone is read. (Naming the record skips the listing of learners.)
        phone.now = self.at(70)
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox, record=self.rec)["step"], "ready")
        self.assertEqual([entry["tool"] for entry in self.fake.calls(surface="phone")[before:]], ["db_get"])
        # A note on the computer: the head, then a query for the parts that changed.
        self.note_and_save(self.computer, "Remember the sign rule.", self.at(80))
        before = len(self.fake.calls(surface="phone"))
        phone.now = self.at(200)
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        tools = [entry["tool"] for entry in self.fake.calls(surface="phone")[before:]]
        self.assertEqual(tools, ["db_list", "db_get", "db_query"])
        self.assertEqual(phone.home, os.path.join(self.sandbox, syncstate.RECORDS_DIR, self.rec))
        self.assertSameRecord(self.home, phone.home)
        self.assertIn("Remember the sign rule.", notes_of(phone.home))

    def test_a_save_landing_between_the_pages_of_a_listing_still_loads_correctly(self):
        for number in range(6):
            D.chart(self.home, "chart-%d" % number, "x" * 3000 + str(number), self.at(2 + number))
        self.note_and_save(self.computer, "Many charts.", self.at(10))
        before = carried(self.home)
        phone = self.phone(when=self.at(20))
        landed = []

        def save_between_pages(step):
            if step.get("op") == "list" and step.get("cursor") and not landed:
                landed.append(True)
                self.note_and_save(self.computer, "Saved while the chat was reading.", self.at(15))
                self.note_and_save(self.computer, "And again.", self.at(16))

        phone.before_call = save_between_pages
        with mock.patch.object(self.fake, "page_bytes", 4000):
            self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertTrue(landed, "the listing was read in one page, so nothing landed between pages")
        # The chat holds the whole record of the head it read, exactly, and nothing failed a check.
        self.assertEqual(carried(phone.home), before)
        self.assertNotIn("check", phone.said_text())
        # Its next sitting loads what landed meanwhile.
        phone.now = self.at(90)
        phone.before_call = None
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertSameRecord(self.home, phone.home)
        self.assertEqual(notes_of(phone.home), ["Many charts.", "Saved while the chat was reading.", "And again."])

    def test_an_interrupted_apply_is_finished_by_the_next_call(self):
        phone = self.phone()
        phone.start(slug=self.fake.slug, root=self.sandbox)
        D.quiz(self.home, self.at(70))
        self.note_and_save(self.computer, "A new week.", self.at(75))
        real = store.write_raw
        calls = []

        def stops_after_two(*args, **kwargs):
            if os.path.abspath(args[0]) == phone.home and not args[1].startswith(syncids.SYNC_DIR):
                calls.append(args[1])
            if len(calls) > 2:
                raise OSError("the session ended")
            return real(*args, **kwargs)

        phone.now = self.at(120)
        with mock.patch.object(store, "write_raw", stops_after_two):
            with self.assertRaises(OSError):
                phone.start(slug=self.fake.slug, root=self.sandbox)
        self.assertIsNotNone(syncstate.apply_pending(phone.home))
        reply = phone.next()
        self.assertEqual(reply["step"], "ready")
        self.assertIsNone(syncstate.apply_pending(phone.home))
        self.assertSameRecord(self.home, phone.home)

    def test_an_interrupted_apply_that_lost_a_loaded_copy_starts_the_load_again(self):
        # Before 1.20 the missing copy stopped every sync command with an internal error, and the
        # half-applied mark went on refusing every save.
        phone = self.phone()
        phone.start(slug=self.fake.slug, root=self.sandbox)
        self.note_and_save(self.computer, "A new week.", self.at(75))
        real = store.write_raw

        def stops_at_once(*args, **kwargs):
            if os.path.abspath(args[0]) == phone.home and not args[1].startswith(syncids.SYNC_DIR):
                raise OSError("the session ended")
            return real(*args, **kwargs)

        phone.now = self.at(120)
        with mock.patch.object(store, "write_raw", stops_at_once):
            with self.assertRaises(OSError):
                phone.start(slug=self.fake.slug, root=self.sandbox)
        self.assertIsNotNone(syncstate.apply_pending(phone.home))
        os.remove(os.path.join(syncload.record_dir(phone.home), "state.json"))
        self.assertEqual(phone.start()["step"], "ready")
        self.assertIsNone(syncstate.apply_pending(phone.home))
        self.assertSameRecord(self.home, phone.home)

    def test_a_fresh_copy_interrupted_while_its_files_were_moved_in_is_finished(self):
        D.quiz(self.home, self.at(5))
        self.note_and_save(self.computer, "Before the chat.", self.at(10))
        phone = self.phone()
        real = store.write_raw
        calls = []

        def stops_after_three(*args, **kwargs):
            if os.path.abspath(args[0]) == phone.home and not args[1].startswith(syncids.SYNC_DIR):
                calls.append(args[1])
            if len(calls) > 3:
                raise OSError("the chat's turn ended")
            return real(*args, **kwargs)

        with mock.patch.object(store, "write_raw", stops_after_three):
            with self.assertRaises(OSError):
                phone.start(slug=self.fake.slug, root=self.sandbox)
        self.assertIsNotNone(syncstate.apply_pending(phone.home))
        self.assertIsNone(syncstate.read_link(phone.home))
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertSameRecord(self.home, phone.home)
        self.assertIsNotNone(syncstate.read_link(phone.home))

    def test_a_reader_one_head_behind_still_loads(self):
        phone = self.phone()
        phone.start(slug=self.fake.slug, root=self.sandbox)
        self.note_and_save(self.computer, "First.", self.at(70))
        first = carried(self.home)
        self.note_and_save(self.computer, "Second.", self.at(71))
        # The chat's read of the head sees the store as it was one write ago: it loads that head,
        # whole and checked, and the next sitting catches up.
        phone.surface.stale_reads(reads=1, writes_behind=1)
        phone.now = self.at(120)
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox, record=self.rec)["step"], "ready")
        self.assertEqual(carried(phone.home), first)
        self.assertEqual(notes_of(phone.home), ["First."])
        phone.now = self.at(130)
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertSameRecord(self.home, phone.home)
        self.assertEqual(notes_of(phone.home), ["First.", "Second."])

    def test_a_start_refused_for_the_lock_keeps_the_listing_it_was_given_to_run_again(self):
        # End review (C067): a chat's start that finds its working copy takes the folder's lock
        # before it removes the listing of learners it was given, so a start refused for the
        # lock (E_BUSY) has changed nothing and the very same command can be run again.
        phone = self.phone()
        phone.start(slug=self.fake.slug, root=self.sandbox)
        phone.now = self.at(120)
        listing = phone.call({"start": True, "slug": self.fake.slug, "root": self.sandbox})
        self.assertEqual((listing["step"], listing["op"]), ("read", "list"))
        lock = os.path.join(phone.home, store.LOCK_FILE)
        with open(lock, "wb") as handle:
            handle.write(b"4242 another-command\n")
        saved = []
        with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1), mock.patch.object(
                D.Tutor, "call", lambda tutor, kwargs: saved.append(kwargs) or {"stopped": True}):
            phone._read(listing)
        self.assertTrue(saved[0].get("saved") and os.path.exists(saved[0]["saved"]))
        with mock.patch.object(store, "LOCK_WAIT_SECONDS", 0.1), self.assertRaises(EttaError) as refused:
            phone.call(saved[0])
        self.assertEqual(refused.exception.code, "E_BUSY")
        self.assertTrue(os.path.exists(saved[0]["saved"]), "the listing is still there for the command to read again")
        os.remove(lock)
        self.assertEqual(phone.follow(phone.call(saved[0]))["step"], "ready")
        self.assertFalse(os.path.exists(saved[0]["saved"]))

# --- saving ---------------------------------------------------------------------------------------------

class Saving(FlowTest):

    def write_steps(self, tutor):
        return [step for step in tutor.steps if step["step"] == "write"]

    def test_a_recorded_change_carries_its_save_and_nothing_is_said_when_it_works(self):
        D.quiz(self.home, self.at(5))
        field = sync.reply_field(self.home, recorded=True, now=self.at(8))
        self.assertEqual(field["step"]["step"], "write")
        self.assertNotIn("home", field["step"])
        self.assertEqual(self.computer.follow(dict(field["step"]))["step"], "ready")
        self.assertEqual(self.computer.said, [])
        self.assertEqual(sync.status_brief(self.home)["unsaved"], False)
        self.assertStoreHolds(self.home)
        # A step toward a recorded change, and a change with nothing left to save, say "later".
        self.assertEqual(sync.reply_field(self.home, recorded=False), sync.LATER)
        self.assertEqual(sync.reply_field(self.home, recorded=True, now=self.at(9)), sync.LATER)

    def test_a_save_stopped_after_each_call_is_settled_and_readers_see_the_previous_head(self):
        calls = None
        k = 0
        while calls is None or k < calls:
            with self.subTest(stopped_after=k):
                self.setUp()
                syncstate.set_call_limit(self.home, {"documents": 2, "bytes": 983040})
                before = carried(self.home)
                D.quiz(self.home, self.at(5))
                D.chart(self.home, "graph", "a line", self.at(9))
                self.computer.now = self.at(10)
                self.computer.surface.stop_after(k)
                field, last = self.computer.save_recorded()
                if last.get("step") == "ready":
                    calls = k
                    break
                self.assertTrue(last.get("stopped"))
                # A reader in the meantime loads the record as it was before this save.
                phone = self.phone(when=self.at(30))
                phone.start(slug=self.fake.slug, root=self.sandbox)
                self.assertEqual(carried(phone.home), before)
                # The next sitting settles the save from the head, and finishes it.
                self.computer.surface.resume()
                self.computer.now = self.at(40)
                self.assertEqual(self.computer.check()["step"], "ready")
                self.assertEqual(sync.status_brief(self.home)["unsaved"], False)
                self.assertStoreHolds(self.home)
                writes = len(self.fake.calls(kind="write", outcome="done"))
                self.assertGreaterEqual(writes, 2)
            k += 1
        self.assertGreaterEqual(calls or 0, 3, "the save was meant to take several calls")

    def test_a_claude_code_save_step_lists_its_documents_once_and_step_json_keeps_the_whole_step(self):
        # C364: the documents were printed twice, as "documents" and as the tool's arguments.
        D.note(self.home, "Printed once.", self.at(5))
        step = sync.reply_field(self.home, recorded=True, now=self.at(6))["step"]
        self.assertEqual(step["code_tool"], "db_write_files")
        for name in ("documents", "retry_key"):
            self.assertNotIn(name, step)
        kept = syncstate.read_step(self.home)
        stored = json.dumps(kept)
        for item in step["code_args"]["files"]:
            self.assertIn(json.dumps(item["file_path"]), stored)
        self.assertIn('"documents"', stored, "the engine's own note of the step is whole")
        self.assertIn(step["code_args"]["idempotencyKey"], stored)
        chat = self.phone(when=self.at(10))
        self.assertEqual(chat.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        D.note(chat.home, "From a chat.", self.at(11))
        step = sync.reply_field(chat.home, recorded=True, now=self.at(12))["step"]
        self.assertIn("documents", step)
        self.assertIn("retry_key", step)
        self.assertNotIn("code_args", step)

    def test_a_lost_reply_is_sent_again_under_the_same_key_and_never_written_twice(self):
        D.note(self.home, "Lost in the post.", self.at(5))
        version = head_of(self.fake, self.rec)
        before = self.fake.document(syncids.head_path(self.rec))["version"]
        self.computer.surface.lose_reply(on="write", applied=True)
        self.computer.now = self.at(6)
        field, last = self.computer.save_recorded()
        self.assertEqual(last["step"], "ready")
        writes = self.fake.calls(kind="write")
        self.assertEqual([entry["outcome"] for entry in writes[-2:]], ["reply lost", "repeated"])
        self.assertEqual(writes[-1]["retry_key"], writes[-2]["retry_key"])
        self.assertEqual(self.fake.document(syncids.head_path(self.rec))["version"], before + 1)
        self.assertIsNotNone(version)
        self.assertStoreHolds(self.home)

    def test_a_lost_reply_then_a_new_turn_confirms_from_the_head_without_writing_again(self):
        D.note(self.home, "The turn ended.", self.at(5))
        self.computer.surface.lose_reply(on="write", applied=True)
        self.computer.surface.stop_after(1)
        self.computer.now = self.at(6)
        field, last = self.computer.save_recorded()
        self.assertTrue(last.get("stopped"))
        self.assertTrue(sync.status_brief(self.home)["unknown_outcome"])
        # Replies in the meantime ask for the check rather than planning another save.
        self.assertEqual(sync.reply_field(self.home, recorded=True), {"then": "sync next --check"})
        self.computer.surface.resume()
        writes = len(self.fake.calls(kind="write"))
        self.computer.now = self.at(30)
        self.assertEqual(self.computer.check()["step"], "ready")
        self.assertEqual(len(self.fake.calls(kind="write")), writes)
        self.assertFalse(sync.status_brief(self.home)["unknown_outcome"])
        self.assertStoreHolds(self.home)

    def test_a_start_after_a_lost_reply_settles_the_save_before_anything_else(self):
        D.note(self.home, "Settled at the start.", self.at(5))
        self.computer.surface.lose_reply(on="write", applied=True)
        self.computer.surface.stop_after(1)
        self.computer.now = self.at(6)
        self.assertTrue(self.computer.save_recorded()[1].get("stopped"))
        self.computer.surface.resume()
        writes = len(self.fake.calls(kind="write"))
        earlier = len(self.computer.steps)
        self.computer.now = self.at(60)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertEqual(len(self.fake.calls(kind="write")), writes)
        first = self.computer.steps[earlier]
        # C364: the document read is named in the tool's arguments only (this read first["path"]).
        self.assertEqual((first["step"], first["op"], first["code_args"]["path"]),
                         ("read", "get", syncids.head_path(self.rec)))
        self.assertStoreHolds(self.home)

    def test_without_retry_keys_a_lost_reply_reads_the_head_before_anything_is_sent_again(self):
        D.note(self.home, "No keys here.", self.at(5))
        self.computer.surface.lose_reply(on="write", applied=True)
        self.computer.now = self.at(6)
        earlier = len(self.computer.steps)
        with mock.patch.dict(sync.RETRY_KEYS, {"code": False, "chat": False}):
            field, last = self.computer.save_recorded()
        self.assertEqual(last["step"], "ready")
        kinds = [(step["step"], step.get("op")) for step in self.computer.steps[earlier:]]
        first_write = kinds.index(("write", "write"))
        self.assertEqual(kinds[first_write + 1], ("read", "get"))
        self.assertEqual(len(self.fake.calls(kind="write")), 2)    # the first save, and this one
        self.assertStoreHolds(self.home)

    def test_a_wrongly_reported_version_reads_the_head_and_loses_nothing(self):
        D.note(self.home, "Reported wrongly.", self.at(5))
        field = sync.reply_field(self.home, recorded=True, now=self.at(6))
        step = field["step"]
        self.fake.default.call(step["code_tool"], step["code_args"])
        self.computer.now = self.at(6)
        earlier = len(self.computer.steps)
        reply = self.computer.follow(self.computer.call({"wrote": "999"}))
        self.assertEqual(reply["step"], "ready")
        self.assertEqual(self.computer.steps[earlier]["step"], "read")
        self.assertFalse(sync.status_brief(self.home)["unsaved"])
        self.assertStoreHolds(self.home)

    def test_a_save_reported_without_being_made_is_found_out_and_nothing_is_lost(self):
        D.note(self.home, "Never sent.", self.at(5))
        field = sync.reply_field(self.home, recorded=True, now=self.at(6))
        # C364: a Claude Code step no longer repeats its documents in the generic form (this read
        # field["step"]["documents"] and "expect_version"); the tool's arguments hold the same.
        head = [item for item in field["step"]["code_args"]["files"] if item["path"] == syncids.head_path(self.rec)][0]
        # The tutor reports the very version the save expected, though it never made the write.
        self.computer.now = self.at(6)
        self.assertEqual(self.computer.follow(self.computer.call({"wrote": str(head["ifVersion"] + 1)}))["step"],
                         "ready")
        D.note(self.home, "After the phantom.", self.at(20))
        self.computer.now = self.at(21)
        field, last = self.computer.save_recorded()
        self.assertEqual(last["step"], "ready")
        self.assertEqual(notes_of(self.home), ["Never sent.", "After the phantom."])
        reader = self.assertStoreHolds(self.home)
        self.assertEqual(notes_of(reader.home), ["Never sent.", "After the phantom."])

    def test_a_rate_refusal_waits_then_plans_afresh_with_a_fresh_key(self):
        D.note(self.home, "Too quick.", self.at(5))
        self.computer.surface.refuse("rate")
        self.computer.now = self.at(6)
        field, last = self.computer.save_recorded()
        self.assertEqual(last["step"], "ready")
        self.assertIn("wait", [step["step"] for step in self.computer.steps])
        writes = self.fake.calls(kind="write")[-2:]
        self.assertEqual([entry["outcome"] for entry in writes], ["refused", "done"])
        self.assertNotEqual(writes[0]["retry_key"], writes[1]["retry_key"])
        self.assertEqual(self.computer.said, [])
        self.assertStoreHolds(self.home)

    def test_a_size_refusal_splits_the_save_and_keeps_the_smaller_limit(self):
        D.quiz(self.home, self.at(5))
        D.chart(self.home, "graph", "a line", self.at(8))
        self.computer.surface.refuse("too_large")
        self.computer.now = self.at(9)
        field, last = self.computer.save_recorded()
        self.assertEqual(last["step"], "ready")
        self.assertIsNotNone(syncstate.read_link(self.home).get("call_limit"))
        self.assertEqual(self.computer.said, [])
        self.assertStoreHolds(self.home)

    def test_a_full_store_on_a_computer_keeps_the_work_in_the_folder_and_says_so(self):
        D.note(self.home, "Kept here.", self.at(5))
        self.computer.surface.refuse("quota", times=5)
        self.computer.now = self.at(6)
        field, last = self.computer.save_recorded()
        self.assertEqual(last["step"], "ready")
        self.assertTrue(last.get("unsaved"))
        self.assertIn("saved in your Etta folder on this computer", self.computer.said_text())
        self.assertIn("full", self.computer.said_text())
        self.assertTrue(sync.status_brief(self.home)["unsaved"])
        # Once the store has room, the next sitting saves it.
        self.computer.surface.clear_faults()
        self.computer.now = self.at(60)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertFalse(sync.status_brief(self.home)["unsaved"])
        self.assertStoreHolds(self.home)

    def test_a_full_store_in_a_chat_gives_a_sitting_file_that_brings_the_work_back(self):
        phone = self.phone()
        phone.start(slug=self.fake.slug, root=self.sandbox)
        D.note(phone.home, "Studied on the bus.", self.at(65))
        phone.surface.refuse("quota", times=5)
        phone.now = self.at(66)
        field, last = phone.save_recorded()
        self.assertEqual(last["step"], "ready")
        self.assertIn("download this file now", phone.said_text())
        offered = [step for step in phone.steps if step.get("file")]
        self.assertEqual(len(offered), 1)
        path = offered[0]["file"]
        self.assertEqual(last.get("sitting_file"), path)
        self.assertTrue(os.path.isfile(path))
        self.assertTrue(os.path.basename(path).startswith("etta-sitting-"))
        # The chat's sandbox is gone; the learner brings the file to the computer.
        kept = os.path.join(self.tmp, os.path.basename(path))
        shutil.copyfile(path, kept)
        phone.surface.reset_sandbox(phone.home)
        aside = syncstate.new_aside_dir(self.home, self.at(120))
        replayaside.read_sitting_file(kept, aside, home=self.home)
        self.computer.now = self.at(120)
        self.assertEqual(self.computer.next()["step"], "ready")
        self.assertIn("Studied on the bus.", notes_of(self.home))
        self.assertIn("Added to your record", self.computer.said_text())
        self.assertNotIn("Your other device", self.computer.said_text())
        self.assertEqual(syncstate.aside_dirs(self.home), [])
        self.assertStoreHolds(self.home)

    def test_a_folder_that_never_saved_gives_an_export_file_as_its_sitting_file(self):
        fresh = D.new_learner(os.path.join(self.tmp, "Fresh"), "Cai", self.at(1))
        D.link_new(fresh, self.fake.slug, "computer", self.at(1))
        D.note(fresh, "Never saved anywhere.", self.at(2))
        written = sync.sitting_file(fresh, now=self.at(3))
        self.assertEqual(written["kind"], "export")
        self.assertTrue(os.path.isfile(written["file"]))
        self.assertTrue(written["path"].startswith("exports/"))
        # A folder that saved gives the work since its last save only.
        D.note(self.home, "Since the save.", self.at(4))
        written = sync.sitting_file(self.home, now=self.at(5))
        self.assertEqual(written["kind"], "sitting")
        self.assertEqual(written["events"], 1)
        self.assertEqual(os.listdir(syncstate.sync_dir(self.home)).count("aside"), 0)

    def test_closing_marks_the_sitting_closed_even_with_nothing_to_save(self):
        self.computer.now = self.at(30)
        self.assertEqual(self.computer.closing()["step"], "ready")
        head = head_of(self.fake, self.rec)
        device = syncstate.read_link(self.home)["device"]
        entry = [item for item in head["open"] if item["device"] == device][0]
        self.assertEqual(entry["closed"], 1)


# --- two devices ------------------------------------------------------------------------------------------

class TwoDevices(FlowTest):

    def loaded_phone(self, when=None):
        phone = self.phone(when=when or self.at(60))
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        return phone

    def test_another_device_saving_first_sets_this_sitting_aside_and_replays_it_on_top(self):
        phone = self.loaded_phone()
        D.quiz(phone.home, self.at(62), cid="alg_001", tag="phone")
        D.note(phone.home, "From the phone.", self.at(66))
        # The computer saves first.
        self.note_and_save(self.computer, "From the computer.", self.at(64))
        phone.now = self.at(67)
        field, last = phone.save_recorded()
        self.assertEqual(last["step"], "ready")
        said = phone.said_text()
        self.assertIn("Your other device saved some work since this one last saved", said)
        self.assertIn("Added to your record", said)
        self.assertEqual(sorted(notes_of(phone.home)), ["From the computer.", "From the phone."])
        self.assertEqual(syncstate.aside_dirs(phone.home), [])
        self.assertFalse(sync.status_brief(phone.home)["unsaved"])
        self.assertEqual(syncstate.read_link(phone.home).get(sync.REPLAYS_FIELD), 1)
        # The computer's next sitting loads the combined record.
        self.computer.now = self.at(120)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertSameRecord(self.home, phone.home)
        quizzes = [event for event in D.events(self.home) if event["type"] == "quiz_record"]
        self.assertEqual(len(quizzes), 1)

    def command(self, home, when, call):
        """One quiz command on a folder, its files given the command's time."""
        out = call(store.load(home))
        D.stamp(home, out.get("dirty"), when)
        return out

    def open_quiz(self, when, wrong=None, saved=None):
        """The computer starts a quiz, submits it (wrong in `wrong`) or saves the answers `saved`,
        and its next save carries the quiz in progress to the store. Returns the questions."""
        home, quiz = self.home, standard_quiz("open")
        self.command(home, when, lambda state: quizflow.new(home, state, CUR, "alg_001", "standard",
                                                            copy.deepcopy(quiz), when))
        if wrong is not None:
            self.command(home, when, lambda state: quizflow.submit(home, state, CUR, answers_for(quiz, wrong), when))
        if saved is not None:
            self.command(home, when, lambda state: quizflow.save(home, state, {"answers": saved}, when))
        self.note_and_save(self.computer, "Stopped partway through a quiz.", when)
        return quiz

    def test_a_device_that_never_touched_the_open_quiz_does_not_put_its_older_answers_back(self):
        # C001: both devices hold the quiz in progress. The computer answers it again and saves;
        # the phone, which only wrote a note, saves second and is replayed on top.
        quiz = self.open_quiz(self.at(10), wrong=("q1",))
        phone = self.loaded_phone()
        home = self.home
        self.command(home, self.at(62), lambda state: quizflow.submit(home, state, CUR, answers_for(quiz),
                                                                      self.at(62)))
        later = store.read_pending(home)["answers"]
        self.assertNotEqual(store.read_pending(phone.home)["answers"], later)
        self.note_and_save(self.computer, "From the computer.", self.at(64))
        D.note(phone.home, "From the phone.", self.at(66))
        phone.now = self.at(67)
        field, last = phone.save_recorded()
        self.assertEqual(last["step"], "ready")
        said = phone.said_text()
        self.assertIn('Added to your record: the note "From the phone."', said)
        self.assertNotIn("in the middle of", said)
        self.assertEqual(store.read_pending(phone.home)["answers"], later)
        self.computer.now = self.at(120)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertSameRecord(self.home, phone.home)
        self.assertEqual(store.read_pending(self.home)["answers"], later, "the later answers are still the record's")

    def test_a_quiz_dropped_and_replaced_on_the_device_that_saves_second_is_carried_once(self):
        # C004: both devices hold the quiz in progress. The phone drops it and records another
        # quiz; the computer, which only wrote a note, saves first.
        self.open_quiz(self.at(10), saved={"q1": "b"})
        phone = self.loaded_phone()
        home = phone.home
        self.command(home, self.at(61), lambda state: quizflow.discard(home, state, self.at(61)))
        D.quiz(home, self.at(62), cid="alg_001", tag="second")
        earned = store.load(home)["xp"]["total"]
        self.assertGreater(earned, 0)
        self.note_and_save(self.computer, "From the computer.", self.at(63))
        phone.now = self.at(67)
        field, last = phone.save_recorded()
        self.assertEqual(last["step"], "ready")
        said = phone.said_text()
        self.assertIn("(10 of 10)", said)
        self.assertNotIn("could not be added", said)
        self.computer.now = self.at(120)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertSameRecord(self.home, phone.home)
        self.assertIsNone(store.read_pending(self.home), "the dropped quiz is dropped on the record as well")
        quizzes = [event for event in D.events(self.home) if event["type"] == "quiz_record"]
        self.assertEqual(len(quizzes), 1)
        self.assertEqual(store.load(self.home)["xp"]["total"], earned)


    def test_a_retry_after_the_loaded_copy_could_not_be_cleared_keeps_the_sitting_set_aside(self):
        # C003: the folder has taken the newer record, and the folder the load was read into
        # cannot be removed. The engine says to run `sync next` again; that retry used to find
        # the load still there, take the folder for unchanged and delete the set-aside sitting.
        phone = self.loaded_phone()
        D.quiz(phone.home, self.at(62), cid="alg_001", tag="phone")
        D.note(phone.home, "From the phone.", self.at(66))
        self.note_and_save(self.computer, "From the computer.", self.at(64))
        phone.now = self.at(67)
        real = shutil.rmtree
        incoming = os.path.realpath(syncstate.incoming_dir(phone.home))
        failed = []

        def fails_once(path, *args, **kwargs):
            if os.path.realpath(path) == incoming and not failed and syncstate.apply_pending(phone.home) is None \
                    and "From the computer." in notes_of(phone.home):
                failed.append(path)
                raise PermissionError(13, "a file in it is in use", path)
            return real(path, *args, **kwargs)

        with mock.patch.object(shutil, "rmtree", fails_once):
            with self.assertRaises(EttaError) as caught:
                phone.save_recorded()
        self.assertEqual(len(failed), 1)
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        self.assertIn("run `sync next` again", caught.exception.fix)
        self.assertNotIn("were not changed", caught.exception.fix, "they had just been replaced")
        self.assertEqual(notes_of(phone.home), ["From the computer."])
        self.assertEqual(len(syncstate.aside_dirs(phone.home)), 1)
        last = phone.next()
        self.assertEqual(last["step"], "ready")
        self.assertIn("Added to your record", phone.said_text())
        self.assertEqual(sorted(notes_of(phone.home)), ["From the computer.", "From the phone."])
        self.assertEqual(len([event for event in D.events(phone.home) if event["type"] == "quiz_record"]), 1)
        self.assertEqual(syncstate.aside_dirs(phone.home), [])
        self.assertFalse(os.path.exists(syncstate.incoming_dir(phone.home)))
        self.assertFalse(sync.status_brief(phone.home)["unsaved"])
        self.assertStoreHolds(phone.home)

    # C423: the replay stage kept "this sitting is replayed" in step.json first and added what
    # the replay found to say afterward, in memory only. A call stopped between the two left
    # the sitting done with nothing to say, and the next call saved the replaced answer
    # without a word. The two are now kept together, by one write of step.json.

    REPLACED = "the answer this device had saved to q1 replaced the one your record had"

    def a_replay_that_replaces_an_answer(self, stop=None):
        """Both devices hold one quiz in progress and each saves another answer to q1. The
        computer saves first, so the phone's sitting is set aside and replayed on top, and its
        answer replaces the computer's: the learner is told. With `stop`, the phone's call ends
        (as when the session does) just "before" the replay stage keeps that the sitting is
        replayed, or just "after"; the next call goes on. Returns the phone's tutor."""
        self.open_quiz(self.at(10), saved={"q2": "b"})
        phone = self.loaded_phone()
        there, here = self.home, phone.home
        self.command(here, self.at(61), lambda state: quizflow.save(here, state, {"answers": {"q1": "a"}},
                                                                    self.at(61)))
        self.command(there, self.at(62), lambda state: quizflow.save(there, state, {"answers": {"q1": "c"}},
                                                                     self.at(62)))
        self.note_and_save(self.computer, "From the computer.", self.at(64))
        phone.now = self.at(67)
        if stop is None:
            field, last = phone.save_recorded()
        else:
            real_run, real_keep, real_count = replay.run, sync._Machine.keep, sync._count_replay
            done = []

            def run(*args, **kwargs):
                result = real_run(*args, **kwargs)
                done.append(bool(result.get("done")))
                return result

            def keep(machine):
                if stop == "before" and done == [True]:
                    done.append("stopped")
                    raise Stopped()
                return real_keep(machine)

            def count(home):
                if stop == "after" and "stopped" not in done:
                    done.append("stopped")
                    raise Stopped()
                return real_count(home)

            with mock.patch.object(replay, "run", run), mock.patch.object(sync._Machine, "keep", keep), \
                    mock.patch.object(sync, "_count_replay", count):
                with self.assertRaises(Stopped):
                    phone.save_recorded()
            self.assertEqual(done, [True, "stopped"])
            kept = syncstate.read_step(phone.home)["data"]
            self.assertEqual((len(kept["replayed"]), len(kept["replay_says"])),
                             (0, 0) if stop == "before" else (1, 1),
                             "a sitting kept as replayed is kept with what there is to say of it")
            phone.now = self.at(68)
            last = phone.check()
        self.assertEqual(last["step"], "ready")
        self.assertNotIn("unsaved", last)
        return phone

    def test_a_replay_stopped_on_either_side_of_its_checkpoint_still_says_what_it_replaced_once(self):
        whole = self.a_replay_that_replaces_an_answer()
        said = whole.said_text()
        self.assertEqual(said.count(self.REPLACED), 1, said)
        lines = [event["type"] for event in D.events(whole.home)]
        for stop in ("before", "after"):
            with self.subTest(stop=stop):
                self.setUp()
                phone = self.a_replay_that_replaces_an_answer(stop)
                self.assertEqual(phone.said_text().count(self.REPLACED), 1, phone.said_text())
                self.assertEqual(phone.said_text(), said, "the learner is told what a replay in one go tells")
                self.assertEqual(store.read_pending(phone.home)["saved_answers"], {"q1": "a", "q2": "b"})
                self.assertEqual([event["type"] for event in D.events(phone.home)], lines,
                                 "the answer was put in once")
                self.assertEqual(syncstate.aside_dirs(phone.home), [])
                self.assertStoreHolds(phone.home)

    def stopped_before_the_replace(self):
        """The phone saved first, the computer's save was refused and its sitting set aside, and
        the call was stopped just before the folder took the newer record."""
        phone = self.loaded_phone()
        self.note_and_save(phone, "Saved from the phone.", self.at(62))
        D.note(self.home, "From the computer.", self.at(63))
        self.computer.now = self.at(64)
        real = syncload.apply

        def stops_before_the_replace(home, replace=False, **kwargs):
            if replace:
                raise Stopped()
            return real(home, replace=replace, **kwargs)

        with mock.patch.object(syncload, "apply", stops_before_the_replace):
            with self.assertRaises(Stopped):
                self.computer.save_recorded()
        stage = syncstate.read_step(self.home)["data"]["stages"][0]
        self.assertEqual((stage["name"], stage["phase"]), ("load", "replace"))
        self.assertEqual(len(syncstate.aside_dirs(self.home)), 1)
        self.assertIsNone(syncstate.apply_pending(self.home))

    def test_a_quiz_submitted_after_a_sync_stopped_before_the_replace_is_set_aside_with_the_rest(self):
        # C009: the copy set aside before the stop was reused as it was, so work done after the
        # stop that is not yet a recorded change was dropped when the folder took the record.
        self.stopped_before_the_replace()
        sheet = D.standard_quiz("after")
        quiz = D.quizflow.new(self.home, store.load(self.home), D.CUR, "alg_001", "standard", copy.deepcopy(sheet),
                              self.at(66))
        D.quizflow.submit(self.home, store.load(self.home), D.CUR, D.answers_for(sheet), self.at(67))
        self.assertEqual(sync.reply_field(self.home, recorded=False, now=self.at(67)), "later")
        self.computer.now = self.at(70)
        last = self.computer.next()
        self.assertEqual(last["step"], "ready")
        pending = store.read_pending(self.home)
        self.assertIsNotNone(pending, "the quiz in progress was dropped")
        self.assertEqual(sorted(notes_of(self.home)), ["From the computer.", "Saved from the phone."])
        self.assertIn("the quiz", self.computer.said_text())
        self.assertIn("you were in the middle of", self.computer.said_text())
        self.assertEqual([event["type"] for event in D.events(self.home) if event["type"].startswith("quiz_")],
                         ["quiz_new", "quiz_submit"])
        self.assertIsNotNone(quiz["quiz_id"])
        self.assertEqual(syncstate.aside_dirs(self.home), [])

    def test_a_lesson_started_after_a_sync_stopped_before_the_replace_is_kept(self):
        self.stopped_before_the_replace()
        D.lessons.start(self.home, store.load(self.home), D.CUR, "alg_001", self.at(66))
        self.computer.now = self.at(70)
        self.assertEqual(self.computer.next()["step"], "ready")
        self.assertIn("lesson_start", [event["type"] for event in D.events(self.home)])
        self.assertEqual(sorted(notes_of(self.home)), ["From the computer.", "Saved from the phone."])

    def stopped_before_the_replay(self, partway):
        """The computer has a recorded quiz and a note unsaved, the phone saved first, and the
        computer's sync was stopped after its folder took the newer record: before the replay,
        or (`partway`) after two of the set-aside events were replayed."""
        phone = self.loaded_phone()
        self.note_and_save(phone, "Saved from the phone.", self.at(62))
        D.quiz(self.home, self.at(50), cid="alg_001", tag="computer")
        D.note(self.home, "From the computer.", self.at(63))
        self.computer.now = self.at(64)
        real = replay.run

        def stops(home, aside, now=None, cur=None, limit=None):
            if partway:
                real(home, aside, now=now, cur=cur, limit=2)
            raise Stopped()

        with mock.patch.object(replay, "run", stops):
            with self.assertRaises(Stopped):
                self.computer.save_recorded()
        self.assertEqual(len(syncstate.aside_dirs(self.home)), 1)
        self.assertNotIn("From the computer.", notes_of(self.home))

    def test_a_recorded_change_after_a_sync_stopped_before_its_replay_finishes_the_replay_first(self):
        # C012: the save of the next recorded change began a job with no replay in it, replaced
        # the job that still owed one, and ended in "ready" with the sitting still set aside.
        for partway in (False, True):
            with self.subTest(partway=partway):
                self.setUp()
                self.stopped_before_the_replay(partway)
                brief = sync.status_brief(self.home)
                self.assertEqual(sorted(brief), ["linked", "unknown_outcome", "unsaved"])
                self.assertTrue(brief["unsaved"], "work set aside is work the shared record lacks")
                status = synccmds.status(self.home, now=self.at(65))
                self.assertEqual(status["sittings_waiting"], 1)
                self.assertIn("run `sync next`", " ".join(status["warnings"]))
                self.assertIn("set aside", " ".join(status["warnings"]))
                D.note(self.home, "Written after the stop.", self.at(69))
                self.computer.now = self.at(70)
                self.computer.said = []
                field, last = self.computer.save_recorded()
                self.assertEqual(field, {"then": "sync next"})
                self.assertEqual(last["step"], "ready")
                self.assertNotIn("unsaved", last)
                self.assertIn("Added to your record", self.computer.said_text())
                self.assertEqual(sorted(notes_of(self.home)),
                                 ["From the computer.", "Saved from the phone.", "Written after the stop."])
                self.assertEqual(len([event for event in D.events(self.home) if event["type"] == "quiz_record"]), 1)
                self.assertEqual(syncstate.aside_dirs(self.home), [])
                self.assertFalse(sync.status_brief(self.home)["unsaved"])
                self.assertEqual(synccmds.status(self.home, now=self.at(71))["warnings"], [])
                self.assertStoreHolds(self.home)

    def test_a_set_aside_copy_that_cannot_be_read_does_not_hold_up_the_save_of_a_recorded_change(self):
        self.stopped_before_the_replay(partway=False)
        aside = syncstate.aside_dirs(self.home)[0]
        for name in os.listdir(aside):
            path = os.path.join(aside, name)
            if os.path.isfile(path):
                with open(path, "w") as handle:
                    handle.write("not what was set aside")
        self.assertFalse(sync._aside_whole(aside))
        D.note(self.home, "Written after the stop.", self.at(69))
        field = sync.reply_field(self.home, recorded=True, now=self.at(70))
        self.assertIn("step", field)
        self.assertEqual(field["step"]["step"], "write")

    def test_a_first_save_is_refused_whole_when_the_record_already_has_a_head(self):
        twin = os.path.join(self.tmp, "Twin")
        shutil.copytree(self.home, twin, ignore=shutil.ignore_patterns(syncids.SYNC_DIR))
        D.link_new(twin, self.fake.slug, "laptop", self.at(30))
        documents = dict((path, doc["version"]) for path, doc in self.fake.documents("etta/").items())
        laptop = D.Tutor(self.fake, self.fake.surface("laptop"), home=twin, now=self.at(31))
        self.assertEqual(laptop.next()["step"], "ready")
        refused = self.fake.calls(surface="laptop", kind="write", outcome="refused")
        self.assertEqual(len(refused), 1)
        self.assertEqual(dict((path, doc["version"]) for path, doc in self.fake.documents("etta/").items()), documents)
        self.assertSameRecord(self.home, twin)

    def test_a_change_on_one_side_only_is_merged_without_a_replay(self):
        phone = self.loaded_phone()
        D.chart(self.home, "only-here", "drawn on the computer", self.at(61))
        field, last = self.computer.save_recorded()
        self.assertEqual(last["step"], "ready")
        D.note(phone.home, "Only on the phone.", self.at(62))
        phone.now = self.at(63)
        field, last = phone.save_recorded()
        self.assertEqual(last["step"], "ready")
        self.assertNotIn("Your other device", phone.said_text())
        self.assertEqual(syncstate.read_link(phone.home).get(sync.REPLAYS_FIELD), None)
        self.assertIn("charts/only-here.svg", carried(phone.home))
        self.computer.now = self.at(90)
        self.computer.start()
        self.assertSameRecord(self.home, phone.home)
        self.assertIn("Only on the phone.", notes_of(self.home))

    def test_the_presence_question_is_asked_only_within_thirty_minutes_of_an_open_sitting(self):
        self.note_and_save(self.computer, "Saved at ten past.", self.at(10))
        soon = self.phone("soon", when=self.at(10 + C.PRESENCE_WINDOW_MINUTES - 1))
        soon.start(slug=self.fake.slug, root=os.path.join(self.tmp, "soon"))
        self.assertIn(sync.PRESENCE_QUESTION, soon.said)
        late = self.phone("late", when=self.at(10 + C.PRESENCE_WINDOW_MINUTES + 1))
        late.start(slug=self.fake.slug, root=os.path.join(self.tmp, "late"))
        self.assertNotIn(sync.PRESENCE_QUESTION, late.said)
        self.computer.now = self.at(12)
        self.assertEqual(self.computer.closing()["step"], "ready")
        closed = self.phone("closed", when=self.at(13))
        closed.start(slug=self.fake.slug, root=os.path.join(self.tmp, "closed"))
        self.assertNotIn(sync.PRESENCE_QUESTION, closed.said)

    def test_a_limit_learned_from_a_refusal_is_forgotten_when_the_next_sitting_starts(self):
        # C361: the kind of a refusal is read from its wording, so a limit can be learned from a
        # refusal that was not about size. It used to split that folder's saves for good.
        syncstate.set_call_limit(self.home, {"documents": 4, "bytes": 600000})
        self.note_and_save(self.computer, "Saved under the learned limit.", self.at(5))
        self.assertEqual(syncstate.read_link(self.home)["call_limit"], {"documents": 4, "bytes": 600000},
                         "kept for the sitting it was learned in")
        self.computer.now = self.at(120)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertIsNone(syncstate.read_link(self.home).get("call_limit"))

    def test_a_chat_asks_which_learner_when_the_page_keeps_two(self):
        ben = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        D.link_new(ben, self.fake.slug, "computer", self.at(2))
        D.Tutor(self.fake, self.fake.default, home=ben, now=self.at(3)).next()
        D.note(ben, "Ben's own note.", self.at(4))
        D.Tutor(self.fake, self.fake.default, home=ben, now=self.at(5)).next()
        phone = self.phone()
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertEqual(len(phone.asked), 1)
        self.assertEqual([item["name"] for item in phone.asked[0]["learners"]], ["Ada", "Ben"])
        self.assertIn("Which one are you?", phone.asked[0]["text"])
        # C021: the name is the one the record was first saved with, so each learner is also
        # told by the day they started.
        started = phone.asked[0]["learners"][0]["started"]
        self.assertRegex(started, r"^\d{4}-\d{2}-\d{2}$")
        self.assertIn("Ada (started %s %d, %s) and Ben (started " % (
            ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
             "November", "December")[int(started[5:7]) - 1], int(started[8:]), started[:4]), phone.asked[0]["text"])
        self.assertSameRecord(self.home, phone.home)
        sibling = D.Tutor(self.fake, phone.surface, kind="chat", now=self.at(70), choose="Ben")
        self.assertEqual(sibling.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertSameRecord(ben, sibling.home)
        self.assertEqual(notes_of(sibling.home), ["Ben's own note."])
        found = sorted(os.listdir(os.path.join(self.sandbox, syncstate.RECORDS_DIR)))
        self.assertEqual(found, sorted([self.rec, syncstate.read_link(ben)["rec"]]))
        # Both working copies are Etta homes the engine can open.
        for home in (phone.home, sibling.home):
            self.assertTrue(store.is_home(home))

    def test_two_learners_with_no_name_are_told_apart_by_the_day_they_started(self):
        # C021: a name is optional at the start, and the page's list keeps the first one.
        for number, day in ((1, 2), (2, 9)):
            home = D.new_learner(os.path.join(self.tmp, "Nameless-%d" % number), "", self.at(2, days=day))
            D.link_new(home, self.fake.slug, "computer", self.at(2, days=day))
            D.Tutor(self.fake, self.fake.default, home=home, now=self.at(3, days=day)).next()
        step = sync.next_step(start=True, slug=self.fake.slug, surface="chat", root=self.sandbox,
                              saved=self.listing_of_learners(), now=self.at(5, days=10))
        text = step["text"]
        self.assertIn("keeps 3 learners", text)
        named = [item["started"] for item in step["learners"] if not item["name"]]
        self.assertEqual(len(named), 2)
        self.assertNotEqual(named[0], named[1])
        self.assertEqual(text.count("a learner with no name (started "), 2)
        self.assertEqual(text.count("(started "), 3)

    def listing_of_learners(self):
        """The file a read of the page's list of learners saves, as the fake store gives it."""
        reply = self.fake.default.run_code_step({"step": "read", "op": "list", "code_tool": "db_list",
                                                 "code_args": {"slug": self.fake.slug, "collection": syncids.STORE_ROOT,
                                                               "limit": 100, "as_file": True}})
        return reply["file"]

    def test_a_folder_on_a_surface_without_the_tools_records_locally_and_saves_next_sitting(self):
        # No sync calls at all: the learner studies and the folder records as usual.
        D.quiz(self.home, self.at(30))
        D.note(self.home, "Written without the tools.", self.at(35))
        self.assertTrue(sync.status_brief(self.home)["unsaved"])
        self.computer.now = self.at(60 * 24 * 3)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertFalse(sync.status_brief(self.home)["unsaved"])
        self.assertStoreHolds(self.home)

    def test_a_folder_without_the_tools_replays_its_work_when_another_device_saved_meanwhile(self):
        phone = self.loaded_phone()
        D.note(self.home, "Offline on the computer.", self.at(61))
        self.note_and_save(phone, "Saved from the phone.", self.at(62))
        self.computer.now = self.at(60 * 24 * 2)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertIn("Your other device saved some work since this one last saved", self.computer.said_text())
        self.assertEqual(sorted(notes_of(self.home)), ["Offline on the computer.", "Saved from the phone."])
        self.assertFalse(sync.status_brief(self.home)["unsaved"])
        phone.now = self.at(60 * 24 * 2 + 10)
        phone.start(slug=self.fake.slug, root=self.sandbox, record=self.rec)
        self.assertSameRecord(self.home, phone.home)


# --- damage, a reset sandbox, and folders that are not linked ----------------------------------------------

class Damage(FlowTest):

    def damage(self, key):
        head = head_of(self.fake, self.rec)
        path = syncids.slot_path(self.rec, head["parts"][key]["slots"][0][0])
        found = self.fake.document(path)
        data = dict(found["data"])
        data["blob"] = ("A" if data["blob"][0] != "A" else "B") + data["blob"][1:]
        self.fake.put_document(path, data, version=found["version"])

    def test_a_damaged_core_falls_back_to_the_newest_kept_core(self):
        self.note_and_save(self.computer, "Day one.", self.at(5))
        self.note_and_save(self.computer, "Day two.", self.at(5, days=1))
        self.damage(partkeys.CORE)
        phone = self.phone(when=self.at(10, days=1))
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertIn("didn't pass its check", phone.said_text())
        self.assertEqual(notes_of(phone.home), ["Day one.", "Day two."])
        self.assertEqual(store.load(phone.home)["learner"]["name"], "Ada")

    def test_a_damaged_part_is_not_held_and_left_untouched_by_saves(self):
        D.chart(self.home, "kept", "a chart", self.at(3))
        self.note_and_save(self.computer, "With a chart.", self.at(5))
        self.damage(partkeys.CHARTS)
        entry = head_of(self.fake, self.rec)["parts"][partkeys.CHARTS]
        phone = self.phone(when=self.at(60))
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertIn("One part of your saved record didn't pass its check", phone.said_text())
        self.assertIn(partkeys.CHARTS, syncstate.read_base(phone.home)["not_held"])
        self.assertNotIn("charts/kept.svg", carried(phone.home))
        self.note_and_save(phone, "Saved from the phone.", self.at(70))
        self.assertEqual(head_of(self.fake, self.rec)["parts"][partkeys.CHARTS], entry)

    def test_a_check_asked_for_in_a_chat_prints_the_chat_s_form_of_each_step(self):
        # After C364 a step is printed in one form only. `sync verify` named with no --surface
        # took Claude Code's, so in a chat, where the instructions name the command without one,
        # the step held a tool the chat does not have. The folder remembers the surface its
        # sitting was started on (step.json): a check with none given goes by that.
        self.note_and_save(self.computer, "A note.", self.at(5))
        phone = self.phone(when=self.at(60))
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertEqual(syncstate.read_step(phone.home)["surface"], "chat")
        reply = synccmds.verify(phone.home, now=self.at(62))
        self.assertEqual((reply["step"], reply["op"]), ("read", "list"))
        self.assertIn("collection", reply)
        self.assertNotIn("code_tool", reply)
        for _ in range(20):
            if reply["step"] != "read":
                break
            self.assertNotIn("code_tool", reply)
            answer = phone.surface.run_generic_step(copy.deepcopy(reply))
            reply = synccmds.verify(phone.home, saved=answer.get("file") or "none", now=self.at(62))
        self.assertEqual(reply["step"], "ready")
        # A surface that is given still wins, and a computer's folder still gets Claude Code's form.
        self.assertIn("code_tool", synccmds.verify(phone.home, surface="code", now=self.at(63)))
        self.assertIn("code_tool", synccmds.verify(self.home, now=self.at(64)))

    def test_the_device_that_finds_a_damaged_part_says_where_it_can_be_repaired(self):
        # C367: the computer is never told what the phone found, so the phone's words, its
        # status and its own check must each name the remedy: a check made on the computer.
        D.chart(self.home, "kept", "a chart", self.at(3))
        self.note_and_save(self.computer, "With a chart.", self.at(5))
        self.damage(partkeys.CHARTS)
        phone = self.phone(when=self.at(60))
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        remedy = ("If you also keep Etta in a folder on a computer, open Etta there and ask it to check your shared "
                  "record: it can repair this from that folder's own copy.")
        self.assertEqual(phone.said, ["One part of your saved record didn't pass its check: the charts the learner "
                                      "drew. Everything else is loaded. " + remedy])
        warnings = " ".join(synccmds.status(phone.home, now=self.at(61))["warnings"])
        self.assertIn("failed its check when the record was loaded", warnings)
        self.assertIn("`sync verify`", warnings)
        self.assertIn("computer", warnings)
        # The phone's own check cannot repair it, and says who can.
        reply = synccmds.verify(phone.home, surface="chat", now=self.at(62))
        for _ in range(20):
            if reply["step"] != "read":
                break
            answer = phone.surface.run_generic_step(copy.deepcopy(reply))
            reply = synccmds.verify(phone.home, saved=answer.get("file") or "none", now=self.at(62))
        self.assertEqual(reply["step"], "ready")
        self.assertIn("I can't repair the charts the learner drew from here", reply["say"])
        self.assertTrue(reply["say"].endswith(remedy), reply["say"])
        # The computer is told nothing by its own start; asked to check, it repairs the part.
        self.computer.now = self.at(120)
        self.assertEqual(self.computer.start()["step"], "ready")
        self.assertEqual(self.computer.said, [])
        self.assertEqual(synccmds.status(self.home, now=self.at(121))["warnings"], [])


class SandboxReset(FlowTest):

    def test_a_reset_sandbox_mid_save_reloads_and_leaves_the_store_undamaged(self):
        phone = self.phone()
        phone.start(slug=self.fake.slug, root=self.sandbox)
        documents = dict((path, doc["version"]) for path, doc in self.fake.documents("etta/").items())
        D.note(phone.home, "Lost with the sandbox.", self.at(65))
        field = sync.reply_field(phone.home, recorded=True, now=self.at(66))
        phone.surface.reset_sandbox(phone.home)
        with self.assertRaises(EttaError) as caught:
            phone.follow(dict(field["step"]))
        self.assertEqual(caught.exception.code, "E_NO_HOME")
        self.assertIn("sync next --start", caught.exception.fix)
        self.assertEqual(dict((path, doc["version"]) for path, doc in self.fake.documents("etta/").items()), documents)
        phone.now = self.at(70)
        self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox)["step"], "ready")
        self.assertSameRecord(self.home, phone.home)
        self.assertNotIn("Lost with the sandbox.", notes_of(phone.home))
        self.computer.now = self.at(80)
        self.assertEqual(self.computer.start()["step"], "ready")

class Joining(FlowTest):
    """What `sync link` does with this piece: a whole load for the comparison, then the join's
    replay and save (sync.begin_join_load, sync.join_details and sync.complete_join)."""

    def test_a_folder_with_its_own_history_is_combined_with_the_record_and_saved(self):
        twin = os.path.join(self.tmp, "Twin")
        shutil.copytree(self.home, twin, ignore=shutil.ignore_patterns(syncids.SYNC_DIR))
        D.note(twin, "Only in the old folder.", self.at(20))
        self.note_and_save(self.computer, "Only in the record.", self.at(21))
        laptop = D.Tutor(self.fake, self.fake.surface("laptop"), home=twin, now=self.at(30))
        first = sync.begin_join_load(twin, self.fake.slug, self.rec, surface="code", now=self.at(30))
        ready = laptop.follow(first)
        self.assertEqual(ready["step"], "ready")
        comparison = ready["join"]
        self.assertEqual(comparison["case"], syncjoin.BOTH_HAVE_WORK)
        self.assertIsNone(syncstate.read_link(twin))
        details = sync.join_details(twin, label="laptop", now=self.at(31))
        joined = syncjoin.join(twin, choice=syncjoin.COMBINE, incoming=syncload.record_dir(twin),
                               head=details["sync"]["head"], now=self.at(31), details=details, keep_marker=True)
        laptop.now = self.at(32)
        self.assertEqual(laptop.follow(sync.complete_join(twin, joined, now=self.at(32), surface="code", cur=D.CUR))["step"],
                         "ready")
        self.assertEqual(syncstate.read_link(twin)["rec"], self.rec)
        self.assertIsNone(syncstate.apply_pending(twin))
        self.assertEqual(sorted(notes_of(twin)), ["Only in the old folder.", "Only in the record."])
        self.assertFalse(sync.status_brief(twin)["unsaved"])
        self.assertStoreHolds(twin)

    def test_a_join_interrupted_before_it_was_recorded_is_finished_by_the_next_call(self):
        twin = os.path.join(self.tmp, "Twin")
        shutil.copytree(self.home, twin, ignore=shutil.ignore_patterns(syncids.SYNC_DIR))
        D.note(twin, "Only in the old folder.", self.at(20))
        self.note_and_save(self.computer, "Only in the record.", self.at(21))
        laptop = D.Tutor(self.fake, self.fake.surface("laptop"), home=twin, now=self.at(30))
        laptop.follow(sync.begin_join_load(twin, self.fake.slug, self.rec, surface="code", now=self.at(30)))
        details = sync.join_details(twin, label="laptop", now=self.at(31))
        syncjoin.join(twin, choice=syncjoin.COMBINE, incoming=syncload.record_dir(twin),
                      head=details["sync"]["head"], now=self.at(31), details=details, keep_marker=True)
        # The session ended before complete_join: the next `sync next` finishes the join first.
        laptop.now = self.at(40)
        self.assertEqual(laptop.next()["step"], "ready")
        self.assertEqual(syncstate.read_link(twin)["rec"], self.rec)
        self.assertEqual(sorted(notes_of(twin)), ["Only in the old folder.", "Only in the record."])
        self.assertStoreHolds(twin)

    def test_a_record_of_another_learner_is_refused_before_anything_is_read(self):
        other = D.new_learner(os.path.join(self.tmp, "Other"), "Ben", self.at(40))
        with self.assertRaises(EttaError) as caught:
            sync.begin_join_load(other, self.fake.slug, self.rec, now=self.at(41))
        self.assertEqual(caught.exception.code, syncpack.WRONG_RECORD)
        self.assertFalse(os.path.exists(os.path.join(other, syncids.SYNC_DIR)))



class TheJob(FlowTest):
    """C360: the job `sync next` keeps in step.json ("data") is made in one place and held to one
    list of its fields (sync.JOB). The driver checks it after every call of every flow
    (sync_driver.check_kept); here, what a job is made with, and what is not taken up."""

    def machine(self):
        return sync._Machine(self.home, syncstate.read_step(self.home), None, self.at(5), None)

    def job_in_progress(self):
        """A recorded change whose save was planned and never made: step.json keeps its job,
        waiting for the outcome of a write. Returns step.json."""
        D.note(self.home, "Planned, not yet written.", self.at(5))
        field = sync.reply_field(self.home, recorded=True, now=self.at(6))
        self.assertEqual(field["step"]["step"], "write")
        step = syncstate.read_step(self.home)
        self.assertIsNone(sync.job_problem(step["data"]))
        self.assertEqual((step["data"]["job"], step["data"]["finished"]), (sync.JOB_SAVE, False))
        return step

    def test_a_job_just_begun_has_every_field_the_table_marks_and_no_other(self):
        made = sorted(field.name for field in sync.JOB if sync.MADE in field.marks)
        fresh = {"slug": self.fake.slug, "rec": self.rec, "created_at": "2026-12-21T10:00:00Z", "name": None,
                 "label": "chat"}
        for job, stages in sorted(sync._JOBS.items()):
            machine = self.machine()
            machine.begin(job, fresh=fresh if job in (sync.JOB_FRESH, sync.JOB_JOIN) else None)
            self.assertIsNone(sync.job_problem(machine.ctx), job)
            self.assertEqual(sorted(name for name in machine.ctx if name != "fresh"), made, job)
            self.assertEqual([stage["name"] for stage in machine.ctx["stages"]], list(stages))
            self.assertEqual(shape.undeclared(machine.ctx, sync.JOB), [])
        self.assertEqual(sorted(field.name for field in sync.STAGE if sync.MADE in field.marks), ["name"])
        # Every stage a job can name has a function that runs it.
        self.assertEqual(sorted(sync._HANDLERS), sorted(sync.STAGES))

    def test_what_outlives_a_job_is_carried_into_the_next(self):
        machine = self.machine()
        machine.begin(sync.JOB_NEXT)
        machine.ctx.update(says=["One thing."], replay_says=[{"say": "Added.", "on_top": True}], replayed=["a1"],
                           ours=["a1"], moved=True, saved_ok=True, finished=True, check_record=True)
        machine.begin(sync.JOB_CLOSING)
        self.assertIsNone(sync.job_problem(machine.ctx))
        self.assertEqual([machine.ctx[name] for name in ("says", "replay_says", "replayed", "ours")],
                         [["One thing."], [{"say": "Added.", "on_top": True}], ["a1"], ["a1"]])
        self.assertEqual([machine.ctx[name] for name in ("moved", "saved_ok", "finished", "cannot", "presence")],
                         [False, False, False, None, None])
        self.assertNotIn("check_record", machine.ctx)
        self.assertEqual([stage for stage in machine.ctx["stages"] if stage["name"] == sync.STAGE_SAVE],
                         [{"name": sync.STAGE_SAVE, "closing": True}])

    def test_a_job_with_a_field_missing_unnamed_or_of_the_wrong_kind_is_not_taken_up(self):
        step = self.job_in_progress()
        kept = json.dumps(step)

        def spoiled(change):
            again = json.loads(kept)
            change(again["data"])
            return again["data"]

        for word, change in (
                ("moved", lambda job: job.pop("moved")),
                ("note", lambda job: job.update(note="added by hand")),
                ("stages[0].color", lambda job: job["stages"][0].update(color="red")),
                ("says", lambda job: job.update(says="One thing.")),
                ("waits", lambda job: job["stages"][0].update(waits=3)),
                ("job", lambda job: job.update(job="holiday")),
                ("stage", lambda job: job["stages"][0].update(name="dance")),
                ("phase", lambda job: job["stages"][0].update(phase="waning")),
                ("cannot.reason", lambda job: job.update(cannot={"kind": "refused"}))):
            job = spoiled(change)
            self.assertIn(word, sync.job_problem(job) or "", word)
            self.assertFalse(sync._is_ctx(job))
        for job in (None, [], "a job", {}):
            self.assertIsNotNone(sync.job_problem(job))
            self.assertFalse(sync._is_ctx(job))
        self.assertIsNone(sync.job_problem(json.loads(kept)["data"]))

    def test_a_stage_is_made_only_with_a_name_and_fields_the_table_has(self):
        self.assertEqual(sync._new_stage(sync.STAGE_SAVE, then_turns=1), {"name": sync.STAGE_SAVE, "then_turns": 1})
        for name, progress in (("dance", {}), (sync.STAGE_SAVE, {"color": "red"})):
            with self.assertRaises(ValueError):
                sync._new_stage(name, **progress)
        with self.assertRaises(ValueError):
            sync._new_job(sync.JOB_FRESH, None, fresh={"slug": self.fake.slug})

    def test_a_job_that_is_not_taken_up_is_begun_afresh_and_the_save_still_lands(self):
        step = self.job_in_progress()
        step["data"]["note"] = "added by hand"
        syncstate.write_step(self.home, step["printed"], surface=step["surface"], began=step["began"],
                             data=step["data"], waits_for=step["waits_for"], now=self.at(7))
        self.assertIsNone(self.machine().ctx)
        self.computer.now = self.at(8)
        self.assertEqual(self.computer.next()["step"], "ready")
        self.assertEqual(syncstate.read_step(self.home)["data"]["job"], sync.JOB_NEXT)
        self.assertEqual(sync.status_brief(self.home), {"linked": True, "unsaved": False, "unknown_outcome": False})
        self.assertStoreHolds(self.home)

    # Three fields are written only by a turn that no sitting above takes. The driver holds the
    # job to the table after every call here as everywhere, so each must be a field it names.

    def stages_kept(self):
        """Every stage step.json is given from here on, in the order written (a copy of each)."""
        kept, real = [], syncstate.write_step

        def write(home, printed, **fields):
            kept.extend(dict(stage) for stage in fields["data"]["stages"])
            return real(home, printed, **fields)

        patcher = mock.patch.object(syncstate, "write_step", write)
        patcher.start()
        self.addCleanup(patcher.stop)
        return kept

    def test_a_save_planned_again_once_an_earlier_one_is_settled_keeps_that_in_its_stage(self):
        D.note(self.home, "Planned twice.", self.at(5))
        kept, real, asked = self.stages_kept(), syncsave.plan, []

        def plan(home, **options):
            asked.append(options)
            if len(asked) == 1:     # as when an earlier save's outcome is not known yet
                return {"action": syncsave.THEN, "step": None, "then": syncsave.THEN_CHECK,
                        "reason": "An earlier save is not settled."}
            return real(home, **options)

        with mock.patch.object(syncsave, "plan", plan):
            self.computer.now = self.at(6)
            self.assertEqual(self.computer.next()["step"], "ready")
        self.assertIn({"name": sync.STAGE_SAVE, "then_turns": 1, "begun": True, "waits": sync.WAITS_WROTE}, kept)
        self.assertStoreHolds(self.home)

    def test_a_record_read_again_is_counted_in_the_load_stage(self):
        phone = self.phone()
        phone.start(slug=self.fake.slug, root=self.sandbox)
        self.note_and_save(self.computer, "Remember the sign rule.", self.at(80))
        kept, real, asked = self.stages_kept(), syncload.apply, []

        def apply(home, **options):
            asked.append(options)
            if len(asked) <= 2:     # as when the folder saved or loaded since the reads
                return {"applied": False, "status": syncload.STATUS_STALE}
            return real(home, **options)

        phone.now = self.at(200)
        with mock.patch.object(syncload, "apply", apply):
            self.assertEqual(phone.start(slug=self.fake.slug, root=self.sandbox, record=self.rec)["step"], "ready")
        self.assertEqual(sorted(set(stage["reloads"] for stage in kept if "reloads" in stage)), [1, 2])
        self.assertSameRecord(self.home, phone.home)

    def test_a_sitting_file_that_could_not_be_written_is_kept_with_the_save_that_could_not_be_made(self):
        phone = self.phone()
        phone.start(slug=self.fake.slug, root=self.sandbox)
        D.note(phone.home, "Studied on the bus.", self.at(65))
        phone.surface.refuse("quota", times=5)
        phone.now = self.at(66)
        failure = EttaError("E_WRITE_FAILED", "Cannot write the sitting file.", "Free some space.")
        with mock.patch.object(sync, "sitting_file", side_effect=failure):
            field, last = phone.save_recorded()
        self.assertEqual((last["step"], last.get("unsaved")), ("ready", True))
        self.assertIn("I couldn't make a file of it to download: Cannot write the sitting file.", phone.said_text())
        job = syncstate.read_step(phone.home)["data"]
        self.assertEqual(job["cannot"]["sitting_file_error"]["code"], "E_WRITE_FAILED")
        self.assertNotIn("file", job["cannot"])
        self.assertIsNone(sync.job_problem(job))


class NotLinked(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-syncflow-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = FakeStore()
        self.addCleanup(self.fake.close)
        self.home = D.new_learner(os.path.join(self.tmp, "Etta"), "Ada", self.fake.now())

    def test_a_folder_that_is_not_linked_is_never_touched(self):
        D.note(self.home, "Folder only.", self.fake.now())
        before = sorted(os.listdir(self.home))
        for kwargs in ({}, {"check": True}, {"closing": True}, {"start": True}, {"wrote": "3"}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(EttaError) as caught:
                    sync.next_step(home=self.home, now=self.fake.now(), **kwargs)
                self.assertEqual(caught.exception.code, syncstate.NOT_LINKED)
        self.assertIsNone(sync.reply_field(self.home, recorded=True))
        self.assertIsNone(sync.status_brief(self.home))
        self.assertEqual(sorted(os.listdir(self.home)), before)
        self.assertFalse(os.path.exists(os.path.join(self.home, syncids.SYNC_DIR)))
        self.assertEqual(self.fake.log, [])

    def test_wrong_command_lines_are_refused_with_nothing_changed(self):
        for kwargs in ({"start": True, "check": True}, {"saved": "f", "wrote": "2"}, {"cursor": "abc"},
                       {"slug": "x"}, {"start": True, "surface": "phone", "home": self.home},
                       {"start": True, "root": self.tmp}, {"start": True, "root": self.tmp, "slug": "s",
                                                           "record": "not a record"}):
            with self.subTest(kwargs=kwargs):
                kwargs.setdefault("home", None)
                with self.assertRaises(EttaError) as caught:
                    sync.next_step(now=self.fake.now(), **kwargs)
                self.assertEqual(caught.exception.code, "E_USAGE")
                self.assertTrue(caught.exception.message.startswith("Wrong command line: "))

    def test_a_missing_folder_says_how_to_load_the_record_again(self):
        with self.assertRaises(EttaError) as caught:
            sync.next_step(home=os.path.join(self.tmp, "gone"), now=self.fake.now())
        self.assertEqual(caught.exception.code, "E_NO_HOME")
        self.assertIn("reset", caught.exception.message)
        self.assertIn("--root", caught.exception.fix)

    def test_a_page_with_no_learners_is_ready_with_none_found(self):
        tutor = D.Tutor(self.fake, self.fake.default, kind="chat")
        ready = tutor.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))
        self.assertEqual(ready["step"], "ready")
        self.assertEqual(ready.get("found"), 0)


if __name__ == "__main__":
    unittest.main()
