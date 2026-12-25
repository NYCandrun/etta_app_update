"""Tests for loading the shared learner record into a folder (docs/design/SYNC.md, sections 3.1,
2.6, 6.5 and 7.2):

  - a whole load lists etta/<record id>/p page by page, following the cursors, and a kept
    folder reads the head, then queries by part id, in groups of at most thirty, only the
    parts that changed since its base;
  - a listing is not a snapshot: every slot the head names is checked against the version it
    records, and what disagrees or fails is read again with a fresh head, at most three
    rounds, after which the load stops in plain words with the folder untouched;
  - everything is unpacked and checked in .etta-sync/incoming/ before any file of the
    learner's moves, and an apply that was interrupted is finished before anything else;
  - a core that fails its check falls back to the newest kept core (or a marker, and the
    engine rebuilds from the history); any other part that fails is loaded without, and
    base.json marks its key not held; kept cores come back as backups/state-<date>.json;
  - a local file that differs from the base is never overwritten: the key is a conflict for
    the state machine; a folder whose changes touch other keys than the store's keeps them
    (the merge without replay);
  - a full listing reports the stray documents with their versions for the next save.

The record in the fake store is made by packing directly (syncpack.plan_save, written past the
store's checks), never by the save piece, so these tests depend on the pack format alone. The
learner's folders are real Etta folders made by the engine's own init.
"""

import datetime
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants as C  # noqa: E402
from ettalib import clock, partkeys, store, sync, synccmds, syncids, syncload, syncpack, syncstate  # noqa: E402
from ettalib import syncsteps  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

import sync_retired  # noqa: E402
from sync_fake_store import FakeStore  # noqa: E402

UTC = datetime.timezone.utc
NOW = datetime.datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
SLUG = "73b382c7-0000-4000-8000-000000000000"
TIME = 1766311200123456789          # nanoseconds: more than a double holds exactly


def later(minutes):
    return NOW + datetime.timedelta(minutes=minutes)


def ns(when):
    return int(when.timestamp()) * 1000000000 + 123456789


def carried(home):
    """Every carried file of a folder: {relative path: (size, mtime_ns, SHA-256)}."""
    out = {}
    for key, entries in partkeys.carried_files(home)["parts"].items():
        for entry in entries:
            with open(os.path.join(home, *entry["path"].split("/")), "rb") as handle:
                data = handle.read()
            out[entry["path"]] = (len(data), int(entry["mtime_ns"]), hashlib.sha256(data).hexdigest())
    return out


def everything(folder):
    """Every file under `folder`, hidden ones included: {relative path: (size, mtime_ns, SHA-256)}."""
    out = {}
    if not os.path.isdir(folder):
        return out
    for root, dirs, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            with open(path, "rb") as handle:
                data = handle.read()
            out[os.path.relpath(path, folder).replace(os.sep, "/")] = (
                len(data), os.stat(path).st_mtime_ns, hashlib.sha256(data).hexdigest())
    return out


class AFolderThatMayTakeAFreshCopy(unittest.TestCase):
    """C432: which files a folder may hold and still take a fresh copy of the shared record
    is one function, sync.only_sync_state. `sync next` (sync.py) and `sync link --record`
    (synccmds.py) each had the rule written out."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-fresh-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.folder = os.path.join(self.tmp, "Etta")

    def put(self, *names):
        os.makedirs(self.folder, exist_ok=True)
        for name in names:
            path = os.path.join(self.folder, name)
            if name == syncids.SYNC_DIR:
                os.makedirs(path)
            else:
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write("x\n")

    def test_a_missing_folder_and_an_empty_one(self):
        self.assertIs(sync.only_sync_state(self.folder), True)
        self.put()
        self.assertIs(sync.only_sync_state(self.folder), True)

    def test_a_folder_with_only_the_sync_files_of_a_load_that_stopped(self):
        self.put(syncids.SYNC_DIR)
        self.assertIs(sync.only_sync_state(self.folder), True)
        # The lock a command holds in the folder while it runs is not a file of the learner's.
        self.put(store.LOCK_FILE)
        self.assertIs(sync.only_sync_state(self.folder), True)

    def test_a_folder_with_anything_of_the_learners_in_it(self):
        for name in ("notes.txt", "etta.json", "state.json", ".hidden"):
            with self.subTest(name=name):
                shutil.rmtree(self.folder, ignore_errors=True)
                self.put(syncids.SYNC_DIR, name)
                self.assertIs(sync.only_sync_state(self.folder), False)

    def test_a_folder_that_cannot_be_listed(self):
        self.put()
        with mock.patch.object(os, "listdir", side_effect=PermissionError("no")):
            self.assertIs(sync.only_sync_state(self.folder), False)
        with open(os.path.join(self.tmp, "a-file"), "w", encoding="utf-8") as handle:
            handle.write("x\n")
        self.assertIs(sync.only_sync_state(os.path.join(self.tmp, "a-file")), False)

    def test_linking_asks_the_same_function(self):
        self.assertFalse(hasattr(synccmds, "_only_sync_state"))
        self.assertFalse(hasattr(sync, "_only_sync_state"))
        with mock.patch.object(sync, "only_sync_state", return_value=False) as asked:
            with self.assertRaises(EttaError) as caught:
                synccmds.link(self.folder, SLUG, record=syncids.record_id("2026-12-21T10:00:00Z"))
        self.assertEqual(caught.exception.code, "E_NO_HOME")
        asked.assert_called_once_with(os.path.abspath(self.folder))


class LoadCase(unittest.TestCase):
    """A computer whose folder saves to the fake store, and phones that load from it."""

    PAGE_BYTES = None               # the fake store's page size; None for the real store's

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-syncload-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        options = {} if self.PAGE_BYTES is None else {"page_bytes": self.PAGE_BYTES}
        self.fake = FakeStore(slug=SLUG, **options)
        self.addCleanup(self.fake.close)
        self.computer = os.path.join(self.tmp, "computer", "Etta")
        store.init_home(self.computer, {}, {"name": "Sam"}, now=NOW)
        self.state = store.load(self.computer)
        self.created_at = self.state["created_at"]
        self.rec = syncids.record_id(self.created_at)
        self.learner = {"created_at": self.created_at, "name": "Sam"}
        syncstate.write_link(self.computer, syncstate.make_link(SLUG, self.learner, "computer", now=NOW))
        self.write(self.computer, "charts/slope.svg", "<svg>slope</svg>\n", later(1))
        self.write(self.computer, "lessons/algebra/notes.md", "A line has a slope.\n", later(2))
        self.write(self.computer, "projects/alg_proj_01/model.txt", "My model of a line.\n", later(3))
        self.write(self.computer, "PROGRESS.md", "# Progress\n", later(4))
        self.steps = []
        self.kept_inputs = []           # saved files the load could not remove: {"file", "reason"}

    # --- the learner's folders --------------------------------------------------------------

    def write(self, home, rel, text, when):
        """A learner's file, written with an exact time."""
        data = text.encode("utf-8") if isinstance(text, str) else text
        store.write_raw(home, rel, data, ns(when))

    def study(self, home, when, note="studied"):
        """A command that changes the state: the core and today's history change."""
        state = store.load(home)
        state["settings"] = dict(state.get("settings") or {})
        store.commit(home, state, "test_setup", {"note": note}, when)

    def phone(self, name="phone"):
        return os.path.join(self.tmp, name, "Etta")

    # --- the shared record, made by packing directly ------------------------------------------

    def save(self, home=None, when=NOW, publish=True):
        """One save of what the scan finds changed: pack, plan, write every document into the
        fake store past its checks (publish=False: a save whose documents never landed), then
        record base.json and index.json as a confirmed save does. Returns the plan."""
        home = home or self.computer
        link = syncstate.read_link(home)
        base = syncstate.read_base(home)
        found = syncstate.scan(home)
        streams = dict((key, syncpack.pack_folder_part(home, key, found["parts"][key])) for key in found["changed"])
        plan = syncpack.plan_save(base["head"] if base else None, base["version"] if base else 0, streams,
                                  link["rec"], link["learner"], syncpack.new_plan_id(), link["device"],
                                  clock.iso(when), store.load(home)["seq"], "a" * 64, gone=found["gone"],
                                  adopt=sync_retired.strays_for_save(home, base) if base else ())
        version = base["version"] + 1 if base else 1
        if publish:
            self.publish(plan, version)
        syncstate.write_base(home, plan["head"], version, syncstate.HOW_SAVED, now=when)
        syncstate.update_index(home, dict((key, stream["index"]) for key, stream in streams.items()),
                               gone=found["gone"])
        return plan

    def publish(self, plan, version):
        """Write a planned save's documents into the fake store, past its checks."""
        for item in plan["slots"]:
            self.fake.put_document(item["path"], json.loads(item["text"]))
            self.assertEqual(self.fake.document(item["path"])["version"], item["version"])
        if plan["entry"] is not None:
            self.fake.put_document(plan["entry_path"], json.loads(plan["entry_text"]))
        self.fake.put_document(plan["head_path"], json.loads(plan["head_text"]))
        self.assertEqual(self.fake.document(plan["head_path"])["version"], version)

    def head(self):
        return syncpack.read_head(self.fake.document(syncids.head_path(self.rec))["data"], rec=self.rec)

    def slot_of(self, key, number=0):
        """The store path of one slice of a part the head names."""
        return syncids.slot_path(self.rec, self.head()["parts"][key]["slots"][number][0])

    def damage(self, path):
        """Spoil one slot document's packed bytes, keeping its version as the head records it."""
        doc = self.fake.document(path)
        data = dict(doc["data"])
        blob = data["blob"]
        data["blob"] = ("A" if blob[0] != "A" else "B") + blob[1:]
        self.fake.put_document(path, data, version=doc["version"])

    # --- a load, driven as the tutor would --------------------------------------------------------

    def drive(self, home, surface=None, before=None, between=None, **start):
        """Start a load and carry out every read it asks for, as the tutor would. `before(number,
        step)` runs before each read, and `between(number, step)` after it and before its file is
        used (saves landing mid-load). Returns the summary of the checked load."""
        surface = surface or self.fake.default
        if "slug" not in start and not (os.path.isdir(home) and syncstate.read_link(home) is not None):
            start.update({"slug": SLUG, "rec": self.rec, "created_at": self.created_at})
        out = syncload.start(home, **start)
        step, number = out["step"], 0
        while True:
            self.steps.append(step)
            if before is not None:
                before(number + 1, step)
            reply = surface.run_code_step(step)
            number += 1
            if between is not None:
                between(number, step)
            saved = reply.get("file")
            if saved is not None:
                self.assertTrue(os.path.isfile(saved))
            out = syncload.take(home, saved, cursor=reply.get("nextCursor") or None)
            if saved is not None:
                kept = [item for item in out["inputs_kept"] if item["file"] == saved]
                if kept:
                    self.kept_inputs.append(kept[0])
                else:
                    self.assertIn(saved, out["inputs_removed"], "the file the read saved is removed once used")
                    self.assertFalse(os.path.exists(saved))
            if out.get("done"):
                return out
            step = out["step"]

    def new_link(self, label="phone"):
        return syncstate.make_link(SLUG, self.learner, label, now=NOW)

    def ops(self):
        return [step["op"] for step in self.steps]

    def assert_code(self, code, call, *args, **kwargs):
        with self.assertRaises(EttaError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        return caught.exception

    def assert_plain(self, text):
        """Words for people: no shorthand, no codes, sentences that end."""
        self.assertTrue(text and text[0].isupper() and text.rstrip()[-1] in ".!?", text)
        for bad in ("E_", "pid", "gen ", "N/A", " w/ ", "e.g.", "etc"):
            self.assertNotIn(bad, text)


# --- whole loads -------------------------------------------------------------------------------------

class WholeLoad(LoadCase):

    PAGE_BYTES = 2000               # a page closes after about 2,000 bytes: the listing takes several

    def setUp(self):
        LoadCase.setUp(self)
        self.study(self.computer, later(5))
        self.plan = self.save(when=later(6))

    def test_a_fresh_working_copy_gets_every_file_exactly(self):
        phone = self.phone()
        out = self.drive(phone)
        self.assertEqual(out["status"], syncload.STATUS_READY)
        self.assertEqual(out["mode"], syncload.MODE_WHOLE)
        self.assertGreater(self.ops().count(syncsteps.OP_LIST), 1, "the listing took several pages")
        self.assertEqual(self.kept_inputs, [], "every saved file was removed once used")
        self.assertTrue(all("cursor" in step for step in self.steps[1:]), "each later page follows its cursor")
        self.assertEqual(out["rounds"], 1)
        self.assertEqual(out["head"]["gen"], 1)
        self.assertEqual(out["learner"], self.learner)
        self.assertEqual(out["failed"], [])
        self.assertIsNone(out["say"])
        self.assertEqual(carried(phone), {}, "nothing moves into the folder before the apply")
        applied = syncload.apply(phone, link=self.new_link())
        self.assertTrue(applied["applied"])
        self.assertEqual(carried(phone), carried(self.computer), "every file, byte for byte, with its own time")
        self.assertEqual(syncstate.read_link(phone)["rec"], self.rec)
        base = syncstate.read_base(phone)
        self.assertEqual((base["head"]["gen"], base["head"]["plan"], base["version"], base["how"]),
                         (1, self.plan["plan"], 1, syncstate.HOW_LOADED))
        self.assertEqual(base["not_held"], [])
        found = syncstate.scan(phone)
        self.assertTrue(found["trusted"])
        self.assertFalse(found["unsaved"], "a fresh copy has nothing of its own to save")
        self.assertEqual(found["hashed"], 0, "the index holds the files' own times, so nothing is hashed again")
        self.assertFalse(os.path.exists(syncstate.incoming_dir(phone)), "incoming/ is cleared")
        self.assertIsNone(syncstate.apply_pending(phone))
        self.assertEqual(store.load(phone)["seq"], store.load(self.computer)["seq"])

    def test_a_record_with_no_head_says_so_and_has_nothing_to_apply(self):
        self.fake.remove_document(syncids.head_path(self.rec))
        for path in list(self.fake.documents(syncids.parts_collection(self.rec) + "/")):
            self.fake.remove_document(path)
        out = self.drive(self.phone())
        self.assertEqual(out["status"], syncload.STATUS_NO_RECORD)
        self.assertIsNone(out["head"])
        with self.assertRaises(ValueError):
            syncload.apply(self.phone(), link=self.new_link())

    def test_another_learner_s_head_is_refused_and_nothing_kept(self):
        other = os.path.join(self.tmp, "other", "Etta")
        store.init_home(other, {}, {"name": "Kim"}, now=later(-600))
        kim = store.load(other)
        kim_learner = {"created_at": kim["created_at"], "name": "Kim"}
        kim_rec = syncids.record_id(kim["created_at"])
        syncstate.write_link(other, syncstate.make_link(SLUG, kim_learner, "computer", now=NOW))
        streams = {"core": syncpack.pack_folder_part(other, "core", syncstate.scan(other)["parts"]["core"])}
        plan = syncpack.plan_save(None, 0, streams, kim_rec, kim_learner, syncpack.new_plan_id(), "d" * 8,
                                  clock.iso(NOW), 1, "a" * 64)
        self.fake.put_document(syncids.head_path(self.rec), json.loads(plan["head_text"]))
        phone = self.phone()
        self.assert_code(syncpack.WRONG_RECORD, self.drive, phone)
        self.assertFalse(os.path.exists(syncstate.incoming_dir(phone)), "what was read is not kept")
        self.assertEqual(carried(phone), {})

    def test_a_head_in_a_newer_format_is_refused(self):
        path = syncids.head_path(self.rec)
        data = dict(self.fake.document(path)["data"])
        data["etta"] = C.PACKED_HEAD_FORMAT + 1
        self.fake.put_document(path, data)
        phone = self.phone()
        error = self.assert_code(syncpack.NEWER_FORMAT, self.drive, phone)
        self.assert_plain(error.fix)
        self.assertFalse(os.path.exists(syncstate.incoming_dir(phone)))

    def test_a_record_last_saved_in_an_older_data_format_is_refused_before_anything_is_read_in(self):
        # C375: a shared record written by a version whose data format this engine no longer
        # reads is refused with its head: no part is asked for, nothing is kept or moved in.
        path = syncids.head_path(self.rec)
        data = dict(self.fake.document(path)["data"])
        data["skill"] = dict(data["skill"], schema=C.SCHEMA_OLDEST_READ - 1)
        data["checksum"] = syncids.head_checksum(data)
        self.fake.put_document(path, data)
        phone = self.phone()
        error = self.assert_code("E_OLDER_SCHEMA", self.drive, phone)
        self.assertIn("The shared record", error.message)
        self.assertIn("Your shared Etta record", error.say)
        self.assertEqual(self.ops().count(syncsteps.OP_QUERY), 0, "no part of the record was asked for")
        self.assertFalse(os.path.exists(syncstate.incoming_dir(phone)), "what was read is not kept")
        self.assertEqual(carried(phone), {})

    def test_a_head_that_keeps_failing_its_check_stops_the_load(self):
        path = syncids.head_path(self.rec)
        data = dict(self.fake.document(path)["data"])
        data["seq"] = data["seq"] + 1                   # its checksum no longer matches
        self.fake.put_document(path, data)
        phone = self.phone()
        error = self.assert_code(syncpack.DAMAGED, self.drive, phone)
        self.assertEqual(self.ops().count(syncsteps.OP_GET), C.LOAD_ROUNDS - 1, "read again with each round")
        self.assert_plain(error.fix)
        self.assertFalse(os.path.exists(syncstate.incoming_dir(phone)))
        self.assertEqual(carried(phone), {})

    def test_a_document_too_large_for_a_listing_is_read_alone(self):
        path = self.slot_of("charts")
        self.fake.mark_too_large(path)
        phone = self.phone()
        out = self.drive(phone)
        self.assertEqual(out["status"], syncload.STATUS_READY)
        gets = [step for step in self.steps if step["op"] == syncsteps.OP_GET]
        self.assertEqual([step["path"] for step in gets], [path])
        self.assertEqual(len(self.kept_inputs), 1)
        self.assertIn("left a document out", self.kept_inputs[0]["reason"])
        syncload.apply(phone, link=self.new_link())
        self.assertEqual(carried(phone), carried(self.computer))

    def test_a_load_can_be_canceled_and_its_step_printed_again(self):
        phone = self.phone()
        out = syncload.start(phone, slug=SLUG, rec=self.rec, created_at=self.created_at)
        self.assertTrue(syncload.in_progress(phone))
        self.assertEqual(syncload.current_step(phone), out["step"])
        self.assertEqual(out["step"]["collection"], syncids.parts_collection(self.rec))
        self.assertTrue(syncload.cancel(phone))
        self.assertFalse(syncload.in_progress(phone))
        self.assertIsNone(syncload.current_step(phone))
        with self.assertRaises(ValueError):
            syncload.take(phone, None)

    def test_a_folder_not_linked_must_name_the_record_and_its_learner(self):
        phone = self.phone()
        with self.assertRaises(ValueError):
            syncload.start(phone)
        with self.assertRaises(ValueError):
            syncload.start(phone, slug=SLUG, rec=self.rec, created_at="2025-01-01T00:00:00Z")
        with self.assertRaises(ValueError):
            syncload.start(self.computer, slug=SLUG, rec="r" + "0" * 15)

    def test_a_linked_folder_with_its_base_up_to_date_reads_the_head_alone(self):
        out = self.drive(self.computer)
        self.assertEqual(out["status"], syncload.STATUS_UP_TO_DATE)
        self.assertEqual(out["mode"], syncload.MODE_CHANGED)
        self.assertEqual(self.ops(), [syncsteps.OP_GET])
        with self.assertRaises(ValueError):
            syncload.apply(self.computer)



class JoinedCase(LoadCase):
    """The computer saved; a phone loaded the whole record and is linked to it."""

    def setUp(self):
        LoadCase.setUp(self)
        self.study(self.computer, later(5))
        self.first = self.save(when=later(6))
        self.home = self.phone()
        self.drive(self.home)
        syncload.apply(self.home, link=self.new_link())
        self.steps = []

    def edit(self, rel, text, when, home=None):
        self.write(home or self.computer, rel, text, when)


# --- changed loads ---------------------------------------------------------------------------------

class ChangedLoad(JoinedCase):

    def test_only_the_parts_that_changed_are_queried(self):
        self.edit("charts/slope.svg", "<svg>steeper</svg>\n", later(20))
        plan = self.save(when=later(21))
        before = everything(self.home)
        out = self.drive(self.home)
        after = everything(self.home)
        self.assertEqual(dict((path, value) for path, value in after.items() if "/incoming/" not in path), before,
                         "the reads and checks write nothing outside .etta-sync/incoming/")
        self.assertEqual(out["mode"], syncload.MODE_CHANGED)
        self.assertEqual(self.ops(), [syncsteps.OP_GET, syncsteps.OP_QUERY])
        self.assertEqual(self.steps[1]["where"], [["pid", "in", [plan["parts"]["charts"]]]])
        self.assertEqual(out["keys"]["write"], ["charts"])
        self.assertEqual(out["keys"]["conflict"], [])
        self.assertIn("core", out["keys"]["same"])
        applied = syncload.apply(self.home)
        self.assertEqual(applied["written"], 1)
        self.assertEqual(carried(self.home), carried(self.computer))
        base = syncstate.read_base(self.home)
        self.assertEqual((base["head"]["gen"], base["version"], base["how"]), (2, 2, syncstate.HOW_LOADED))
        found = syncstate.scan(self.home)
        self.assertTrue(found["trusted"])
        self.assertFalse(found["unsaved"])

    def test_a_command_sent_while_the_load_moves_files_is_refused_and_writes_nothing(self):
        """C014: the load that begins a sitting had the same gap as the join, between its last
        look at the folder and the first file it moved. It now holds the folder's lock."""
        self.edit("charts/slope.svg", "<svg>steeper</svg>\n", later(20))
        self.save(when=later(21))
        self.drive(self.home)
        real = syncstate.begin_apply
        seen = {}

        def a_command_arrives(home, details, now=None):
            if not seen:
                before = everything(self.home)
                done = subprocess.run(
                    [sys.executable, "-B", os.path.join(_paths.SCRIPTS_DIR, "etta.py"), "--home", self.home,
                     "--now", clock.iso(later(22)), "set", "daily_goal_minutes", "45"],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
                    env=dict((key, value) for key, value in os.environ.items() if key != "ETTA_NOW"))
                seen["reply"] = json.loads(done.stdout.decode("utf-8"))
                seen["untouched"] = everything(self.home) == before
            return real(home, details, now)

        with mock.patch.object(syncstate, "begin_apply", side_effect=a_command_arrives):
            applied = syncload.apply(self.home)
        self.assertEqual((seen["reply"]["ok"], seen["reply"].get("code")), (False, "E_BUSY"), seen["reply"])
        self.assertIn("nothing was saved", seen["reply"]["message"])
        self.assertTrue(seen["untouched"], "the refused command changed no file")
        self.assertEqual(applied["written"], 1)
        self.assertEqual(carried(self.home), carried(self.computer))
        self.assertNotIn(store.LOCK_FILE, os.listdir(self.home))

    def test_queries_go_in_groups_of_at_most_thirty_part_ids(self):
        for number in range(1, 36):
            self.edit("projects/p%02d/work.txt" % number, "Project %d.\n" % number, later(20 + number))
        plan = self.save(when=later(60))
        out = self.drive(self.home)
        queries = [step for step in self.steps if step["op"] == syncsteps.OP_QUERY]
        self.assertEqual([len(step["where"][0][2]) for step in queries], [30, 5])
        self.assertTrue(all(len(step["where"][0][2]) <= C.STORE_IN_FILTER_MAX_VALUES for step in queries))
        asked = sorted(pid for step in queries for pid in step["where"][0][2])
        self.assertEqual(asked, sorted(pid for key, pid in plan["parts"].items() if key.startswith("project-p")))
        self.assertEqual(len(out["keys"]["write"]), 35)
        syncload.apply(self.home)
        self.assertEqual(carried(self.home), carried(self.computer))

    def test_a_head_that_moved_with_no_part_changed_is_taken_from_the_head_alone(self):
        self.save(when=later(20))                       # nothing changed: a new head, the same parts
        out = self.drive(self.home)
        self.assertEqual(self.ops(), [syncsteps.OP_GET])
        self.assertEqual(out["status"], syncload.STATUS_READY)
        self.assertEqual(out["keys"]["write"], [])
        syncload.apply(self.home)
        self.assertEqual(syncstate.read_base(self.home)["version"], 2)
        self.assertFalse(syncstate.scan(self.home)["unsaved"])

    def test_a_key_the_record_dropped_is_removed(self):
        os.remove(os.path.join(self.computer, "projects", "alg_proj_01", "model.txt"))
        self.save(when=later(20))
        out = self.drive(self.home)
        self.assertEqual(out["keys"]["remove"], ["project-alg_proj_01"])
        applied = syncload.apply(self.home)
        self.assertEqual(applied["removed"], 1)
        self.assertFalse(os.path.exists(os.path.join(self.home, "projects", "alg_proj_01", "model.txt")))
        self.assertNotIn("project-alg_proj_01", syncstate.read_base(self.home)["head"]["parts"])
        self.assertFalse(syncstate.scan(self.home)["unsaved"])

    def test_a_folder_without_a_trusted_list_of_its_files_loads_the_whole_record(self):
        os.remove(os.path.join(self.home, ".etta-sync", "index.json"))
        self.edit("charts/slope.svg", "<svg>steeper</svg>\n", later(20))
        self.save(when=later(21))
        out = self.drive(self.home)
        self.assertEqual(out["mode"], syncload.MODE_WHOLE)
        self.assertIn("trusted list", out["why_whole"])
        self.assertEqual(self.ops()[:2], [syncsteps.OP_GET, syncsteps.OP_LIST])

    def test_a_save_this_folder_took_as_done_that_never_landed_loads_the_whole_record(self):
        self.edit("lessons/algebra/notes.md", "Written on the phone.\n", later(20), home=self.home)
        self.save(home=self.home, when=later(21), publish=False)
        self.edit("charts/slope.svg", "<svg>steeper</svg>\n", later(22))
        self.save(when=later(23))
        out = self.drive(self.home)
        self.assertEqual(out["mode"], syncload.MODE_WHOLE)
        self.assertIn("does not name", out["why_whole"])
        self.assertEqual(out["status"], syncload.STATUS_CONFLICT)
        # The phone's base never reached the store, so which of its files are its own work cannot
        # be told: every file that differs from the record is kept, as a conflict.
        self.assertEqual(out["keys"]["conflict"], ["charts", "lessons-algebra"])
        self.assertEqual(out["keys"]["same"], ["core", "log-2026-12-3", "project-alg_proj_01", "views"])
        self.assertTrue(out["replace_ready"])

    def test_a_folder_linked_to_the_record_needs_no_names(self):
        out = syncload.start(self.home)
        self.assertEqual(out["mode"], syncload.MODE_CHANGED)
        self.assertEqual(out["step"]["path"], syncids.head_path(self.rec))
        with self.assertRaises(ValueError):
            syncload.start(self.home, rec=syncids.record_id("2025-01-01T00:00:00Z"))
        whole = syncload.start(self.home, whole=True)
        self.assertEqual(whole["mode"], syncload.MODE_WHOLE)


# --- the merge without replay, and conflicts ----------------------------------------------------------

class MergeAndConflict(JoinedCase):

    def test_changes_here_to_other_parts_are_kept_for_the_next_save(self):
        self.edit("lessons/algebra/notes.md", "Written on the phone.\n", later(20), home=self.home)
        self.edit("charts/slope.svg", "<svg>steeper</svg>\n", later(21))
        self.save(when=later(22))
        out = self.drive(self.home)
        self.assertEqual(out["status"], syncload.STATUS_READY)
        self.assertEqual(out["keys"]["write"], ["charts"])
        self.assertEqual(out["keys"]["kept_local"], ["lessons-algebra"])
        syncload.apply(self.home)
        with open(os.path.join(self.home, "lessons", "algebra", "notes.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "Written on the phone.\n")
        self.assertEqual(carried(self.home)["charts/slope.svg"], carried(self.computer)["charts/slope.svg"])
        found = syncstate.scan(self.home)
        self.assertEqual(found["changed"], ["lessons-algebra"], "the next save carries the phone's change")
        self.assertEqual(syncstate.read_base(self.home)["head"]["gen"], 2)

    def test_a_file_changed_here_and_in_the_record_is_never_overwritten(self):
        self.edit("charts/slope.svg", "<svg>the phone's</svg>\n", later(20), home=self.home)
        before = everything(self.home)
        self.edit("charts/slope.svg", "<svg>the computer's</svg>\n", later(21))
        self.save(when=later(22))
        out = self.drive(self.home)
        self.assertEqual(out["status"], syncload.STATUS_CONFLICT)
        self.assertEqual(out["keys"]["conflict"], ["charts"])
        self.assertTrue(out["replace_ready"])
        refused = syncload.apply(self.home)
        self.assertEqual(refused, {"applied": False, "status": syncload.STATUS_CONFLICT, "conflicts": ["charts"]})
        after = everything(self.home)
        self.assertEqual(dict((path, value) for path, value in after.items() if not path.startswith(".etta-sync")),
                         dict((path, value) for path, value in before.items() if not path.startswith(".etta-sync")))
        self.assertEqual(syncstate.read_base(self.home)["head"]["gen"], 1)
        # Once the state machine has set the sitting aside, the record replaces the folder's files.
        applied = syncload.apply(self.home, replace=True)
        self.assertTrue(applied["applied"])
        self.assertEqual(carried(self.home), carried(self.computer))
        self.assertFalse(syncstate.scan(self.home)["unsaved"])

    def test_a_conflict_reads_this_folder_s_other_changed_parts_so_the_record_can_replace_them(self):
        self.edit("charts/slope.svg", "<svg>the phone's</svg>\n", later(20), home=self.home)
        self.edit("lessons/algebra/notes.md", "Written on the phone.\n", later(20), home=self.home)
        self.edit("charts/slope.svg", "<svg>the computer's</svg>\n", later(21))
        self.save(when=later(22))
        out = self.drive(self.home)
        self.assertEqual(out["mode"], syncload.MODE_CHANGED)
        self.assertEqual(out["keys"]["conflict"], ["charts"])
        self.assertEqual(out["keys"]["kept_local"], ["lessons-algebra"])
        self.assertTrue(out["replace_ready"], "the phone's changed lessons were read as well")
        syncload.apply(self.home, replace=True)
        self.assertEqual(carried(self.home), carried(self.computer))

    def test_a_whole_load_keeps_this_folder_s_changes_to_parts_the_record_did_not_change(self):
        self.edit("lessons/algebra/notes.md", "Written on the phone.\n", later(20), home=self.home)
        self.edit("charts/slope.svg", "<svg>steeper</svg>\n", later(21))
        self.save(when=later(22))
        out = self.drive(self.home, whole=True)
        self.assertEqual(out["mode"], syncload.MODE_WHOLE)
        self.assertEqual(out["keys"]["write"], ["charts"])
        self.assertEqual(out["keys"]["kept_local"], ["lessons-algebra"])
        syncload.apply(self.home)
        with open(os.path.join(self.home, "lessons", "algebra", "notes.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "Written on the phone.\n")
        self.assertEqual(syncstate.scan(self.home)["changed"], ["lessons-algebra"],
                         "the index holds the record's files, so the next save still carries the phone's")

    def test_a_change_made_after_the_check_is_caught_before_anything_moves(self):
        self.edit("charts/slope.svg", "<svg>the computer's</svg>\n", later(21))
        self.save(when=later(22))
        out = self.drive(self.home)
        self.assertEqual(out["status"], syncload.STATUS_READY)
        self.edit("charts/slope.svg", "<svg>drawn while the load was read</svg>\n", later(23), home=self.home)
        before = carried(self.home)
        refused = syncload.apply(self.home)
        self.assertEqual(refused["status"], syncload.STATUS_CONFLICT)
        self.assertEqual(carried(self.home), before)

    def test_a_save_made_after_the_check_makes_the_load_stale(self):
        self.edit("charts/slope.svg", "<svg>the computer's</svg>\n", later(21))
        self.save(when=later(22))
        self.drive(self.home)
        self.edit("lessons/algebra/notes.md", "Written on the phone.\n", later(23), home=self.home)
        self.save(home=self.home, when=later(24), publish=False)
        refused = syncload.apply(self.home)
        self.assertEqual(refused["status"], syncload.STATUS_STALE)
        self.assertFalse(refused["applied"])

    def test_replace_keeps_the_paths_it_is_told_to_keep(self):
        self.edit("charts/slope.svg", "<svg>the phone's</svg>\n", later(20), home=self.home)
        self.edit("charts/extra.svg", "<svg>only here</svg>\n", later(20), home=self.home)
        self.edit("projects/mine/work.txt", "Only here.\n", later(20), home=self.home)
        self.edit("charts/slope.svg", "<svg>the computer's</svg>\n", later(21))
        self.save(when=later(22))
        self.drive(self.home)
        syncload.apply(self.home, replace=True, keep=["projects/mine/work.txt"])
        self.assertTrue(os.path.exists(os.path.join(self.home, "projects", "mine", "work.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.home, "charts", "extra.svg")))
        mine = carried(self.home)
        del mine["projects/mine/work.txt"]
        self.assertEqual(mine, carried(self.computer))


# --- a listing is not a snapshot ------------------------------------------------------------------------

class Rounds(LoadCase):

    PAGE_BYTES = 1                  # one document a page: saves can land between any two

    def setUp(self):
        LoadCase.setUp(self)
        self.study(self.computer, later(5))
        self.save(when=later(6))
        self.number = 0

    def three_saves(self):
        plans = []
        for _ in range(3):
            self.number += 1
            self.edit_chart("<svg>version %d</svg>\n" % self.number, later(10 + self.number))
            plans.append(self.save(when=later(10 + self.number)))
        return plans

    def edit_chart(self, text, when):
        self.write(self.computer, "charts/slope.svg", text, when)

    def test_saves_landing_between_pages_are_read_again_with_a_fresh_head(self):
        first_charts = self.head()["parts"]["charts"]["slots"][0][0]
        landed = []

        def between(number, step):
            if number == 1:
                self.assertEqual(step["op"], syncsteps.OP_LIST)
                landed.extend(self.three_saves())

        out = self.drive(self.phone(), between=between)
        self.assertIn(first_charts, [item[0] for item in landed[-1]["reused"]],
                      "the third save reused a slot the first head named")
        self.assertEqual(out["status"], syncload.STATUS_READY)
        self.assertEqual(out["rounds"], 2)
        self.assertEqual(out["head"]["gen"], 4)
        second = self.ops()[self.ops().index(syncsteps.OP_GET):]
        self.assertEqual(second, [syncsteps.OP_GET, syncsteps.OP_QUERY])
        syncload.apply(self.phone(), link=self.new_link())
        self.assertEqual(carried(self.phone()), carried(self.computer))

    def keep_saving(self):
        """Saves that land around every read of the head: three just before it, so that the head
        names slices this load has not read at their versions, and three just after it, so that
        the third reuses the slot of the head's chart before the load can read it."""
        def before(number, step):
            if step["op"] == syncsteps.OP_GET:
                self.three_saves()

        def between(number, step):
            if number == 1 or step["op"] == syncsteps.OP_GET:
                self.three_saves()

        return {"before": before, "between": between}

    def test_a_record_that_keeps_changing_stops_after_three_rounds(self):
        phone = self.phone()
        error = self.assert_code(syncload.KEPT_CHANGING, self.drive, phone, **self.keep_saving())
        self.assertIn("%d rounds" % C.LOAD_ROUNDS, error.message)
        self.assert_plain(error.message)
        self.assert_plain(error.fix)
        self.assertEqual(self.ops().count(syncsteps.OP_GET), C.LOAD_ROUNDS - 1)
        self.assertEqual(carried(phone), {}, "nothing in the folder was changed")
        self.assertFalse(os.path.exists(syncstate.incoming_dir(phone)))

    def test_a_kept_folder_that_kept_changing_is_left_as_it_was(self):
        phone = self.phone()
        self.drive(phone)
        syncload.apply(phone, link=self.new_link())
        before = everything(phone)
        self.steps = []
        self.assert_code(syncload.KEPT_CHANGING, self.drive, phone, **self.keep_saving())
        self.assertEqual(self.ops().count(syncsteps.OP_GET), C.LOAD_ROUNDS)
        self.assertEqual(everything(phone), before, "nothing in the folder was changed, its sync files included")


# --- parts that fail their checks ------------------------------------------------------------------------

class Damage(LoadCase):

    def setUp(self):
        LoadCase.setUp(self)
        self.study(self.computer, later(5))

    def test_a_part_that_fails_is_read_once_more_then_loaded_without(self):
        self.save(when=later(6))
        self.damage(self.slot_of("lessons-algebra"))
        phone = self.phone()
        out = self.drive(phone)
        self.assertEqual(out["rounds"], 2, "read once more with a fresh head")
        self.assertEqual(out["status"], syncload.STATUS_READY)
        self.assertEqual([item["key"] for item in out["failed"]], ["lessons-algebra"])
        self.assertEqual(out["keys"]["not_held"], ["lessons-algebra"])
        # C367: a first load is also told where the part can be repaired. (The words ended at
        # "Everything else is loaded." before.)
        self.assertEqual(out["say"], "One part of your saved record didn't pass its check: the lesson notes for "
                                     "algebra. Everything else is loaded. If you also keep Etta in a folder on a "
                                     "computer, open Etta there and ask it to check your shared record: it can "
                                     "repair this from that folder's own copy.")
        applied = syncload.apply(phone, link=self.new_link())
        self.assertEqual(applied["not_held"], ["lessons-algebra"])
        self.assertEqual(syncstate.read_base(phone)["not_held"], ["lessons-algebra"])
        expected = carried(self.computer)
        del expected["lessons/algebra/notes.md"]
        self.assertEqual(carried(phone), expected)
        found = syncstate.scan(phone)
        self.assertEqual(found["not_held"], ["lessons-algebra"])
        self.assertFalse(found["unsaved"], "a part not held is never saved over the record's")

    def test_a_kept_folder_keeps_its_own_copy_of_a_part_that_fails(self):
        self.save(when=later(6))
        phone = self.phone()
        self.drive(phone)
        syncload.apply(phone, link=self.new_link())
        self.write(self.computer, "lessons/algebra/notes.md", "A line has a slope and a height.\n", later(20))
        self.write(self.computer, "charts/slope.svg", "<svg>steeper</svg>\n", later(20))
        self.save(when=later(21))
        self.damage(self.slot_of("lessons-algebra"))
        out = self.drive(phone)
        self.assertEqual(out["keys"]["not_held"], ["lessons-algebra"])
        self.assertEqual(out["keys"]["write"], ["charts"])
        # A linked folder that is not a chat's working copy is not sent to "a computer" (C367).
        self.assertTrue(out["say"].endswith("Everything else is loaded."), out["say"])
        self.assertEqual(syncload.apply(phone)["say"], out["say"])
        with open(os.path.join(phone, "lessons", "algebra", "notes.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "A line has a slope.\n")
        self.assertEqual(syncstate.read_base(phone)["not_held"], ["lessons-algebra"])

    def test_a_core_that_fails_falls_back_to_the_newest_kept_core(self):
        self.save(when=later(6))
        tomorrow = later(24 * 60)
        self.study(self.computer, tomorrow, note="the next day")
        self.save(when=tomorrow + datetime.timedelta(minutes=1))
        head = self.head()
        self.assertEqual([entry["date"] for entry in head["keep"]], ["2026-12-21"])
        self.damage(self.slot_of("core"))
        phone = self.phone()
        out = self.drive(phone)
        self.assertEqual(out["core"], syncload.CORE_KEPT)
        self.assertEqual(out["core_date"], "2026-12-21")
        self.assertEqual(out["failed"], [], "the core is never loaded without")
        self.assertIn("the copy kept from December 21, 2026", out["say"])
        self.assert_plain(out["say"])
        applied = syncload.apply(phone, link=self.new_link())
        self.assertEqual(applied["backups"], ["backups/state-2026-12-21.json"])
        self.assertEqual(syncstate.read_base(phone)["not_held"], [])
        state = store.load(phone)
        self.assertEqual(state["seq"], store.load(self.computer)["seq"], "the history brings the kept core up to date")
        self.assertIn("core", syncstate.scan(phone)["changed"], "the next save writes a sound core again")

    def test_a_kept_core_never_takes_away_a_quiz_in_progress_here(self):
        self.write(self.computer, "pending/q-20261221-test.json", "{}\n", later(5))
        self.save(when=later(6))
        phone = self.phone()
        self.drive(phone)
        syncload.apply(phone, link=self.new_link())
        self.study(self.computer, later(10), note="the quiz recorded")
        os.remove(os.path.join(self.computer, "pending", "q-20261221-test.json"))
        self.save(when=later(11))
        tomorrow = later(24 * 60)
        self.study(self.computer, tomorrow, note="the next day")
        self.save(when=tomorrow + datetime.timedelta(minutes=1))
        self.damage(self.slot_of("core"))
        self.steps = []
        out = self.drive(phone)
        self.assertEqual(out["core"], syncload.CORE_KEPT, "the kept core is newer than this folder's own")
        self.assertEqual(out["keys"]["write"][0], "core")
        syncload.apply(phone)
        self.assertTrue(os.path.exists(os.path.join(phone, "pending", "q-20261221-test.json")))
        self.assertEqual(store.load(phone)["seq"], store.load(self.computer)["seq"])

    def test_with_no_sound_core_the_engine_rebuilds_from_the_history(self):
        self.save(when=later(6))
        self.damage(self.slot_of("core"))
        phone = self.phone()
        out = self.drive(phone)
        self.assertEqual(out["core"], syncload.CORE_REBUILT)
        self.assertIn("rebuilt your plan and progress from your history", out["say"])
        syncload.apply(phone, link=self.new_link())
        self.assertFalse(os.path.exists(os.path.join(phone, "state.json")))
        state = store.load(phone)
        self.assertEqual(state["seq"], store.load(self.computer)["seq"])
        self.assertEqual(state["created_at"], self.created_at)

    def log_keys(self):
        return sorted(key for key in self.head()["parts"] if key.startswith("log-"))

    def test_with_no_sound_core_and_no_history_the_load_stops_and_names_the_repair(self):
        # C359: the marker of a rebuilt core rests on the history. With that gone too, the load
        # used to be applied and the next command to fail with advice that fits no phone.
        self.save(when=later(6))
        self.damage(self.slot_of("core"))
        for key in self.log_keys():
            self.damage(self.slot_of(key))
        phone = self.phone()
        error = self.assert_code("E_SYNC_DAMAGED", self.drive, phone)
        self.assertIn("cannot be opened from the shared record", error.message)
        self.assertIn("`sync verify`", error.fix)
        self.assertIn("on a computer", error.fix)
        self.assertIn("Nothing was changed", error.fix)
        self.assert_plain(error.message)
        self.assertFalse(os.path.exists(syncstate.incoming_dir(phone)), "nothing of the load is left to apply")
        self.assertFalse(os.path.exists(os.path.join(phone, "etta.json")), "no half-made record is left")
        self.assertIsNone(syncload.checked(phone))

    def test_with_no_sound_core_and_the_oldest_week_gone_the_load_stops_as_well(self):
        self.save(when=later(6))
        week = datetime.timedelta(days=7)
        self.study(self.computer, later(0) + week, note="a week on")
        self.save(when=later(1) + week)
        self.study(self.computer, later(0) + 2 * week, note="two weeks on")
        self.save(when=later(1) + 2 * week)
        logs = self.log_keys()
        self.assertEqual(len(logs), 3)
        for entry in self.head().get("keep", []):
            for slot in entry["slots"]:
                self.damage(syncids.slot_path(self.rec, slot[0]))
        self.damage(self.slot_of("core"))
        self.damage(self.slot_of(logs[0]))
        error = self.assert_code("E_SYNC_DAMAGED", self.drive, self.phone())
        self.assertIn("`sync verify`", error.fix)

    def test_with_no_sound_core_and_a_later_week_gone_the_load_still_rebuilds(self):
        # The control for the two above: a record the history can still rebuild loads as before.
        self.save(when=later(6))
        week = datetime.timedelta(days=7)
        self.study(self.computer, later(0) + week, note="a week on")
        self.save(when=later(1) + week)
        for entry in self.head().get("keep", []):
            for slot in entry["slots"]:
                self.damage(syncids.slot_path(self.rec, slot[0]))
        self.damage(self.slot_of("core"))
        self.damage(self.slot_of(self.log_keys()[-1]))
        out = self.drive(self.phone())
        self.assertEqual(out["core"], syncload.CORE_REBUILT)
        self.assertEqual([item["key"] for item in out["failed"]], [self.log_keys()[-1]])

    def test_kept_cores_come_back_as_backups_in_a_fresh_copy(self):
        self.save(when=later(6))
        seq = store.load(self.computer)["seq"]
        tomorrow = later(24 * 60)
        self.study(self.computer, tomorrow, note="the next day")
        self.save(when=tomorrow + datetime.timedelta(minutes=1))
        phone = self.phone()
        out = self.drive(phone)
        self.assertEqual(out["core"], syncload.CORE_LOADED)
        self.assertEqual(out["backups"], ["2026-12-21"])
        syncload.apply(phone, link=self.new_link())
        backup = os.path.join(phone, "backups", "state-2026-12-21.json")
        with open(backup, "rb") as handle:
            kept = json.loads(handle.read().decode("utf-8"))
        self.assertEqual(kept["seq"], seq, "the core of the day before")
        self.assertLess(seq, store.load(self.computer)["seq"])
        self.assertEqual(carried(phone), carried(self.computer))
        self.assertFalse(syncstate.scan(phone)["unsaved"])

    def test_a_part_not_held_is_written_once_it_passes_if_this_folder_left_it_alone(self):
        self.save(when=later(6))
        phone = self.phone()
        self.drive(phone)
        syncload.apply(phone, link=self.new_link())
        self.write(self.computer, "lessons/algebra/notes.md", "A line has a slope and a height.\n", later(20))
        self.save(when=later(21))
        self.damage(self.slot_of("lessons-algebra"))
        self.drive(phone)
        syncload.apply(phone)
        self.assertEqual(syncstate.read_base(phone)["not_held"], ["lessons-algebra"])
        self.write(self.computer, "lessons/algebra/notes.md", "Slope is rise over run.\n", later(30))
        self.save(when=later(31))
        out = self.drive(phone)
        self.assertEqual(out["keys"]["write"], ["lessons-algebra"])
        syncload.apply(phone)
        self.assertEqual(carried(phone), carried(self.computer))
        self.assertEqual(syncstate.read_base(phone)["not_held"], [])
        self.assertFalse(syncstate.scan(phone)["unsaved"])

    def test_a_part_not_held_that_this_folder_changed_stays_its_own(self):
        self.save(when=later(6))
        phone = self.phone()
        self.drive(phone)
        syncload.apply(phone, link=self.new_link())
        self.write(self.computer, "lessons/algebra/notes.md", "A line has a slope and a height.\n", later(20))
        self.save(when=later(21))
        self.damage(self.slot_of("lessons-algebra"))
        self.drive(phone)
        syncload.apply(phone)
        self.write(phone, "lessons/algebra/notes.md", "Written on the phone.\n", later(25))
        self.write(self.computer, "lessons/algebra/notes.md", "Slope is rise over run.\n", later(30))
        self.save(when=later(31))
        out = self.drive(phone)
        self.assertEqual(out["keys"]["not_held"], ["lessons-algebra"])
        syncload.apply(phone)
        with open(os.path.join(phone, "lessons", "algebra", "notes.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "Written on the phone.\n")

    def test_a_kept_folder_whose_core_fails_keeps_its_own_and_catches_up_from_the_history(self):
        self.save(when=later(6))
        phone = self.phone()
        self.drive(phone)
        syncload.apply(phone, link=self.new_link())
        self.study(self.computer, later(20), note="later the same day")
        self.save(when=later(21))
        self.damage(self.slot_of("core"))
        self.steps = []
        out = self.drive(phone)
        self.assertEqual(out["mode"], syncload.MODE_WHOLE)
        self.assertIn("plan and progress", out["why_whole"])
        self.assertEqual(out["core"], syncload.CORE_OWN)
        self.assertIn("kept this folder's own copy", out["say"])
        syncload.apply(phone)
        self.assertEqual(store.load(phone)["seq"], store.load(self.computer)["seq"])
        self.assertIn("core", syncstate.scan(phone)["changed"], "the next save writes a sound core again")

    def test_the_part_of_a_partial_copy_is_applied_last(self):
        self.save(when=later(6))
        base = syncstate.read_base(self.computer)
        files = [{"path": "charts/slope.svg", "data": b"<svg>from a partial copy</svg>\n", "mtime_ns": ns(later(30))}]
        stream = syncpack.pack_files(partkeys.LOOSE, files, deleted=["lessons/algebra/notes.md"])
        plan = syncpack.plan_save(base["head"], base["version"], {partkeys.LOOSE: stream}, self.rec, self.learner,
                                  syncpack.new_plan_id(), "partial1", clock.iso(later(31)), 1, "b" * 64)
        self.publish(plan, 2)
        phone = self.phone()
        self.drive(phone)
        syncload.apply(phone, link=self.new_link())
        expected = carried(self.computer)
        del expected["lessons/algebra/notes.md"]
        data = b"<svg>from a partial copy</svg>\n"
        expected["charts/slope.svg"] = (len(data), ns(later(30)), hashlib.sha256(data).hexdigest())
        self.assertEqual(carried(phone), expected)
        # The computer, kept since its last save, needs the whole record to put the two together.
        self.steps = []
        out = self.drive(self.computer)
        self.assertEqual(out["mode"], syncload.MODE_WHOLE)
        self.assertIn("only part of it", out["why_whole"])
        self.assertEqual(out["keys"]["conflict"], [])
        syncload.apply(self.computer)
        self.assertEqual(carried(self.computer), expected)


# --- an apply that was interrupted ------------------------------------------------------------------------

class Interrupted(LoadCase):

    def setUp(self):
        LoadCase.setUp(self)
        self.study(self.computer, later(5))
        self.save(when=later(6))
        self.home = self.phone()
        self.drive(self.home)

    def interrupt_after(self, writes):
        """Make the apply stop after this many of the learner's files were written."""
        real = store.write_raw
        count = [0]

        def write_raw(home, rel, data, mtime_ns):
            if os.path.abspath(home) == os.path.abspath(self.home) and not rel.startswith(".etta-sync"):
                count[0] += 1
                if count[0] > writes:
                    raise KeyboardInterrupt("the sitting stopped")
            return real(home, rel, data, mtime_ns)

        return mock.patch.object(store, "write_raw", side_effect=write_raw)

    def test_an_interrupted_apply_is_finished_before_anything_else(self):
        with self.interrupt_after(2):
            with self.assertRaises(KeyboardInterrupt):
                syncload.apply(self.home, link=self.new_link())
        self.assertIsNotNone(syncstate.apply_pending(self.home))
        self.assert_code("E_SYNC_LOAD_UNFINISHED", syncload.start, self.home, slug=SLUG, rec=self.rec,
                         created_at=self.created_at)
        self.assert_code("E_SYNC_LOAD_UNFINISHED", syncload.cancel, self.home)
        done = syncload.finish_pending(self.home)
        self.assertTrue(done["applied"])
        self.assertIsNone(syncstate.apply_pending(self.home))
        self.assertEqual(carried(self.home), carried(self.computer))
        self.assertEqual(syncstate.read_link(self.home)["rec"], self.rec)
        self.assertFalse(syncstate.scan(self.home)["unsaved"])
        self.assertIsNone(syncload.finish_pending(self.home), "nothing is left to finish")

    def test_an_apply_whose_files_are_gone_is_given_up_safely(self):
        with self.interrupt_after(2):
            with self.assertRaises(KeyboardInterrupt):
                syncload.apply(self.home, link=self.new_link())
        os.remove(os.path.join(syncstate.incoming_dir(self.home), syncload.CHECKED_FILE))
        done = syncload.finish_pending(self.home)
        self.assertEqual(done["status"], "abandoned")
        self.assert_plain(done["reason"][0].upper() + done["reason"][1:] + ".")
        self.assertIsNone(syncstate.apply_pending(self.home))
        self.assertFalse(os.path.exists(syncstate.incoming_dir(self.home)))
        # The next load starts afresh and puts everything in place.
        self.steps = []
        self.drive(self.home)
        syncload.apply(self.home, link=self.new_link())
        self.assertEqual(carried(self.home), carried(self.computer))


# --- stray documents ------------------------------------------------------------------------------------

class Strays(LoadCase):

    def setUp(self):
        LoadCase.setUp(self)
        self.study(self.computer, later(5))
        self.save(when=later(6))
        self.edit_count = 0

    def stray(self, slot, base):
        """A slot document no head names: written by a save that expected head version `base`."""
        data = dict(self.fake.document(self.slot_of("charts"))["data"])
        data["base"] = base
        path = syncids.slot_path(self.rec, slot)
        self.fake.put_document(path, data)
        return path

    def test_a_full_listing_reports_strays_and_the_next_save_adopts_the_safe_ones(self):
        self.stray("s000000001", 0)         # its save expected no head: it can never commit
        self.stray("s000000002", 1)         # its save expected the current head: it still might
        phone = self.phone()
        out = self.drive(phone)
        self.assertEqual(out["strays"], {"found": 2, "adoptable": 1})
        syncload.apply(phone, link=self.new_link())
        self.assertEqual(syncload.read_strays(phone)["strays"],
                         [{"slot": "s000000001", "version": 1, "base": 0},
                          {"slot": "s000000002", "version": 1, "base": 1}])
        self.assertEqual(sync_retired.strays_for_save(phone), [["s000000001", 1]])
        self.write(phone, "charts/slope.svg", "<svg>from the phone</svg>\n", later(30))
        plan = self.save(home=phone, when=later(31))
        self.assertEqual(plan["adopted"], [["s000000001", 1]])
        self.assertIn(["s000000001", 1, 2], plan["head"]["free"])
        # Adopted, the first is in the free list and no longer stray. The head is now at version
        # 2, so the save that wrote the second, which expected version 1, can never commit either.
        self.assertEqual(sync_retired.strays_for_save(phone), [["s000000002", 1]])

    def test_a_changed_load_finds_no_strays_and_keeps_what_the_listing_found(self):
        self.stray("s000000001", 0)
        phone = self.phone()
        self.drive(phone)
        syncload.apply(phone, link=self.new_link())
        self.write(self.computer, "charts/slope.svg", "<svg>steeper</svg>\n", later(30))
        self.save(when=later(31))
        self.steps = []
        out = self.drive(phone)
        self.assertEqual(out["mode"], syncload.MODE_CHANGED)
        self.assertIsNone(out["strays"])
        syncload.apply(phone)
        self.assertEqual(sync_retired.strays_for_save(phone), [["s000000001", 1]])


if __name__ == "__main__":
    unittest.main()
