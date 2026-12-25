"""Tests for saving a linked folder to the shared learner record (docs/design/SYNC.md, sections
2.4 to 2.6, 5.1 and 6.5): the save plan and its head, the documents and plan.json in out/, the
write steps, and what happens after each reply: confirmation, a lost reply, every kind of
refusal, a head read that decides, a save stopped partway and resumed, stray documents, and
keys not held.

Real Etta folders are made with the engine's own init and changed with its own commands; the
store is the stand-in of tests/sync_fake_store.py, driven the way a tutor drives it: each step
printed is carried out exactly as printed, and its reply goes back to the function named after
it.
"""

import copy
import datetime
import functools
import hashlib
import itertools
import json
import os
import random
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants as C  # noqa: E402
from ettalib import lessons, partkeys, shape, store, synccmds, syncids, syncpack, syncsave  # noqa: E402
from ettalib import syncstate, syncsteps  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

import sync_driver  # noqa: E402
import sync_retired  # noqa: E402
from sync_fake_store import FakeStore, ReplyLost, SittingStopped, StoreRefused, version_of  # noqa: E402

NOW = datetime.datetime(2026, 12, 21, 10, 0, tzinfo=datetime.timezone.utc)


def at(minutes=0, days=0):
    return NOW + datetime.timedelta(days=days, minutes=minutes)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(folder, skip_sync=True):
    """Every file under `folder`: {relative path: (size, mtime_ns, SHA-256)}; .etta-sync/ left out."""
    out = {}
    for root, dirs, files in os.walk(folder):
        if skip_sync and syncids.SYNC_DIR in dirs:
            dirs.remove(syncids.SYNC_DIR)
        for name in files:
            path = os.path.join(root, name)
            with open(path, "rb") as handle:
                data = handle.read()
            out[os.path.relpath(path, folder).replace(os.sep, "/")] = (
                len(data), os.stat(path).st_mtime_ns, sha(data))
    return out


def carried(home):
    """{path: (SHA-256, modification time as text)} of every file the record carries."""
    out = {}
    for key, entries in partkeys.carried_files(home)["parts"].items():
        for entry in entries:
            with open(os.path.join(home, *entry["path"].split("/")), "rb") as handle:
                out[entry["path"]] = (sha(handle.read()), str(entry["mtime_ns"]))
    return out


class SaveTest(unittest.TestCase):
    """An Etta folder linked to a record in a stand-in store, and a tutor driving its saves."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-syncsave-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = FakeStore()
        self.addCleanup(self.store.close)
        self.surface = self.store.default
        self.home = self.new_home("Etta")
        self.link(self.home)
        self.rec = syncstate.read_link(self.home)["rec"]
        self.head_path = syncids.head_path(self.rec)
        self.hold_plans_to_the_table()

    def hold_plans_to_the_table(self):
        """C360: every plan.json a test of this file makes the engine write is one the table of
        its fields names (syncsave.PLAN): no field missing, none unnamed, none of the wrong kind."""
        def checked(real):
            def write(*args, **kwargs):
                written = real(*args, **kwargs)
                if written.get("kind") == syncsave.PLAN_KIND:
                    self.assertIsNone(syncsave.plan_problem(written), written)
                return written
            return write
        for name in ("write_plan", "mark_plan_refused"):
            patcher = mock.patch.object(syncstate, name, checked(getattr(syncstate, name)))
            patcher.start()
            self.addCleanup(patcher.stop)

    # --- folders -------------------------------------------------------------------------------

    def new_home(self, name, learner="Sam", when=NOW):
        home = os.path.join(self.tmp, name)
        store.init_home(home, {}, {"name": learner}, now=when)
        return home

    def link(self, home, label="computer"):
        state = store.load(home)
        learner = {"created_at": state["created_at"], "name": state["learner"]["name"]}
        return syncstate.write_link(home, syncstate.make_link(self.store.slug, learner, label, now=NOW), replace=True)

    def copy_device(self, name, label="phone chat"):
        """Another device holding this folder as it is now (its sync state included), with its own id."""
        other = os.path.join(self.tmp, name)
        shutil.copytree(self.home, other)
        self.link(other, label)
        return other

    def note(self, home=None, text="a note", when=None):
        """A recorded change: a note, through the engine's own command."""
        home = home or self.home
        state = store.load(home)
        lessons.add_note(home, state, text, when or at(1))
        return state

    def write(self, rel, data, home=None, mtime_ns=None):
        if isinstance(data, str):
            data = data.encode("utf-8")
        store.write_raw(home or self.home, rel, data, mtime_ns)

    # --- the tutor ------------------------------------------------------------------------------

    def drive(self, result, home=None, surface=None, retry_keys=True, now=None):
        """Carry out each step printed, give its reply to the function named after it, and return
        the first result that is not a write or a read of the head (or {"action": "stopped"}
        when the sitting stopped before a call)."""
        home = home or self.home
        surface = surface or self.surface
        for _ in range(200):
            action = result["action"]
            if action == syncsave.WRITE:
                step = result["step"]
                try:
                    reply = surface.run_code_step(step)
                except StoreRefused as refusal:
                    result = syncsave.refused(home, refusal.first_line, now=now)
                    continue
                except ReplyLost:
                    result = syncsave.lost(home, retry_keys=retry_keys)
                    continue
                except SittingStopped:
                    return {"action": "stopped"}
                # C356: a step of a save of several calls names its call, and the report repeats it.
                result = syncsave.confirm(home, version_of(reply, self.confirm_path(step)), now=now,
                                          call=self.call_of(step))
            elif action == syncsave.READ_HEAD:
                try:
                    head, version = self.read_head(result["step"], surface)
                except SittingStopped:
                    return {"action": "stopped"}
                result = syncsave.settle(home, head, version, now=now)
            else:
                return result
        self.fail("the save never ended")

    @staticmethod
    def call_of(step):
        """The call a write step names in the command for its reply (`--call`), or None."""
        words = step["then"].split()
        return words[words.index("--call") + 1] if "--call" in words else None

    @staticmethod
    def confirm_path(step):
        paths = [item["path"] for item in step["documents"]]
        heads = [path for path in paths if path.endswith("/p/head")]
        return heads[0] if heads else paths[-1]

    def read_head(self, step, surface=None):
        """A read of the head, as printed, and its saved file parsed: (data, version) or (None, None)."""
        reply = (surface or self.surface).run_code_step(step)
        if not reply.get("file"):
            return None, None
        found = syncsteps.read_saved(reply["file"])["documents"]
        self.assertEqual(len(found), 1)
        return found[0]["data"], found[0]["version"]

    def save(self, home=None, now=None, surface=None, **options):
        result = self.drive(syncsave.plan(home or self.home, now=now or at(2), **options), home=home,
                            surface=surface, now=now)
        self.assertEqual(result["action"], syncsave.CONFIRMED, result)
        return result

    # --- the store ------------------------------------------------------------------------------

    def store_head(self):
        doc = self.store.document(self.head_path)
        return (None, None) if doc is None else (syncpack.read_head(doc["data"]), doc["version"])

    def read_record(self, head=None):
        """What a reader finds in the store: every file of the head given (by default the store's),
        checked part by part. Fails when any part does not pass its checks."""
        if head is None:
            head, _ = self.store_head()
        docs = dict((path.rsplit("/", 1)[1], doc["data"])
                    for path, doc in self.store.documents(syncids.parts_collection(self.rec) + "/").items())
        found = sync_retired.unpack_record(head, docs)
        self.assertEqual(found["failed"], {})
        return dict((path, (item["sha256"], item["mtime_ns"])) for path, item in found["files"].items())

    def listed(self):
        """{slot id: (version, data)} of every document in etta/<record id>/p, as a full listing gives."""
        prefix = syncids.parts_collection(self.rec) + "/"
        return dict((path[len(prefix):], (doc["version"], doc["data"]))
                    for path, doc in self.store.documents(prefix).items() if "/" not in path[len(prefix):])

    def plan_json(self, home=None):
        with open(syncstate.plan_file(home or self.home), encoding="utf-8") as handle:
            return json.load(handle)


# --- the plan and its head --------------------------------------------------------------------------

class FirstSave(SaveTest):

    def test_a_first_save_writes_the_head_and_the_directory_entry_create_only(self):
        result = syncsave.plan(self.home, now=at(2))
        self.assertEqual(result["action"], syncsave.WRITE)
        step = result["step"]
        by_path = dict((item["path"], item) for item in step["documents"])
        entry = syncids.entry_path(self.rec)
        self.assertEqual(by_path[self.head_path]["expect_version"], syncsteps.NEW)
        self.assertEqual(by_path[entry]["expect_version"], syncsteps.NEW)
        self.assertTrue(all(item["expect_version"] == syncsteps.NEW for item in step["documents"]),
                        "nothing exists yet, so every document is created")
        self.assertTrue(all("ifVersion" not in item for item in step["code_args"]["files"]))
        self.assertEqual(step["code_tool"], syncsteps.TOOL_WRITE_FILES)
        self.assertEqual(step["code_args"]["idempotencyKey"], step["retry_key"])
        self.assertIn(self.head_path, step["then"])
        confirmed = self.drive(result)
        self.assertEqual(confirmed["action"], syncsave.CONFIRMED)
        self.assertEqual((confirmed["gen"], confirmed["version"]), (1, 1))
        written = self.store.document(entry)
        self.assertEqual(written["data"]["rec"], self.rec)
        self.assertEqual(written["data"]["name"], "Sam")
        self.assertEqual(written["data"]["created_at"], store.load(self.home)["created_at"])
        self.assertEqual(self.read_record(), carried(self.home))

    def test_the_documents_and_the_plan_are_written_into_out(self):
        result = syncsave.plan(self.home, now=at(2))
        out = syncstate.out_dir(self.home)
        record = self.plan_json()
        self.assertEqual(record["plan"], result["plan"])
        self.assertEqual(record["outcome"], syncstate.OUTCOME_UNKNOWN)
        self.assertEqual(syncstate.plan_outcome(self.home), syncstate.OUTCOME_UNKNOWN)
        for item in result["step"]["documents"]:
            self.assertEqual(os.path.dirname(item["from_file"]), out)
            with open(item["from_file"], "rb") as handle:
                data = handle.read()
            planned = [doc for call in record["calls"] for doc in call["documents"] if doc["path"] == item["path"]][0]
            self.assertEqual((len(data), sha(data)), (planned["bytes"], planned["sha256"]))
            json.loads(data.decode("ascii"))
        self.assertEqual(result["step"]["retry_key"],
                         syncsteps.compute_retry_key([dict(item, sha256=doc["sha256"]) for item, doc in zip(
                             result["step"]["documents"], record["calls"][0]["documents"])]))

    def test_a_folder_that_is_not_linked_is_not_saved(self):
        other = self.new_home("Other", "Ada", at(5))
        with self.assertRaises(EttaError) as caught:
            syncsave.plan(other, now=at(6))
        self.assertEqual(caught.exception.code, syncstate.NOT_LINKED)
        self.assertFalse(os.path.exists(os.path.join(other, syncids.SYNC_DIR)))

    def test_the_learner_s_own_files_are_never_written(self):
        self.save()
        self.note()
        before = snapshot(self.home)
        result = syncsave.plan(self.home, now=at(3))
        self.assertEqual(snapshot(self.home), before)
        self.drive(result)
        self.assertEqual(snapshot(self.home), before)


class TheHead(SaveTest):

    def saves_over_days(self, days, per_day=1):
        """One save a study day, after a note: the core of each day is kept in the head."""
        self.save(now=at(2))
        for day in range(1, days + 1):
            for number in range(per_day):
                self.note(text="day %d note %d" % (day, number), when=at(10 + number, days=day))
                self.save(now=at(11 + number, days=day))

    def test_the_new_head_has_every_field_of_section_2_4(self):
        self.write("projects/rocket/photo.bin", os.urandom(C.PROJECT_FILE_MAX_BYTES + 1))
        self.saves_over_days(3)
        head, version = self.store_head()
        state = store.load(self.home)
        link = syncstate.read_link(self.home)
        self.assertEqual(head["etta"], C.SYNC_FORMAT)
        self.assertEqual(head["rec"], self.rec)
        self.assertEqual(head["learner"], {"created_at": state["created_at"], "name": "Sam"})
        self.assertEqual(head["gen"], 4)
        self.assertEqual(version, 4)
        self.assertEqual(head["device"], link["device"])
        self.assertEqual(head["saved_at"], "2026-12-24T10:11:00Z")
        self.assertEqual(head["seq"], state["seq"])
        self.assertEqual(head["tip"], syncsave.tip_of(self.home, state["seq"]))
        self.assertEqual(len(head["tip"]), 64)
        self.assertEqual(head["chain"][0], {"gen": 4, "plan": head["plan"], "seq": head["seq"], "tip": head["tip"]})
        self.assertEqual([link["gen"] for link in head["chain"]], [4, 3, 2, 1])
        self.assertEqual(head["skill"], syncpack.skill_versions())
        self.assertEqual(sorted(head["parts"]), sorted(partkeys.carried_files(self.home)["parts"]))
        self.assertEqual([entry["date"] for entry in head["keep"]], ["2026-12-23", "2026-12-22", "2026-12-21"])
        self.assertEqual(head["parts"]["core"]["date"], "2026-12-24")
        self.assertEqual(head["open"], [{"device": link["device"], "label": "computer", "began": "2026-12-24T10:11:00Z",
                                         "last_save": "2026-12-24T10:11:00Z", "closed": 0}])
        self.assertEqual(head["stored_bytes"], sum(entry["bytes"] for entry in head["parts"].values())
                         + sum(entry["bytes"] for entry in head["keep"]))
        self.assertEqual(head["left_out"], 1, "the photo over the project limit stays on this computer")
        self.assertEqual(head["checksum"], syncids.head_checksum(head))
        self.assertNotIn("hot", head)
        self.assertNotIn(partkeys.LOOSE, head["parts"])
        self.assertIsInstance(head["free"], list)
        self.assertEqual(self.read_record(), carried(self.home))

    def test_the_chain_holds_the_last_thirty_heads_newest_first(self):
        self.save(now=at(2))
        for number in range(34):
            self.note(text="note %d" % number, when=at(10 + 2 * number))
            self.save(now=at(11 + 2 * number))
        head, _ = self.store_head()
        self.assertEqual(head["gen"], 35)
        self.assertEqual([link["gen"] for link in head["chain"]], list(range(35, 5, -1)))

    def test_the_head_keeps_the_cores_of_the_last_seven_study_days(self):
        self.saves_over_days(10, per_day=2)
        head, _ = self.store_head()
        self.assertEqual([entry["date"] for entry in head["keep"]],
                         ["2026-12-30", "2026-12-29", "2026-12-28", "2026-12-27", "2026-12-26", "2026-12-25",
                          "2026-12-24"])
        named = syncpack.named_slots(head)
        self.assertTrue(all(item[0] not in named for item in head["free"]))
        self.read_record()
        for entry, part, error in syncpack.iter_kept_cores(head, dict(
                (slot, data) for slot, (_, data) in self.listed().items())):
            self.assertIsNone(error)

    def test_the_sequence_number_and_tip_come_from_the_history(self):
        self.save()
        state = self.note(when=at(30))
        history = store.history_paths(self.home)[-1]
        with open(history, "rb") as handle:
            last = handle.read().splitlines()[-1]
        self.assertEqual(syncsave.tip_of(self.home, state["seq"]), syncids.tip_hash(last))
        self.assertEqual(syncsave.tip_of(self.home, 10 ** 6), "")
        self.save(now=at(31))
        head, _ = self.store_head()
        self.assertEqual((head["seq"], head["tip"]), (state["seq"], syncids.tip_hash(last)))

    def test_only_the_keys_that_changed_get_new_parts(self):
        self.write("charts/growth.svg", "<svg>growth</svg>")
        self.save()
        before, _ = self.store_head()
        self.note(when=at(30))
        result = syncsave.plan(self.home, now=at(31))
        record = self.plan_json()
        self.assertEqual(record["keys"], ["core", "log-2026-12-3"])
        self.drive(result)
        after, _ = self.store_head()
        self.assertEqual(after["parts"]["charts"], before["parts"]["charts"])
        self.assertNotEqual(after["parts"]["core"]["pid"], before["parts"]["core"]["pid"])

    def test_a_key_whose_files_are_all_gone_is_dropped_and_its_slots_freed(self):
        self.write("charts/growth.svg", "<svg>growth</svg>")
        self.save()
        before, _ = self.store_head()
        os.remove(os.path.join(self.home, "charts", "growth.svg"))
        self.save(now=at(31))
        after, _ = self.store_head()
        self.assertNotIn("charts", after["parts"])
        slots = [item[0] for item in before["parts"]["charts"]["slots"]]
        self.assertEqual([[item[0], item[2]] for item in after["free"] if item[0] in slots],
                         [[slot, after["gen"]] for slot in slots])
        self.assertEqual(self.read_record(), carried(self.home))

    def test_free_slots_freed_a_commit_earlier_are_reused_at_their_recorded_version(self):
        self.save()
        for number in range(3):
            self.note(text="note %d" % number, when=at(30 + number))
            base, _ = self.store_head()
            result = syncsave.plan(self.home, now=at(31 + number))
            reused = [item for item in result["step"]["documents"]
                      if item["path"] != self.head_path and item["expect_version"] != syncsteps.NEW]
            eligible = dict((item[0], item[1]) for item in base["free"] if item[2] < base["gen"])
            for item in reused:
                slot = item["path"].rsplit("/", 1)[1]
                self.assertEqual(item["expect_version"], eligible[slot])
            self.drive(result)
            head, _ = self.store_head()
            for item in reused:
                slot = item["path"].rsplit("/", 1)[1]
                self.assertEqual(syncpack.named_slots(head)[slot], item["expect_version"] + 1)
                self.assertEqual(self.store.document(item["path"])["version"], item["expect_version"] + 1)
        self.assertTrue(reused, "by the fourth save, slots freed earlier are reused")

    def test_nothing_is_saved_when_nothing_changed(self):
        self.save()
        result = syncsave.plan(self.home, now=at(5))
        self.assertEqual(result["action"], syncsave.NOTHING)
        self.assertIsNone(syncstate.read_plan(self.home))

    def test_closing_marks_the_sitting_closed_even_with_nothing_changed(self):
        self.save()
        result = self.save(now=at(40), force=True, closed=True, began="2026-12-21T09:30:00Z")
        head, _ = self.store_head()
        self.assertEqual(head["gen"], 2)
        self.assertEqual(head["open"][0]["closed"], 1)
        self.assertEqual(head["open"][0]["began"], "2026-12-21T09:30:00Z")
        self.assertEqual(result["keys"], [])

    def test_presence_keeps_another_device_that_saved_recently(self):
        self.save()
        phone = self.copy_device("Phone")
        self.note(phone, when=at(10))
        self.save(home=phone, now=at(11))
        # This computer loads the phone's save (its files and base, as a load would leave them,
        # with this computer's own link kept), then saves a change of its own.
        link_file = os.path.join(self.home, syncids.SYNC_DIR, syncids.LINK_FILE)
        with open(link_file, "rb") as handle:
            own_link = handle.read()
        shutil.rmtree(self.home)
        shutil.copytree(phone, self.home)
        with open(link_file, "wb") as handle:
            handle.write(own_link)
        self.note(when=at(20))
        self.save(now=at(21))
        head, _ = self.store_head()
        self.assertEqual(sorted(item["label"] for item in head["open"]), ["computer", "phone chat"])
        self.assertEqual(head["open"][0]["device"], syncstate.read_link(self.home)["device"])
        self.assertEqual(head["open"][1]["device"], syncstate.read_link(phone)["device"])


# --- confirmation ------------------------------------------------------------------------------------

class Confirmation(SaveTest):

    def test_only_the_expected_version_confirms_a_save(self):
        self.save()
        self.note(when=at(30))
        base_before = syncstate.read_base(self.home)
        result = syncsave.plan(self.home, now=at(31))
        self.surface.run_code_step(result["step"])
        for wrong in (1, 3, 0, "3", "two", None, True, 2.5, "2.0", ""):
            answer = syncsave.confirm(self.home, wrong)
            self.assertEqual(answer["action"], syncsave.READ_HEAD, wrong)
            self.assertEqual(answer["step"]["path"], self.head_path)
            self.assertEqual(syncstate.read_base(self.home)["version"], base_before["version"],
                             "a wrong number never marks a save done")
        head, version = self.read_head(answer["step"])
        settled = syncsave.settle(self.home, head, version, now=at(32))
        self.assertEqual(settled["action"], syncsave.CONFIRMED)
        self.assertEqual(syncstate.read_base(self.home)["version"], 2)

    def test_the_version_typed_after_wrote_is_read_as_a_whole_number(self):
        self.save()
        self.note(when=at(30))
        result = syncsave.plan(self.home, now=at(31))
        self.surface.run_code_step(result["step"])
        self.assertEqual(syncsave.confirm(self.home, " 2 ", now=at(32))["action"], syncsave.CONFIRMED)

    def test_a_confirmed_save_is_recorded_in_base_then_index_and_out_is_cleared(self):
        self.save()
        self.note(when=at(30))
        result = syncsave.plan(self.home, now=at(31))
        plan_id = result["plan"]
        reply = self.surface.run_code_step(result["step"])
        confirmed = syncsave.confirm(self.home, version_of(reply, self.head_path), now=at(32))
        self.assertEqual(confirmed["action"], syncsave.CONFIRMED)
        self.assertFalse(confirmed["behind"])
        base = syncstate.read_base(self.home)
        self.assertEqual((base["head"]["plan"], base["version"], base["how"]), (plan_id, 2, syncstate.HOW_SAVED))
        self.assertEqual([entry["plan"] for entry in base["chain"]][:1], [plan_id])
        index = syncstate.read_index(self.home)
        self.assertEqual((index["gen"], index["plan"]), (2, plan_id))
        self.assertEqual(os.listdir(syncstate.out_dir(self.home)), [])
        found = syncstate.scan(self.home)
        self.assertTrue(found["trusted"])
        self.assertFalse(found["unsaved"])
        self.assertEqual(found["hashed"], 0)

    def test_a_reply_with_no_save_waiting_changes_nothing(self):
        self.save()
        for answer in (syncsave.confirm(self.home, 1), syncsave.lost(self.home),
                       syncsave.refused(self.home, "version_mismatch: nope"), syncsave.resume(self.home),
                       syncsave.settle(self.home, None, None), syncsave.check(self.home)):
            self.assertEqual(answer["action"], syncsave.NOTHING)
            self.assertTrue(answer["reason"].endswith("."))
        self.assertIsNone(syncsave.pending(self.home))

    def test_a_recording_cut_short_is_finished_before_the_next_plan(self):
        self.save()
        self.note(when=at(30))
        result = syncsave.plan(self.home, now=at(31))
        plan_id = result["plan"]
        self.surface.run_code_step(result["step"])
        # The engine stopped after base.json, before index.json and out/: as if it crashed there.
        with open(syncstate.out_file(self.home, syncsave.HEAD_FILE), "rb") as handle:
            head = json.loads(handle.read().decode("ascii"))
        syncstate.write_base(self.home, head, 2, syncstate.HOW_SAVED, now=at(32))
        self.assertEqual(syncstate.plan_outcome(self.home), syncstate.OUTCOME_CONFIRMED)
        self.assertNotEqual(syncstate.read_index(self.home)["plan"], plan_id)
        answer = syncsave.plan(self.home, now=at(33))
        self.assertEqual(answer["action"], syncsave.NOTHING)
        self.assertEqual(syncstate.read_index(self.home)["plan"], plan_id)
        self.assertEqual(os.listdir(syncstate.out_dir(self.home)), [])

    def test_a_save_of_several_calls_confirms_each_call_by_its_last_document(self):
        syncstate.set_call_limit(self.home, {"documents": 2})
        result = syncsave.plan(self.home, now=at(2))
        record = self.plan_json()
        self.assertGreater(len(record["calls"]), 1)
        for number, call in enumerate(record["calls"]):
            self.assertLessEqual(len(call["documents"]), 2)
            self.assertEqual(call["commit"], number == len(record["calls"]) - 1)
            self.assertEqual(call["confirm_path"], self.head_path if call["commit"] else call["documents"][-1]["path"])
        step = result["step"]
        self.surface.run_code_step(step)
        # C356: the report names its call, as the step printed it; the wrong number still reads the head.
        self.assertEqual(syncsave.confirm(self.home, 2, call=self.call_of(step))["action"], syncsave.READ_HEAD,
                         "a new slot is at version 1")
        self.assertEqual(self.drive(syncsave.check(self.home))["action"], syncsave.CONFIRMED)
        self.assertEqual(self.read_record(), carried(self.home))


# --- lost replies --------------------------------------------------------------------------------------

class LostReplies(SaveTest):

    def setUp(self):
        SaveTest.setUp(self)
        self.save()
        self.note(when=at(30))

    def test_a_lost_reply_is_sent_again_once_under_the_same_key(self):
        result = syncsave.plan(self.home, now=at(31))
        self.surface.lose_reply(applied=True)
        with self.assertRaises(ReplyLost):
            self.surface.run_code_step(result["step"])
        again = syncsave.lost(self.home)
        self.assertEqual(again["action"], syncsave.WRITE)
        self.assertTrue(again["resent"])
        self.assertEqual(again["step"], result["step"], "the same documents under the same key")
        reply = self.surface.run_code_step(again["step"])
        self.assertEqual(version_of(reply, self.head_path), 2, "the store gives back the first result")
        self.assertEqual(syncsave.confirm(self.home, 2, now=at(32))["action"], syncsave.CONFIRMED)
        self.assertEqual(self.store.document(self.head_path)["version"], 2, "nothing was written twice")
        self.assertEqual([entry["outcome"] for entry in self.store.calls(kind="write")][-2:],
                         ["reply lost", "repeated"])

    def test_a_second_lost_reply_reads_the_head_which_decides(self):
        result = syncsave.plan(self.home, now=at(31))
        self.surface.lose_reply(applied=True)
        self.surface.lose_reply(after=1, applied=True)
        with self.assertRaises(ReplyLost):
            self.surface.run_code_step(result["step"])
        again = syncsave.lost(self.home)
        with self.assertRaises(ReplyLost):
            self.surface.run_code_step(again["step"])
        decide = syncsave.lost(self.home)
        self.assertEqual(decide["action"], syncsave.READ_HEAD)
        self.assertEqual(self.drive(decide)["action"], syncsave.CONFIRMED)
        self.assertEqual(self.store.document(self.head_path)["version"], 2)

    def test_without_retry_keys_the_head_is_read_before_any_resend(self):
        phone = self.store.surface("no-keys", retry_keys=False)
        result = syncsave.plan(self.home, now=at(31))
        phone.lose_reply(applied=True)
        with self.assertRaises(ReplyLost):
            phone.run_code_step(result["step"])
        writes = len(self.store.calls(kind="write"))
        decide = syncsave.lost(self.home, retry_keys=False)
        self.assertEqual(decide["action"], syncsave.READ_HEAD)
        confirmed = self.drive(decide, surface=phone, retry_keys=False)
        self.assertEqual(confirmed["action"], syncsave.CONFIRMED)
        self.assertEqual(len(self.store.calls(kind="write")), writes, "no write was sent again")

    def test_without_retry_keys_a_call_that_never_arrived_is_planned_afresh(self):
        phone = self.store.surface("no-keys", retry_keys=False)
        result = syncsave.plan(self.home, now=at(31))
        first = self.plan_json()
        phone.lose_reply(applied=False)
        with self.assertRaises(ReplyLost):
            phone.run_code_step(result["step"])
        decide = syncsave.lost(self.home, retry_keys=False)
        head, version = self.read_head(decide["step"], phone)
        fresh = syncsave.settle(self.home, head, version, now=at(32))
        self.assertEqual(fresh["action"], syncsave.WRITE)
        second = self.plan_json()
        self.assertNotEqual(second["plan"], first["plan"])
        self.assertNotEqual(fresh["step"]["retry_key"], result["step"]["retry_key"])
        old_pids = set(doc["path"] for call in first["calls"] for doc in call["documents"])
        self.assertEqual(self.drive(fresh, surface=phone, retry_keys=False)["action"], syncsave.CONFIRMED)
        head, _ = self.store_head()
        self.assertEqual(head["plan"], second["plan"])
        self.assertTrue(old_pids)
        self.assertEqual(self.read_record(), carried(self.home))

    def test_a_later_check_confirms_from_the_head_without_writing_twice(self):
        result = syncsave.plan(self.home, now=at(31))
        self.surface.lose_reply(applied=True)
        with self.assertRaises(ReplyLost):
            self.surface.run_code_step(result["step"])
        # A new turn: nobody reported anything. The next recorded change cannot plan a save.
        self.note(text="another", when=at(40))
        waiting = syncsave.plan(self.home, now=at(41))
        self.assertEqual((waiting["action"], waiting["then"]), (syncsave.THEN, "sync next --check"))
        writes = len(self.store.calls(kind="write"))
        confirmed = self.drive(syncsave.check(self.home))
        self.assertEqual(confirmed["action"], syncsave.CONFIRMED)
        self.assertEqual(len(self.store.calls(kind="write")), writes)
        self.assertTrue(syncstate.scan(self.home)["unsaved"], "the note made after the plan is still to save")
        self.save(now=at(42))
        self.assertEqual(self.read_record(), carried(self.home))

    def test_a_head_naming_the_plan_in_its_chain_confirms_it_and_says_the_folder_is_behind(self):
        result = syncsave.plan(self.home, now=at(31))
        mine = result["plan"]
        self.surface.lose_reply(applied=True)
        self.surface.lose_reply(after=1, applied=True)
        with self.assertRaises(ReplyLost):
            self.surface.run_code_step(result["step"])
        with self.assertRaises(ReplyLost):
            self.surface.run_code_step(syncsave.lost(self.home)["step"])
        # Another device loaded this head and saved on top of it before this folder heard back.
        head, version = self.store_head()
        newer = syncpack.plan_save(head, version, {}, self.rec, head["learner"], "pnewerplan0", "dphone0000",
                                   "2026-12-21T11:00:00Z", head["seq"] + 1, "b" * 64)
        self.store.put_document(self.head_path, newer["head"])
        decide = syncsave.lost(self.home)
        data, read_version = self.read_head(decide["step"])
        confirmed = syncsave.settle(self.home, data, read_version, now=at(33))
        self.assertEqual(confirmed["action"], syncsave.CONFIRMED)
        self.assertTrue(confirmed["behind"])
        self.assertEqual((confirmed["head"]["plan"], confirmed["head_version"]), ("pnewerplan0", 3))
        base = syncstate.read_base(self.home)
        self.assertEqual((base["head"]["plan"], base["version"]), (mine, 2), "the folder holds its own save")


# --- refusals ----------------------------------------------------------------------------------------------

class Refusals(SaveTest):

    def test_a_stale_save_is_refused_whole(self):
        self.save()
        phone = self.copy_device("Phone")
        self.note(phone, text="from the phone", when=at(10))
        self.save(home=phone, now=at(11))
        before = self.store.documents("etta/")
        self.note(text="from the computer", when=at(12))
        result = syncsave.plan(self.home, now=at(13))
        moved = self.drive(result)
        self.assertEqual(moved["action"], syncsave.MOVED)
        self.assertEqual(self.store.documents("etta/"), before, "nothing of the stale save was written")
        self.assertEqual(moved["head"]["device"], syncstate.read_link(phone)["device"])
        self.assertEqual(moved["version"], 2)
        self.assertEqual(syncstate.plan_outcome(self.home), syncstate.OUTCOME_REFUSED)
        self.assertEqual(syncstate.read_base(self.home)["version"], 1, "the folder's base is untouched")
        self.assertEqual(self.read_record(), carried(phone))

    def test_a_first_save_is_refused_when_a_head_already_exists(self):
        phone = self.copy_device("Phone")
        self.save(home=phone, now=at(3))
        before = self.store.documents("etta/")
        self.note(when=at(4))
        moved = self.drive(syncsave.plan(self.home, now=at(5)))
        self.assertEqual(moved["action"], syncsave.MOVED)
        self.assertEqual(self.store.documents("etta/"), before)
        self.assertEqual(moved["head"]["device"], syncstate.read_link(phone)["device"])
        self.assertEqual(self.read_record(), carried(phone))

    def planned_part_ids(self):
        """{key: part id} of the parts the save in out/ writes, from the head it would commit."""
        with open(syncstate.out_file(self.home, syncsave.HEAD_FILE), encoding="ascii") as handle:
            head = json.load(handle)
        return dict((key, head["parts"][key]["pid"]) for key in self.plan_json()["keys"])

    def test_a_rate_refusal_waits_then_plans_afresh_with_fresh_part_ids_and_key(self):
        self.save()
        self.note(when=at(30))
        result = syncsave.plan(self.home, now=at(31))
        first = self.plan_json()
        first_parts = self.planned_part_ids()
        self.surface.refuse("rate")
        with self.assertRaises(StoreRefused) as caught:
            self.surface.run_code_step(result["step"])
        wait = syncsave.refused(self.home, caught.exception.first_line)
        self.assertEqual(wait["action"], syncsave.WAIT)
        self.assertEqual(wait["step"]["seconds"], C.RATE_WAIT_SECONDS)
        self.assertEqual(syncstate.plan_outcome(self.home), syncstate.OUTCOME_REFUSED)
        self.store.advance(C.RATE_WAIT_SECONDS)
        fresh = syncsave.plan(self.home, now=at(32))
        second = self.plan_json()
        second_parts = self.planned_part_ids()
        self.assertNotEqual(second["plan"], first["plan"])
        self.assertNotEqual(fresh["step"]["retry_key"], result["step"]["retry_key"])
        self.assertEqual(sorted(second_parts), sorted(first_parts))
        self.assertFalse(set(second_parts.values()) & set(first_parts.values()), "every part id is new")
        self.assertEqual(self.drive(fresh)["action"], syncsave.CONFIRMED)
        head, _ = self.store_head()
        self.assertEqual(head["plan"], second["plan"])
        self.assertEqual(self.read_record(), carried(self.home))

    def test_every_fresh_plan_has_new_part_ids_and_slots(self):
        self.save()
        self.note(when=at(30))
        syncsave.plan(self.home, now=at(31))
        first_parts = self.planned_part_ids()
        first_slots = set(doc["path"] for call in self.plan_json()["calls"] for doc in call["documents"])
        syncstate.mark_plan_refused(self.home, "rate_limited: wait")
        syncsave.plan(self.home, now=at(32))
        second_parts = self.planned_part_ids()
        second_slots = set(doc["path"] for call in self.plan_json()["calls"] for doc in call["documents"])
        self.assertTrue(first_parts)
        self.assertFalse(set(first_parts.values()) & set(second_parts.values()))
        self.assertEqual(first_slots & second_slots, {self.head_path},
                         "slots of a plan that did not land are not used again until the head frees them")

    def test_a_refusal_for_too_many_documents_splits_the_plan_and_keeps_the_limit(self):
        small = self.store.surface("small", call_documents=2)
        result = syncsave.plan(self.home, now=at(2))
        self.assertGreater(len(result["step"]["documents"]), 2)
        confirmed = self.drive(result, surface=small)
        self.assertEqual(confirmed["action"], syncsave.CONFIRMED)
        self.assertEqual(syncstate.read_link(self.home)["call_limit"]["documents"], 2)
        refused = [entry for entry in self.store.calls(kind="write") if entry["outcome"] == "refused"]
        self.assertEqual(len(refused), 1)
        self.assertEqual(self.read_record(), carried(self.home))
        self.note(when=at(30))
        later = syncsave.plan(self.home, now=at(31))
        self.assertTrue(all(len(call["documents"]) <= 2 for call in self.plan_json()["calls"]))
        self.assertEqual(self.drive(later, surface=small)["action"], syncsave.CONFIRMED)
        self.assertEqual(len([entry for entry in self.store.calls(kind="write") if entry["outcome"] == "refused"]), 1)
        self.assertEqual(self.read_record(), carried(self.home))

    def test_a_refusal_for_size_learns_a_byte_limit(self):
        for number in range(3):
            self.write("projects/rocket/part-%d.bin" % number, os.urandom(150000))
        small = self.store.surface("small", call_bytes=600000)
        confirmed = self.drive(syncsave.plan(self.home, now=at(2)), surface=small)
        self.assertEqual(confirmed["action"], syncsave.CONFIRMED)
        limit = syncstate.read_link(self.home)["call_limit"]
        self.assertLess(limit["bytes"], C.CALL_BUDGET_BYTES)
        for entry in self.store.calls(kind="write", outcome="done"):
            size = sum(len(json.dumps(self.store.document(path)["data"], separators=(",", ":")))
                       for path in entry["paths"])
            self.assertLessEqual(size, 600000)
        self.assertEqual(self.read_record(), carried(self.home))

    def test_a_single_document_too_large_for_this_surface_cannot_be_saved(self):
        self.write("projects/rocket/part.bin", os.urandom(200000))
        tiny = self.store.surface("tiny", call_bytes=100000)
        answer = self.drive(syncsave.plan(self.home, now=at(2)), surface=tiny)
        self.assertEqual(answer["action"], syncsave.CANNOT)
        self.assertEqual(answer["kind"], syncsave.CANNOT_TOO_LARGE)
        self.assertFalse(answer["sitting_file"])
        self.assertIn("Etta folder on this computer", answer["say"])
        self.assertIsNone(self.store.document(self.head_path))

    def test_a_full_store_or_no_access_cannot_be_saved(self):
        self.save()
        for injected, kind in (("quota", syncsave.CANNOT_STORE_FULL), ("no_access", syncsave.CANNOT_NO_ACCESS)):
            self.note(text=injected, when=at(30))
            result = syncsave.plan(self.home, now=at(31))
            self.surface.refuse(injected)
            answer = self.drive(result)
            self.assertEqual((answer["action"], answer["kind"]), (syncsave.CANNOT, kind))
            self.assertEqual(syncstate.plan_outcome(self.home), syncstate.OUTCOME_REFUSED)
            self.assertEqual(answer["say"], syncsave.say_cannot(kind, chat=False))
        self.assertEqual(self.store.document(self.head_path)["version"], 1)
        self.save(now=at(40))

    def sync_files(self):
        return sorted(os.path.join(folder, name) for folder, _dirs, names
                      in os.walk(os.path.join(self.home, ".etta-sync")) for name in names)

    def test_a_head_too_long_for_one_document_is_refused_with_nothing_written(self):
        """After some fifteen years of weeks even the packed list of parts is too long. No test met the
        refusal, so the limit could be moved past what the store takes and every test still passed."""
        self.save()
        self.note(when=at(30))
        stored, files = self.store.usage(), self.sync_files()
        over = "x" * (C.SLICE_MAX_BYTES + 1)
        with mock.patch.object(syncpack, "stored_head_text", return_value=over):
            result = syncsave.plan(self.home, now=at(31))
        self.assertEqual((result["action"], result["kind"], result["step"]),
                         (syncsave.CANNOT, syncsave.CANNOT_HEAD_TOO_LARGE, None))
        self.assertEqual(result["error"]["code"], "E_SYNC_TOO_LARGE")
        self.assertIn("too large to save from here", result["say"])
        self.assertEqual(self.store.usage(), stored)
        self.assertEqual(self.sync_files(), files, "no call was prepared")
        limits = syncpack._save_limits(C.CALL_BUDGET_DOCUMENTS, C.CALL_BUDGET_BYTES, False, "")
        self.assertIsNone(syncpack._check_head_fits(over[1:], limits), "exactly full still fits")
        self.assertLess(C.SLICE_MAX_BYTES, C.STORE_DOCUMENT_MAX_BYTES)

    def test_in_a_chat_a_save_that_cannot_be_made_offers_the_sitting_file(self):
        sandbox = os.path.join(self.tmp, "sandbox")
        os.makedirs(syncstate.records_root(sandbox))
        copy = syncstate.working_copy(sandbox, self.rec)
        shutil.copytree(self.home, copy)
        self.link(copy, "phone chat")
        self.surface.refuse("quota")
        answer = self.drive(syncsave.plan(copy, now=at(2)), home=copy)
        self.assertEqual((answer["action"], answer["kind"]), (syncsave.CANNOT, syncsave.CANNOT_STORE_FULL))
        self.assertTrue(answer["sitting_file"])
        self.assertIn("download this file now", answer["say"])

    def test_an_unknown_refusal_reads_the_head_and_plans_afresh_once(self):
        self.save()
        first_save_reads = len(self.store.calls(tool="db_get"))     # a first save is confirmed by reading the head
        self.note(when=at(30))
        self.surface.refuse("unknown", times=2)
        answer = self.drive(syncsave.plan(self.home, now=at(31)))
        self.assertEqual((answer["action"], answer["kind"]), (syncsave.CANNOT, syncsave.CANNOT_REFUSED))
        self.assertIn("internal_error", answer["reason"])
        reads = [entry for entry in self.store.calls(tool="db_get")]
        self.assertEqual(len(reads) - first_save_reads, 2, "the head was read after each refusal")
        self.assertEqual(self.store.document(self.head_path)["version"], 1)
        # A later save (the next recorded change, or the next sitting) tries again from nothing.
        self.note(text="later", when=at(50))
        self.save(now=at(51))
        self.assertEqual(self.read_record(), carried(self.home))

    def test_a_refused_reused_slot_with_an_unchanged_head_replans_with_new_slots(self):
        self.save()
        for number in range(3):
            self.note(text="note %d" % number, when=at(30 + number))
            self.save(now=at(31 + number))
        self.note(text="the fourth", when=at(40))
        result = syncsave.plan(self.home, now=at(41))
        reused = [item for item in result["step"]["documents"]
                  if item["path"] != self.head_path and item["expect_version"] != syncsteps.NEW]
        self.assertTrue(reused)
        # The free slot's recorded version is wrong: someone wrote it behind the head's back.
        victim = reused[0]["path"]
        self.store.put_document(victim, self.store.document(victim)["data"])
        head_before = self.store_head()
        refused_at = len(self.store.calls(kind="write"))
        confirmed = self.drive(result)
        self.assertEqual(confirmed["action"], syncsave.CONFIRMED)
        writes = self.store.calls(kind="write")[refused_at:]
        self.assertEqual([entry["outcome"] for entry in writes], ["refused", "done"])
        self.assertEqual(head_before[1] + 1, self.store_head()[1])
        last = [path for path in writes[-1]["paths"] if path != self.head_path]
        self.assertTrue(all(path not in [item["path"] for item in reused] for path in last))
        head, _ = self.store_head()
        slots = [item["path"].rsplit("/", 1)[1] for item in reused]
        self.assertFalse([item for item in head["free"] if item[0] in slots],
                         "the failed plan's reused slots were dropped from free")
        self.assertFalse([slot for slot in slots if slot in syncpack.named_slots(head)])
        self.assertEqual(self.read_record(), carried(self.home))

    def test_a_second_refused_slot_on_an_unchanged_head_stops_the_save(self):
        self.save()
        self.note(when=at(30))
        result = syncsave.plan(self.home, now=at(31))
        decide = syncsave.refused(self.home, "version_mismatch: etta/x/p/s1 is at version 2, not 1")
        head, version = self.read_head(decide["step"])
        again = syncsave.settle(self.home, head, version, now=at(32))
        self.assertEqual(again["action"], syncsave.WRITE)
        self.assertTrue(all(item["expect_version"] == syncsteps.NEW for item in again["step"]["documents"]
                            if item["path"] != self.head_path), "new slots only")
        self.assertNotEqual(again["step"]["retry_key"], result["step"]["retry_key"])
        decide = syncsave.refused(self.home, "version_mismatch: again")
        head, version = self.read_head(decide["step"])
        stop = syncsave.settle(self.home, head, version, now=at(33))
        self.assertEqual((stop["action"], stop["kind"]), (syncsave.CANNOT, syncsave.CANNOT_REFUSED))
        self.save(now=at(34))

    def test_a_first_save_refused_while_the_record_has_no_head_is_planned_without_the_entry(self):
        # Another device's first save, one document a call, stopped after its directory entry.
        entry = syncids.entry_path(self.rec)
        self.store.put_document(entry, syncpack.entry_document(self.rec, {"created_at": store.load(
            self.home)["created_at"], "name": "Sam"}))
        result = syncsave.plan(self.home, now=at(2))
        confirmed = self.drive(result)
        self.assertEqual(confirmed["action"], syncsave.CONFIRMED)
        self.assertEqual(self.store.document(entry)["version"], 1, "the entry is not written twice")
        self.assertEqual(self.read_record(), carried(self.home))

    def test_keys_not_held_are_left_untouched(self):
        self.write("charts/growth.svg", "<svg>growth</svg>")
        self.write("lessons/algebra/notes.md", "# notes")
        self.save()
        before, _ = self.store_head()
        syncstate.set_not_held(self.home, ["charts", "lessons-algebra"])
        os.remove(os.path.join(self.home, "charts", "growth.svg"))
        self.write("lessons/algebra/notes.md", "# notes, changed here")
        self.note(when=at(30))
        result = syncsave.plan(self.home, now=at(31))
        self.assertEqual(self.plan_json()["keys"], ["core", "log-2026-12-3"])
        self.assertEqual(self.plan_json()["gone"], [])
        self.drive(result)
        after, _ = self.store_head()
        self.assertEqual(after["parts"]["charts"], before["parts"]["charts"])
        self.assertEqual(after["parts"]["lessons-algebra"], before["parts"]["lessons-algebra"])
        self.assertEqual(syncstate.read_base(self.home)["not_held"], ["charts", "lessons-algebra"])


# --- saves of several calls, stopped and resumed -------------------------------------------------------

class StoppedSaves(SaveTest):

    def several_calls(self):
        """A save after changes to several keys, on a surface whose calls take two documents."""
        self.save()
        syncstate.set_call_limit(self.home, {"documents": 2})
        self.note(when=at(30))
        self.write("charts/growth.svg", "<svg>growth</svg>")
        self.write("lessons/algebra/notes.md", "# notes")
        self.write("projects/rocket/brief.md", "# a rocket")
        return syncsave.plan(self.home, now=at(31))

    def test_a_save_stopped_after_each_possible_call_leaves_the_old_head_readable_and_a_new_plan_lands(self):
        self.several_calls()
        calls = len(self.plan_json()["calls"])
        self.assertGreaterEqual(calls, 3)
        for stop in range(calls):
            with self.subTest(stopped_after=stop):
                self.setUp()
                result = self.several_calls()
                first_plan = result["plan"]
                old_head, old_version = self.store_head()
                expected_old = self.read_record()
                self.surface.stop_after(stop)
                self.assertEqual(self.drive(result)["action"], "stopped")
                self.assertEqual(len(self.store.calls(kind="write", outcome="done")), 1 + stop)
                head, version = self.store_head()
                self.assertEqual((head["plan"], version), (old_head["plan"], old_version), "nothing committed")
                self.assertEqual(self.read_record(), expected_old, "readers still follow the old head")
                listed = dict((slot, found[0]) for slot, found in self.listed().items())
                self.assertEqual(syncpack.slot_problems(head, listed), {"missing": [], "different": []})
                # The next sitting: a change made meanwhile cannot be planned until the head is read.
                self.surface.resume()
                self.note(text="made after the stop", when=at(40))
                waiting = syncsave.plan(self.home, now=at(41))
                self.assertEqual((waiting["action"], waiting["then"]), (syncsave.THEN, "sync next --check"))
                settled = self.drive(syncsave.check(self.home), now=at(42))
                self.assertEqual(settled["action"], syncsave.CONFIRMED)
                if stop == 0:
                    # No call had landed: the save was planned afresh, and took the new change too.
                    self.assertFalse(syncstate.scan(self.home)["unsaved"])
                else:
                    # Some calls had landed: the save was resumed as planned; the new change is next.
                    self.assertEqual(settled["plan"], first_plan)
                    self.assertTrue(syncstate.scan(self.home)["unsaved"])
                    self.save(now=at(43))
                self.assertEqual(self.read_record(), carried(self.home))

    def test_a_resumed_save_with_an_unmoved_head_commits(self):
        result = self.several_calls()
        self.surface.stop_after(1)
        self.assertEqual(self.drive(result)["action"], "stopped")
        self.surface.resume()
        resumed = syncsave.resume(self.home)
        self.assertEqual(resumed["action"], syncsave.WRITE)
        self.assertEqual(resumed["call"], 2)
        self.assertEqual(self.drive(resumed)["action"], syncsave.CONFIRMED)
        self.assertEqual(self.read_record(), carried(self.home))

    def test_a_check_after_a_stop_resumes_a_save_whose_first_calls_landed(self):
        result = self.several_calls()
        first = self.plan_json()
        self.surface.stop_after(1)
        self.drive(result)
        self.surface.resume()
        decide = syncsave.check(self.home)
        head, version = self.read_head(decide["step"])
        resumed = syncsave.settle(self.home, head, version, now=at(40))
        self.assertEqual(resumed["action"], syncsave.WRITE)
        self.assertEqual(resumed["step"]["retry_key"], first["calls"][1]["retry_key"],
                         "the call never made is sent with its own content and key")
        self.assertEqual(self.drive(resumed)["action"], syncsave.CONFIRMED)
        head, _ = self.store_head()
        self.assertEqual(head["plan"], first["plan"])

    def test_a_resumed_save_after_its_strays_were_adopted_is_refused(self):
        result = self.several_calls()
        stopped_plan = self.plan_json()
        self.surface.stop_after(1)
        self.assertEqual(self.drive(result)["action"], "stopped")
        written = [doc["path"].rsplit("/", 1)[1] for doc in stopped_plan["calls"][0]["documents"]]
        # A phone loads the whole record (a full listing finds the strays) and saves twice.
        phone = self.store.surface("phone")
        phone_home = os.path.join(self.tmp, "Phone")
        shutil.copytree(self.home, phone_home)
        syncstate.clear_out(phone_home)
        self.link(phone_home, "phone chat")
        syncstate.set_call_limit(phone_home, None)
        head, version = self.store_head()
        strays = syncpack.find_strays(head, self.listed())
        self.assertEqual(sorted(item["slot"] for item in strays), sorted(written))
        self.assertTrue(all(item["base"] == version for item in strays))
        self.note(phone_home, text="phone one", when=at(50))
        self.save(home=phone_home, now=at(51), strays=strays, surface=phone)
        head, version = self.store_head()
        self.assertFalse([item for item in head["free"] if item[0] in written],
                         "not adopted while the head's version has not passed their base")
        self.note(phone_home, text="phone two", when=at(52))
        self.save(home=phone_home, now=at(53), strays=strays, surface=phone)
        head, version = self.store_head()
        adopted = [item for item in head["free"] if item[0] in written]
        self.assertEqual(sorted(item[0] for item in adopted), sorted(written))
        self.assertTrue(all(item[2] == head["gen"] for item in adopted))
        # The laptop comes back and goes on with its save.
        before = self.store.documents(self.head_path)
        self.surface.resume()
        resumed = syncsave.resume(self.home)
        moved = self.drive(resumed)
        self.assertEqual(moved["action"], syncsave.MOVED)
        self.assertEqual(self.store.documents(self.head_path), before)
        self.assertEqual(self.read_record(), carried(phone_home))

    def test_strays_are_adopted_only_when_the_head_has_passed_their_base(self):
        self.save()
        head, version = self.store_head()
        strays = [{"slot": "sstray0001", "version": 1, "base": version},
                  {"slot": "sstray0002", "version": 1, "base": version - 1},
                  {"slot": "sstray0003", "version": 2, "base": 0},
                  {"slot": "sstray0004", "version": 1, "base": None},
                  {"slot": "sstray0002", "version": 1, "base": 0},
                  {"slot": "not a slot", "version": 1, "base": 0}, "junk"]
        named = list(syncpack.named_slots(head))[0]
        strays.append({"slot": named, "version": 1, "base": 0})
        self.assertEqual(syncsave.adoptable(strays, head, version), [["sstray0002", 1], ["sstray0003", 2]])
        self.assertEqual(syncsave.adoptable(strays, head, version, drop_free=["sstray0003"]), [["sstray0002", 1]])
        self.assertEqual(syncsave.adoptable(strays, None, 0), [])
        self.note(when=at(30))
        # C365: the strays were put into step.json's data here, a place nothing but this test
        # ever filled; they are given to the save as the state machine gives them.
        self.save(now=at(31), strays=strays)
        head, _ = self.store_head()
        self.assertEqual(sorted(item[0] for item in head["free"] if item[0].startswith("sstray")),
                         ["sstray0002", "sstray0003"])


# --- the number of documents stays bounded ---------------------------------------------------------------

class BoundedDocuments(SaveTest):

    def test_three_hundred_saves_keep_the_documents_within_the_live_slices_plus_forty(self):
        """Saves of one and of several calls (a learned limit of three documents a call), with
        sittings that stop, replies lost, rate refusals, and refusals of a last call that leave
        the earlier calls' slots behind as strays, which a full listing every 25 saves finds
        (a chat loads a fresh working copy, with a full listing, at each sitting)."""
        rng = random.Random(20261221)
        self.save()
        syncstate.set_call_limit(self.home, {"documents": 3})
        strays, previous, adopted, stray_count = [], None, set(), 0
        for number in range(300):
            day, minute = divmod(number, 5)
            when = at(60 + minute * 10, days=day)
            self.note(text="note %d" % number, when=when)
            if rng.random() < 0.4:
                self.write("charts/chart-%d.svg" % rng.randrange(4), "<svg>%d</svg>" % number)
            if rng.random() < 0.05 and os.path.isdir(os.path.join(self.home, "charts")):
                for name in os.listdir(os.path.join(self.home, "charts")):
                    os.remove(os.path.join(self.home, "charts", name))
            result = syncsave.plan(self.home, now=when + datetime.timedelta(minutes=1), strays=strays)
            calls = len(self.plan_json()["calls"])
            if number % 25 == 7:
                self.surface.stop_after(rng.randrange(calls))
                self.assertEqual(self.drive(result)["action"], "stopped")
                self.surface.resume()
                result = syncsave.check(self.home)
            elif number % 30 == 11:
                self.surface.lose_reply(after=rng.randrange(calls), applied=True)
            elif number % 40 == 19:
                self.surface.refuse("rate")
                waited = self.drive(result)
                self.assertEqual(waited["action"], syncsave.WAIT)
                self.store.advance(C.RATE_WAIT_SECONDS)
                result = syncsave.plan(self.home, now=when + datetime.timedelta(minutes=2), strays=strays)
            elif number % 10 == 4 and calls > 1:
                self.surface.refuse("unknown", after=calls - 1)
                stray_count += calls - 1
            outcome = self.drive(result, now=when + datetime.timedelta(minutes=3))
            self.assertEqual(outcome["action"], syncsave.CONFIRMED, number)
            head, version = self.store_head()
            adopted.update(item[0] for item in head["free"] if item[0] in set(stray["slot"] for stray in strays))
            documents = self.store.usage()["documents"]
            live = len(syncpack.named_slots(head))
            self.assertLessEqual(documents, live + 40, "save %d" % number)
            listed = dict((slot, found[0]) for slot, found in self.listed().items())
            if previous is not None:
                self.assertEqual(syncpack.slot_problems(previous, listed), {"missing": [], "different": []},
                                 "a reader one head behind still finds every slot it names")
            previous = head
            if number % 25 == 24:
                # A whole load somewhere (a fresh working copy, or `sync verify`): a full listing.
                strays = syncpack.find_strays(head, self.listed())
        self.assertGreater(stray_count, 0)
        self.assertTrue(adopted, "strays found by a listing were adopted into free")
        self.assertEqual(self.read_record(), carried(self.home))


# --- what the engine says -----------------------------------------------------------------------------------

class Words(SaveTest):

    SHORTHAND = re.compile(r"\b(?:e\.g|i\.e|etc|approx|w/|x\d|\d+x|/wk|/day|tbd|n/a|ok)\b|[<>]{2}|\bopt(?:ion)? [A-Z]\b",
                           re.IGNORECASE)

    def assert_plain(self, text):
        self.assertIsInstance(text, str)
        self.assertTrue(text[:1].isupper(), text)
        self.assertTrue(text.rstrip().endswith((".", "?")), text)
        self.assertIsNone(self.SHORTHAND.search(text), text)

    def test_every_thing_said_to_the_learner_is_plain_english(self):
        for kind in syncsave.CANNOT_KINDS:
            for chat in (True, False):
                self.assert_plain(syncsave.say_cannot(kind, chat))
                # A record that is full takes the file no more next time than today.
                self.assertNotIn("I can add it back", syncsave.say_cannot(kind, chat))
        with self.assertRaises(ValueError):
            syncsave.say_cannot("full", True)

    def test_while_an_outcome_is_unknown_or_a_load_is_half_applied_the_reply_says_what_to_run(self):
        self.save()
        self.note(when=at(30))
        syncsave.plan(self.home, now=at(31))
        waiting = syncsave.plan(self.home, now=at(32))
        self.assertEqual((waiting["action"], waiting["then"]), (syncsave.THEN, "sync next --check"))
        self.assert_plain(waiting["reason"])
        syncstate.mark_plan_refused(self.home, "rate_limited: wait")
        syncstate.begin_apply(self.home, {"files": []})
        unfinished = syncsave.plan(self.home, now=at(33))
        self.assertEqual((unfinished["action"], unfinished["then"]), (syncsave.THEN, "sync next"))
        self.assert_plain(unfinished["reason"])

    def test_a_plan_that_cannot_be_read_is_dropped_once_the_head_has_been_read(self):
        self.save()
        self.note(when=at(30))
        syncsave.plan(self.home, now=at(31))
        with open(syncstate.plan_file(self.home), "w") as handle:
            handle.write("{not json")
        self.assertEqual(syncsave.plan(self.home, now=at(32))["then"], "sync next --check")
        decide = syncsave.check(self.home)
        self.assertEqual(decide["action"], syncsave.READ_HEAD)
        head, version = self.read_head(decide["step"])
        answer = syncsave.settle(self.home, head, version)
        self.assertEqual(answer["action"], syncsave.NOTHING)
        self.assert_plain(answer["reason"])
        self.save(now=at(33))

    def test_a_head_of_another_learner_is_refused_before_anything_is_decided(self):
        self.save()
        self.note(when=at(30))
        result = syncsave.plan(self.home, now=at(31))
        other = self.new_home("Other", "Ada", at(100))
        other_state = store.load(other)
        other_rec = syncids.record_id(other_state["created_at"])
        made = syncpack.plan_save(None, 0, {}, other_rec, {"created_at": other_state["created_at"], "name": "Ada"},
                                  "pother0000", "dother0000", "2026-12-21T12:00:00Z", 1, "c" * 64)
        before = self.plan_json()
        with self.assertRaises(EttaError) as caught:
            syncsave.settle(self.home, made["head"], 1)
        self.assertEqual(caught.exception.code, syncpack.WRONG_RECORD)
        self.assertEqual(self.plan_json(), before, "nothing was written")
        self.assertEqual(result["action"], syncsave.WRITE)

    def test_pending_describes_the_save_in_out(self):
        self.save()
        self.assertIsNone(syncsave.pending(self.home))
        self.note(when=at(30))
        result = syncsave.plan(self.home, now=at(31))
        found = syncsave.pending(self.home)
        self.assertEqual(found, {"plan": result["plan"], "outcome": syncstate.OUTCOME_UNKNOWN, "calls": 1,
                                 "calls_done": 0, "call_in_flight": 1, "awaiting": None,
                                 "keys": ["core", "log-2026-12-3"]})
        self.assertEqual(syncsave.head_step(self.home)["path"], self.head_path)


# --- every state by every reply (C360) ----------------------------------------------------------------------

# The three tables below stand, word for word, in the description at the top of syncsave.py
# (test_the_module_shows_the_same_tables), which also says what each word means. A table is
# read from the top: the first row whose cells all fit decides. "any" fits everything, and the
# name of a group (REPLY_GROUPS, HEAD_GROUPS) fits each of its members. The tests below go
# through every combination of the values of each column: one that no row fits fails, and so
# does one for which syncsave does something other than its row says.

REPLY_TABLE = """
  the save in out/            first save  the reply                      what follows
  no save                     any         any                            nothing
  a plan that cannot be read  any         wrote, any                     nothing
  a plan that cannot be read  any         refused, any                   nothing
  a plan that cannot be read  any         lost, any                      nothing
  a plan that cannot be read  any         check                          read_head, no plan
  the only call               yes         wrote, the version expected    read_head, check
  the only call               no          wrote, the version expected    confirmed
  an earlier call             any         wrote, the version expected    write, the next call
  the commit call             yes         wrote, the version expected    read_head, check
  the commit call             no          wrote, the version expected    confirmed
  a call in flight            any         wrote, another version         read_head, mismatch
  a call in flight            any         wrote, another call named      read_head, mismatch
  the only call               any         wrote, no call named           never
  the only call               any         wrote, a confirmed call named  never
  a call of several           any         wrote, no call named           usage error
  a call of several           any         wrote, a confirmed call named  write, the same call
  a call marked sent          any         refused, version_conflict      read_head, conflict
  a call marked sent          any         refused, too_large             smaller
  a call marked sent          any         refused, too_many_documents    smaller
  a call marked sent          any         refused, rate                  wait
  a call marked sent          any         refused, store_full            cannot, store_full
  a call marked sent          any         refused, no_access             cannot, no_access
  a call marked sent          any         refused, unknown               read_head, unknown
  a call in flight            any         lost                           write, the same call
  a call in flight            any         lost again                     read_head, lost
  a call in flight            any         lost, no retry keys            read_head, lost
  no call in flight           any         wrote, any                     read_head, mismatch
  no call in flight           any         lost, any                      read_head, lost
  a refused call              any         refused, any                   read_head, check
  a save                      any         check                          read_head, as before
"""

HEAD_TABLE = """
  the save in out/            why the head is read  first save  the head               tries    what follows
  any                         any                   yes         gone                   any      never
  a call marked sent          a refusal             any         any                    any      never
  no save                     any                   any         any                    any      nothing
  a plan that cannot be read  any                   any         unmoved                any      nothing
  a plan that cannot be read  any                   any         any                    any      moved
  any                         any                   any         names this plan        any      confirmed
  any                         any                   any         names it in its chain  any      confirmed, behind
  any                         any                   any         gone                   any      cannot, record_missing
  any                         any                   any         another save           any      moved
  any                         any                   any         unmoved                used up  cannot, refused
  a refused call              conflict              any         unmoved                left     write, new slots
  a later call                any                   any         unmoved                left     write, the same call
  any                         any                   any         unmoved                left     write, a new plan
"""

AFTER_TABLE = """
  the save recorded took  first save  what `sync next` prints      what `sync verify` then reads
  one call                any         ready                        nothing: it is not asked for
  several calls           any         ready, naming `sync verify`  the record's listing and the directory entry
"""

ANY = "any"
YES, NO = "yes", "no"
FIRST_SAVE = (YES, NO)

# The save in out/: the first column of the first two tables.
NO_SAVE, UNREADABLE = "no save", "a plan that cannot be read"
ONLY_CALL, EARLIER_CALL, COMMIT_CALL = "the only call", "an earlier call", "the commit call"
FIRST_CALL, LATER_CALL = "the first call", "a later call"
REFUSED_CALL, ENDED = "a refused call", "a save that ended"
REPLY_STATES = (NO_SAVE, UNREADABLE, ONLY_CALL, EARLIER_CALL, COMMIT_CALL, REFUSED_CALL, ENDED)
HEAD_STATES = (NO_SAVE, UNREADABLE, FIRST_CALL, LATER_CALL, REFUSED_CALL, ENDED)

# The reply: `--wrote` in each form it can be given, `--refused` for each kind of refusal
# syncsteps knows, `--lost`, and no reply at all.
WROTE_EXPECTED, WROTE_OTHER = "wrote, the version expected", "wrote, another version"
WROTE_NO_CALL = "wrote, no call named"
WROTE_CONFIRMED_CALL, WROTE_OTHER_CALL = "wrote, a confirmed call named", "wrote, another call named"
WROTES = (WROTE_EXPECTED, WROTE_OTHER, WROTE_NO_CALL, WROTE_CONFIRMED_CALL, WROTE_OTHER_CALL)
REFUSALS = tuple("refused, " + kind for kind in syncsteps.REFUSAL_KINDS)
LOST, LOST_AGAIN, LOST_NO_KEYS = "lost", "lost again", "lost, no retry keys"
LOSTS = (LOST, LOST_AGAIN, LOST_NO_KEYS)
CHECK = "check"
REPLIES = WROTES + REFUSALS + LOSTS + (CHECK,)

# The first line of a store's error, for each kind of refusal.
REFUSAL_LINES = {
    syncsteps.VERSION_CONFLICT: "version_mismatch: expected 3",
    syncsteps.TOO_LARGE: "payload too large (413)",
    syncsteps.TOO_MANY_DOCUMENTS: "too many files in one call",
    syncsteps.RATE: "rate_limited: slow down",
    syncsteps.STORE_FULL: "quota_exceeded: storage full",
    syncsteps.NO_ACCESS: "403 forbidden",
    syncsteps.UNKNOWN: "the gremlins said no",
}

# What the head read shows, and whether a try is left on it.
THIS_PLAN, IN_CHAIN, ANOTHER_SAVE = "names this plan", "names it in its chain", "another save"
UNMOVED, GONE = "unmoved", "gone"
HEADS = (THIS_PLAN, IN_CHAIN, ANOTHER_SAVE, UNMOVED, GONE)
TRIES_LEFT, TRIES_USED_UP = "left", "used up"
TRIES = (TRIES_LEFT, TRIES_USED_UP)
REFUSAL_WHYS = (syncsave.WHY_CONFLICT, syncsave.WHY_UNKNOWN)

REPLY_GROUPS = {
    "a call in flight": (ONLY_CALL, EARLIER_CALL, COMMIT_CALL),
    "a call of several": (EARLIER_CALL, COMMIT_CALL),
    "a call marked sent": (ONLY_CALL, EARLIER_CALL, COMMIT_CALL, ENDED),
    "no call in flight": (REFUSED_CALL, ENDED),
    "a save": (ONLY_CALL, EARLIER_CALL, COMMIT_CALL, REFUSED_CALL, ENDED),
    "wrote, any": WROTES, "refused, any": REFUSALS, "lost, any": LOSTS,
}
HEAD_GROUPS = {
    "a call marked sent": (FIRST_CALL, LATER_CALL, ENDED),
    "a refusal": REFUSAL_WHYS,
}

# What follows, where the words of a row stand for more than one answer.
SMALLER, AS_BEFORE, NEVER, USAGE_ERROR = "smaller", "read_head, as before", "never", "usage error"
NEW_PLAN, NEW_SLOTS = "write, a new plan", "write, new slots"
SAME_CALL, NEXT_CALL = "write, the same call", "write, the next call"
CANNOT_TOO_LARGE = "cannot, " + syncsave.CANNOT_TOO_LARGE

# The ways a plan.json is one that cannot be read: the file damaged, and each way a JSON
# object is not a plan as syncsave writes one (syncsave.plan_problem).
NOT_JSON, FIELD_MISSING, FIELD_UNNAMED, WRONG_KIND = "not JSON", "a field missing", "a field no line names", \
    "a wrong kind of value"
UNREADABLE_WAYS = (NOT_JSON, FIELD_MISSING, FIELD_UNNAMED, WRONG_KIND)

ONE_CALL, SEVERAL_CALLS = "one call", "several calls"


def rows_of(table):
    """The rows of a table as tuples of cells, its heading left out; cells stand two or more spaces apart."""
    return [tuple(re.split(r"\s{2,}", line.strip())) for line in table.strip().splitlines()[1:]]


def row_for(rows, key, groups):
    """The first row of `rows` whose cells fit the values of `key`, or None when no row does."""
    for row in rows:
        if all(cell in (ANY, value) or value in groups.get(cell, ()) for cell, value in zip(row, key)):
            return row
    return None


class EveryStateByEveryReply(SaveTest):
    """C360: every state a save can be in, by every reply that can reach it, with what must
    follow; the same for every head a read can show. The states were described one function
    at a time, and a combination nobody had written down (a version reported for an earlier
    call of a first save) was a fault. Here a combination with no row fails."""

    def setUp(self):
        SaveTest.setUp(self)
        # Files of three more parts, so that a save split two documents a call still takes
        # several calls.
        self.more = ("charts/orbit.svg", "projects/alg_proj_01/notes.txt", "reading-list.txt")
        for rel in self.more:
            self.write(rel, "as first written")
        self.kept = {YES: self.keep("never saved")}
        phone = self.copy_device("phone")       # the head another device's first save would write
        self.assertEqual(syncsave.plan(phone, now=at(3))["action"], syncsave.WRITE)
        with open(syncstate.out_file(phone, syncsave.HEAD_FILE), "rb") as handle:
            self.another_first_head = json.loads(handle.read().decode("utf-8"))
        self.save()
        self.saved_once = dict((path, found["data"]) for path, found in self.store.documents().items())
        self.note(when=at(30))
        for rel in self.more:
            self.write(rel, "and written again, longer")
        self.kept[NO] = self.keep("saved once")
        self.states = {}
        self.used = set()

    # --- the folder, brought to a state ---------------------------------------------------------

    def keep(self, name):
        """A copy of the folder as it stands, to put back later (put_back)."""
        copy = os.path.join(self.tmp, name)
        shutil.copytree(self.home, copy)
        return copy

    def put_back(self, copy):
        shutil.rmtree(self.home)
        shutil.copytree(copy, self.home)

    def brought_to(self, key, bring):
        """The folder in the state `bring` leaves it in: made once for `key` and kept, then put
        back from that copy, so that every reply meets the state untouched. Returns what
        `bring` returned."""
        if key not in self.states:
            self.states[key] = (bring(), self.keep("state %d" % len(self.states)))
        else:
            self.put_back(self.states[key][1])
        return self.states[key][0]

    def planned(self, first, documents=None):
        """The folder with the save of this sitting just planned: a record's first save or a
        later one, split `documents` a call when given. Returns plan.json."""
        self.put_back(self.kept[first])
        if documents is not None:
            syncstate.set_call_limit(self.home, {"documents": documents})
        answer = syncsave.plan(self.home, now=at(31))
        self.assertEqual(answer["action"], syncsave.WRITE, answer)
        return self.plan_json()

    def flight(self):
        """(plan.json, the number of its call marked sent or None)."""
        record = self.plan_json()
        sent = [number for number, call in enumerate(record["calls"]) if call["status"] == syncsave.CALL_SENT]
        return record, (sent[0] if sent else None)

    @staticmethod
    def mark(record, number):
        """What the step of call `number` named after --call: nothing in a save of one call."""
        return syncsave.call_mark(record["calls"][number]) if len(record["calls"]) > 1 else None

    def confirm_up_to(self, target):
        """Report each call as written, the way its step asked, until call `target` is in flight."""
        record, number = self.flight()
        while number < target:
            answer = syncsave.confirm(self.home, record["calls"][number]["confirm_version"],
                                      call=self.mark(record, number))
            self.assertEqual(answer["action"], syncsave.WRITE, answer)
            record, number = self.flight()
        return record

    def spoil(self, how):
        """Make plan.json one that cannot be read, in one of UNREADABLE_WAYS."""
        record = self.plan_json()
        if how == FIELD_MISSING:
            del record["attempts"]
        elif how == FIELD_UNNAMED:
            record["note"] = "added by hand"
        elif how == WRONG_KIND:
            record["calls"][0]["lost"] = "once"
        with open(syncstate.plan_file(self.home), "w", encoding="utf-8") as handle:
            handle.write("{not json" if how == NOT_JSON else json.dumps(record))

    def state_now(self, states):
        """The state of the save in out/, in the words of the tables' first column (those of
        `states`, which name a call in flight by the table they belong to)."""
        if not os.path.lexists(syncstate.plan_file(self.home)):
            return NO_SAVE
        try:
            record, number = self.flight()
        except (ValueError, KeyError, TypeError):
            return UNREADABLE
        if syncsave.plan_problem(record) is not None:
            return UNREADABLE
        if number is None:
            self.assertIn(syncsave.CALL_REFUSED, [call["status"] for call in record["calls"]])
            return REFUSED_CALL
        if record["outcome"] == syncstate.OUTCOME_REFUSED:
            return ENDED
        if states is HEAD_STATES:
            return FIRST_CALL if number == 0 else LATER_CALL
        if len(record["calls"]) == 1:
            return ONLY_CALL
        return COMMIT_CALL if record["calls"][number]["commit"] else EARLIER_CALL

    def head(self, which, first):
        """(the head's data, its version) as a read of the store gives them, for one of HEADS;
        None when there can be no such head. Call it while plan.json can be read."""
        record = self.plan_json()
        with open(record["head_file"], "rb") as handle:
            own = json.loads(handle.read().decode("utf-8"))
        if which == THIS_PLAN:
            return own, record["head_version"]
        if which == IN_CHAIN:
            mine = syncpack.read_head(own)
            newer = syncpack.plan_save(mine, record["head_version"], {}, self.rec, mine["learner"], "pnewerplan0",
                                       "dphone0000", "2026-12-21T11:00:00Z", mine["seq"] + 1, "b" * 64)
            return newer["head"], record["head_version"] + 1
        base = syncstate.read_base(self.home)
        self.assertEqual(base is None, first == YES)
        if which == ANOTHER_SAVE:
            if base is None:
                return self.another_first_head, 1
            other = syncpack.plan_save(base["head"], base["version"], {}, self.rec, base["head"]["learner"],
                                       "potherplan0", "dphone0000", "2026-12-21T11:00:00Z", base["head"]["seq"] + 1,
                                       "b" * 64)
            return other["head"], base["version"] + 1
        if which == UNMOVED:
            return (None, None) if base is None else (base["head"], base["version"])
        # GONE: the head the folder is based on is no longer there. A first save is based on no
        # head, so for it a read that finds none is the unmoved head, and nothing can be gone.
        return None if base is None else (None, None)

    def what_follows(self, before, answer):
        """An answer of syncsave in the words of the tables' last column. `before` is plan.json
        as the reply found it (None when it could not be read)."""
        action = answer["action"]
        if action == syncsave.WRITE:
            after = self.plan_json()
            if before is None or after["plan"] != before["plan"]:
                with_new_slots = before is not None and after["fresh_slot_replans"] > before["fresh_slot_replans"]
                return NEW_SLOTS if with_new_slots else NEW_PLAN
            sent = [number for number, call in enumerate(before["calls"]) if call["status"] == syncsave.CALL_SENT]
            return NEXT_CALL if sent and answer["call"] - 1 > sent[0] else SAME_CALL
        if action == syncsave.READ_HEAD:
            if answer["plan"] is None:
                return "read_head, no plan"
            self.assertEqual(self.plan_json()["awaiting"], {"why": answer["why"]}, "plan.json keeps why")
            return "read_head, " + answer["why"]
        if action == syncsave.CANNOT:
            return "cannot, " + answer["kind"]
        if action == syncsave.CONFIRMED:
            self.assertEqual(answer["calls"], len(before["calls"]), "the answer says how many calls the save took")
            return "confirmed, behind" if answer["behind"] else "confirmed"
        return action

    def row(self, rows, key, groups):
        """What follows `key` by the table, which must have a row for it."""
        found = row_for(rows, key, groups)
        self.assertIsNotNone(found, "the table has no row for %s" % (key,))
        self.used.add(found)
        return found[-1]

    # --- a reply to a write step -----------------------------------------------------------------

    def bring_for_reply(self, state, first, documents, how):
        """Bring the folder to one of REPLY_STATES. `how` is the way a plan cannot be read
        (UNREADABLE_WAYS), or the kind of refusal that left a refused call."""
        if state == ONLY_CALL:
            self.planned(first)
            return
        record = self.planned(first, documents)
        self.assertGreater(len(record["calls"]), 2)
        if state == NO_SAVE:
            syncstate.clear_out(self.home)
        elif state == UNREADABLE:
            self.spoil(how)
        else:
            self.confirm_up_to(len(record["calls"]) - 1 if state == COMMIT_CALL else 1)
        if state == REFUSED_CALL:
            self.assertIn(syncsave.refused(self.home, REFUSAL_LINES[how])["action"],
                          (syncsave.WAIT, syncsave.READ_HEAD))
        elif state == ENDED:
            moved = syncsave.settle(self.home, *self.head(ANOTHER_SAVE, first))
            self.assertEqual(moved["action"], syncsave.MOVED)

    def give(self, reply, detail):
        """Give `reply` to the save in out/, as `sync next` passes it on. Returns (plan.json as
        the reply found it, or None; what followed), or None when the state has no such
        reply: a step that named no call, no confirmed call to name, no call not sent yet."""
        try:
            record, number = self.flight()
            if number is None:
                number = [call["status"] for call in record["calls"]].index(syncsave.CALL_REFUSED)
            version, mark = record["calls"][number]["confirm_version"], self.mark(record, number)
            marks = dict((status, [self.mark(record, index) for index, call in enumerate(record["calls"])
                                   if call["status"] == status and mark is not None])
                         for status in (syncsave.CALL_DONE, syncsave.CALL_WAITING))
        except (OSError, ValueError, KeyError, TypeError):
            # No plan that can be read: the tutor can still report anything at all.
            record, version, mark, marks = None, 1, "aaaaaaaa", {syncsave.CALL_DONE: ["bbbbbbbb"]}
        if self.state_now(REPLY_STATES) == UNREADABLE:
            record = None
        wrote = functools.partial(syncsave.confirm, self.home, now=at(32))
        if reply == WROTE_EXPECTED:
            give = functools.partial(wrote, version, call=mark)
        elif reply == WROTE_OTHER:
            give = functools.partial(wrote, {"one more": version + 1, "no number": "", "true": True}[detail], call=mark)
        elif reply == WROTE_NO_CALL:
            if mark is None:
                return None
            give = functools.partial(wrote, version)
        elif reply == WROTE_CONFIRMED_CALL:
            if not marks[syncsave.CALL_DONE]:
                return None
            give = functools.partial(wrote, version, call=marks[syncsave.CALL_DONE][0])
        elif reply == WROTE_OTHER_CALL:
            if detail == "a call not sent yet" and not marks.get(syncsave.CALL_WAITING):
                return None
            named = marks[syncsave.CALL_WAITING][-1] if detail == "a call not sent yet" else "zzzzzzzz"
            give = functools.partial(wrote, version, call=named)
        elif reply in REFUSALS:
            line = REFUSAL_LINES[reply[len("refused, "):]]
            self.assertEqual("refused, " + syncsteps.classify_refusal(line), reply)
            give = functools.partial(syncsave.refused, self.home, line, now=at(32))
        elif reply == LOST_NO_KEYS:
            give = functools.partial(syncsave.lost, self.home, retry_keys=False)
        elif reply in LOSTS:
            if reply == LOST_AGAIN:
                syncsave.lost(self.home)
            give = functools.partial(syncsave.lost, self.home)
        else:
            if detail == "after a wrong version" and record is not None:
                self.assertEqual(wrote("", call=mark)["action"], syncsave.READ_HEAD)
            give = functools.partial(syncsave.check, self.home)
        before = None if record is None else self.plan_json()
        try:
            return before, self.what_follows(before, give())
        except EttaError as error:
            self.assertEqual(error.code, "E_USAGE")
            self.assertEqual(self.plan_json(), before, "a wrong command line changes nothing")
            return before, USAGE_ERROR

    DETAILS = {WROTE_OTHER: ("one more", "no number", "true"),
               WROTE_OTHER_CALL: ("a call not sent yet", "no call of the plan"),
               CHECK: ("at once", "after a wrong version")}

    def test_every_reply_in_every_state_is_followed_as_the_table_says(self):
        rows, seen = rows_of(REPLY_TABLE), set()
        for state, first, reply in itertools.product(REPLY_STATES, FIRST_SAVE, REPLIES):
            follows = self.row(rows, (state, first, reply), REPLY_GROUPS)
            hows = (None,)
            if state == UNREADABLE:
                hows = UNREADABLE_WAYS
            elif state == REFUSED_CALL:
                # The kind of refusal that left the call refused matters only to what a later
                # check finds kept as the reason.
                hows = (syncsteps.RATE, syncsteps.VERSION_CONFLICT, syncsteps.UNKNOWN) if reply == CHECK \
                    else (syncsteps.RATE,)
            given = 0
            for documents, how, detail in itertools.product((1, 2) if follows == SMALLER else (1,), hows,
                                                            self.DETAILS.get(reply, (None,))):
                self.brought_to((state, first, documents, how),
                                lambda: self.bring_for_reply(state, first, documents, how))
                self.assertEqual(self.state_now(REPLY_STATES), state)
                got = self.give(reply, detail)
                if got is None:
                    continue
                given += 1
                before, followed = got
                expected = follows
                if follows == SMALLER:
                    # A call of several documents is planned again in smaller calls; one that
                    # already held a single document has nothing smaller to try.
                    sent = [call for call in before["calls"] if call["status"] == syncsave.CALL_SENT][0]
                    expected = NEW_PLAN if len(sent["documents"]) > 1 else CANNOT_TOO_LARGE
                    seen.add(expected)
                elif follows == AS_BEFORE:
                    expected = "read_head, " + ((before["awaiting"] or {}).get("why") or syncsave.WHY_CHECK)
                    seen.add(expected)
                self.assertEqual(followed, expected, (state, first, reply, documents, how, detail))
            self.assertEqual(given == 0, follows == NEVER, (state, first, reply))
        self.assertEqual(self.used, set(rows), "a row of the table is never reached")
        self.assertEqual(seen, set([NEW_PLAN, CANNOT_TOO_LARGE] + ["read_head, " + why for why in (
            syncsave.WHY_CHECK, syncsave.WHY_MISMATCH, syncsave.WHY_CONFLICT, syncsave.WHY_UNKNOWN)]))

    # --- the head decides ---------------------------------------------------------------------------

    def read_the_head_for(self, state, why, first):
        """From a save with a call in flight: bring it to one of HEAD_STATES, then give the
        reply after which the head is read for `why`. False when that state never has its
        head read for that reason."""
        record, number = self.flight()
        if state == LATER_CALL and number == 0:
            record, number = self.confirm_up_to(1), 1
        if state == ENDED:
            self.assertEqual(syncsave.check(self.home)["action"], syncsave.READ_HEAD)
            self.assertEqual(syncsave.settle(self.home, *self.head(ANOTHER_SAVE, first))["action"], syncsave.MOVED)
        elif state == REFUSED_CALL and why not in REFUSAL_WHYS:
            self.assertEqual(syncsave.refused(self.home, REFUSAL_LINES[syncsteps.RATE])["action"], syncsave.WAIT)
        if why == syncsave.WHY_CHECK:
            answer = syncsave.check(self.home)
        elif why == syncsave.WHY_LOST:
            answer = syncsave.lost(self.home, retry_keys=False)
        elif why == syncsave.WHY_MISMATCH:
            answer = syncsave.confirm(self.home, "", call=self.mark(record, number))
        else:
            kind = syncsteps.VERSION_CONFLICT if why == syncsave.WHY_CONFLICT else syncsteps.UNKNOWN
            answer = syncsave.refused(self.home, REFUSAL_LINES[kind])
        self.assertEqual((answer["action"], answer["why"]), (syncsave.READ_HEAD, why))
        return self.state_now(HEAD_STATES) == state

    def bring_for_head(self, state, why, first, tries):
        """Bring the folder to where a read of the head is awaited: the save in one of
        HEAD_STATES, the head read for `why`, and with TRIES_USED_UP the same read already
        answered by an unmoved head as often as leaves no try. Returns False when the state
        never has its head read for that reason."""
        self.planned(first, 1)
        if state in (NO_SAVE, UNREADABLE):
            return True
        rounds = 0
        if tries == TRIES_USED_UP:
            rounds = 1 if why in REFUSAL_WHYS else syncsave.SAVE_ATTEMPTS - 1
        for number in range(rounds):
            if not self.read_the_head_for(state, why, first):
                return False
            again = syncsave.settle(self.home, *self.head(UNMOVED, first), now=at(32 + number))
            self.assertEqual(again["action"], syncsave.WRITE, "a try was left")
        return self.read_the_head_for(state, why, first)

    def test_every_head_read_in_every_state_decides_as_the_table_says(self):
        rows, decided = rows_of(HEAD_TABLE), {}
        for state, why, first, head, tries in itertools.product(HEAD_STATES, syncsave.WHYS, FIRST_SAVE, HEADS, TRIES):
            key = (state, why, first, head, tries)
            follows = self.row(rows, key, HEAD_GROUPS)
            # Where there is no plan to read, there is no reason and no count of tries either:
            # one settling stands for every reason and both counts.
            once = (state, first, head) if state in (NO_SAVE, UNREADABLE) else key
            if once not in decided:
                decided[once] = self.decide(*key)
            self.assertEqual(decided[once], follows, key)
        self.assertEqual(self.used, set(rows), "a row of the table is never reached")

    def decide(self, state, why, first, head, tries):
        """What settle() does with `head` in this state, in the words of the table; NEVER when
        the state never has its head read for that reason, or there can be no such head."""
        if not self.brought_to((state, why, first, tries), lambda: self.bring_for_head(state, why, first, tries)):
            return NEVER
        found = self.head(head, first)
        if found is None:
            return NEVER
        before = self.plan_json()
        if state == NO_SAVE:
            syncstate.clear_out(self.home)
        elif state == UNREADABLE:
            self.spoil(NOT_JSON if first == YES else FIELD_UNNAMED)
        self.assertEqual(self.state_now(HEAD_STATES), state)
        answer = syncsave.settle(self.home, found[0], found[1], now=at(40))
        return self.what_follows(None if state in (NO_SAVE, UNREADABLE) else before, answer)

    # --- once the save is recorded ---------------------------------------------------------------------

    def verify(self, fake, now):
        """`sync verify` followed through its reads, as a tutor makes them: (the first step that
        is not a read, the paths of the documents it read one by one)."""
        step, gets = synccmds.verify(self.home, surface=syncsteps.SURFACE_CODE, now=now), []
        while step["step"] == syncsteps.STEP_READ:
            answer = fake.default.call(step["code_tool"], copy.deepcopy(step["code_args"]))
            saved, cursor = answer.get("file"), answer.get("nextCursor") or None
            if step["op"] == "get":
                gets.append(step["code_args"]["path"])
                saved, cursor = (saved if answer.get("exists") else None), None
            step = synccmds.verify(self.home, saved=saved or "none", cursor=cursor, surface=syncsteps.SURFACE_CODE,
                                   now=now)
        return step, gets

    def recorded(self, calls, first, tutor=sync_driver.Tutor):
        """The save of this sitting carried out through `sync next` by a tutor, in one call or
        in several, against a store of its own: a page that holds no record yet, or the record
        as the folder's one save left it. Returns (the store, the last step printed)."""
        fake = FakeStore()
        self.addCleanup(fake.close)
        if first == NO:
            fake.put_documents(self.saved_once)
        self.put_back(self.kept[first])
        if calls == SEVERAL_CALLS:
            syncstate.set_call_limit(self.home, {"documents": 1})
        tutor = tutor(fake, fake.default, home=self.home, now=at(31))
        last = tutor.next()
        self.assertEqual(last["step"], syncsteps.STEP_READY, tutor.steps[-3:])
        writes = [step for step in tutor.steps if step["step"] == syncsteps.STEP_WRITE]
        self.assertEqual(len(writes) > 1, calls == SEVERAL_CALLS)
        self.assertEqual(["--call" in step["then"] for step in writes], [calls == SEVERAL_CALLS] * len(writes),
                         "each step of a save of several calls names its call, and no other step does")
        self.assertEqual(tutor.said, [])
        return fake, last

    def test_what_follows_a_recorded_save_is_what_the_table_says(self):
        rows = rows_of(AFTER_TABLE)
        entry = syncids.entry_path(self.rec)
        for calls, first in itertools.product((ONE_CALL, SEVERAL_CALLS), FIRST_SAVE):
            found = row_for(rows, (calls, first), {})
            self.assertIsNotNone(found, (calls, first))
            self.used.add(found)
            fake, last = self.recorded(calls, first)
            printed, reads = "ready", "nothing: it is not asked for"
            if "next" in last:
                self.assertEqual(last["next"], "sync verify")
                printed = "ready, naming `sync verify`"
                checked, gets = self.verify(fake, at(33))
                self.assertEqual(gets, [entry])
                self.assertEqual(checked["step"], syncsteps.STEP_READY)
                self.assertEqual(checked["say"], "Every part of your shared record passed its check.")
                self.assertEqual(checked["verify"]["entry"], {"found": True, "repair": False})
                reads = "the record's listing and the directory entry"
            self.assertEqual((printed, reads), found[2:], (calls, first))
        self.assertEqual(self.used, set(rows))

    def test_the_write_of_a_missing_directory_entry_is_no_save_and_every_reply_to_it_is_a_new_check(self):
        # The entry is written in a call of its own, the first, by a first save of several
        # calls. Here that call is reported and never made, which no report and no head can show.
        class Forgetful(sync_driver.Tutor):
            def _write(self, step):
                if [item["path"] for item in step["code_args"]["files"]] == [entry]:
                    return self.call(sync_driver.parse_command(step["then"], lambda words: "1"))
                return sync_driver.Tutor._write(self, step)

        entry = syncids.entry_path(self.rec)
        fake, last = self.recorded(SEVERAL_CALLS, YES, tutor=Forgetful)
        self.assertEqual(last["next"], "sync verify")
        self.assertIsNone(fake.document(entry))
        step, gets = self.verify(fake, at(33))
        self.assertEqual(gets, [entry])
        self.assertEqual(step["step"], syncsteps.STEP_WRITE)
        self.assertEqual([item["path"] for item in step["code_args"]["files"]], [entry])
        self.assertEqual((step["then"], step["if_refused"], step["if_no_reply"]), ("sync verify",) * 3)
        self.assertIsNone(syncsave.pending(self.home), "it is not a save: no plan.json waits for its reply")
        fake.default.call(step["code_tool"], copy.deepcopy(step["code_args"]))
        checked, gets = self.verify(fake, at(34))
        self.assertEqual(gets, [entry], "the write is not taken on trust: the entry is read again")
        self.assertEqual(checked["verify"]["entry"], {"found": True, "repair": False})

    # --- the tables and the fields, as the module declares them -------------------------------------

    def test_the_module_shows_the_same_tables(self):
        shown = [line.strip() for line in syncsave.__doc__.splitlines()]
        for table in (REPLY_TABLE, HEAD_TABLE, AFTER_TABLE):
            lines = [line.strip() for line in table.strip().splitlines()]
            self.assertIn(lines[0], shown, "the module's description lacks a table")
            start = shown.index(lines[0])
            self.assertEqual(shown[start:start + len(lines)], lines)
            self.assertEqual(shown[start + len(lines)], "", "the module's table has a row more than this one")

    def test_the_tables_cover_every_kind_the_engine_knows(self):
        self.assertEqual(sorted(REFUSAL_LINES), sorted(syncsteps.REFUSAL_KINDS))
        self.assertEqual(set(syncsave.WHYS), set([syncsave.WHY_CHECK, syncsave.WHY_LOST, syncsave.WHY_MISMATCH])
                         | set(REFUSAL_WHYS))
        self.assertEqual(set(syncsave.CALL_STATES), set([syncsave.CALL_WAITING, syncsave.CALL_SENT,
                                                         syncsave.CALL_DONE, syncsave.CALL_REFUSED]))

    def test_a_plan_just_made_has_every_field_the_table_marks_and_no_other(self):
        for first in FIRST_SAVE:
            record = self.planned(first, 1)
            self.assertIsNone(syncsave.plan_problem(record))
            made = [field.name for field in syncsave.PLAN if syncsave.MADE in field.marks]
            self.assertEqual(sorted(record), sorted(made))
            for call in record["calls"]:
                self.assertEqual(sorted(call), sorted(field.name for field in syncsave.PLAN_CALL))
        self.assertEqual(shape.undeclared(record, syncsave.PLAN), [])
        self.assertEqual(shape.lacking(record, syncsave.PLAN, syncsave.MADE), [])

    def test_a_plan_with_a_field_missing_unnamed_or_of_the_wrong_kind_is_not_taken_up(self):
        for how, word in ((FIELD_MISSING, "attempts"), (FIELD_UNNAMED, "note"), (WRONG_KIND, "lost")):
            self.planned(NO)
            self.spoil(how)
            self.assertIn(word, syncsave.plan_problem(self.plan_json()), how)
            self.assertIsNone(syncsave.pending(self.home), how)
            self.assertEqual(syncstate.plan_outcome(self.home), syncstate.OUTCOME_UNKNOWN,
                             "the save's outcome is still unknown, so nothing new is planned over it")
            self.assertEqual(syncsave.plan(self.home, now=at(33))["then"], "sync next --check")
        for change in (lambda record: record.update(kind="another"), lambda record: record.update(calls=[]),
                       lambda record: record["calls"][0].update(status="flying"),
                       lambda record: record["calls"][0].update(documents=[]),
                       lambda record: record.update(awaiting={"why": "a hunch"})):
            record = self.planned(NO)
            change(record)
            self.assertIsNotNone(syncsave.plan_problem(record))

    def test_a_plan_made_wrongly_is_a_bug_and_is_never_written(self):
        # What makes a plan is held to the same list as what reads one: a change that gives a
        # plan a field no line names stops the save before plan.json exists, so no write step
        # is printed for a plan that the next command could not read.
        self.put_back(self.kept[NO])
        real = syncsave._planned_calls

        def with_a_field_no_line_names(made, documents):
            calls = real(made, documents)
            calls[0]["note"] = "added without a line in the table"
            return calls

        with mock.patch.object(syncsave, "_planned_calls", with_a_field_no_line_names):
            with self.assertRaises(ValueError) as caught:
                syncsave.plan(self.home, now=at(31))
        self.assertIn("calls[0].note", str(caught.exception))
        self.assertFalse(os.path.lexists(syncstate.plan_file(self.home)))
        self.assertIsNone(syncstate.plan_outcome(self.home), "no save is in flight")
        self.assertEqual(syncsave.plan(self.home, now=at(32))["action"], syncsave.WRITE)


if __name__ == "__main__":
    unittest.main()
