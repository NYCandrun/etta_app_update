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

import datetime
import hashlib
import json
import os
import random
import re
import shutil
import sys
import tempfile
import unittest

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants as C  # noqa: E402
from ettalib import lessons, partkeys, store, syncids, syncpack, syncsave, syncstate, syncsteps  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
