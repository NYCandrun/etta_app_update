"""Tests for a linked folder's sync state and the identity checks (docs/design/SYNC.md, sections
1.1, 2.2 and 4):

  - where .etta-sync/out/, incoming/ and aside/<time>/ are, and the chat working copies
    etta-records/<record id> and etta-records/new, which `open --root` finds;
  - link.json, base.json (with the keys not held), index.json and step.json are written and
    read back, every write atomic, inside .etta-sync/ and never through write_text, and a
    damaged or newer file is refused in plain words;
  - the folder scan hashes only files whose size or modification time changed, groups the
    carried files by part key, and reports the changed keys, the keys gone and the files kept
    on this device only;
  - the checks before every save (record ids, learners, store paths, an unknown outcome, a
    half-applied load) and before every load (record id and learner, then format), none of
    which writes anything.

Real Etta folders are made with the engine's own init; heads are made with the pack format's
own plan_save, so these tests use the files exactly as the sync commands will.
"""

import datetime
import hashlib
import json
import os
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
from ettalib import clock, partkeys, store, syncids, syncpack, syncstate, syncsteps  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

NOW = datetime.datetime(2026, 12, 21, 10, 0, tzinfo=datetime.timezone.utc)
SLUG = "73b382c7-0000-4000-8000-000000000000"
TIME = 1766311200123456789          # nanoseconds: more than a double holds exactly


def later(minutes):
    return NOW + datetime.timedelta(minutes=minutes)


def snapshot(folder):
    """Every file under `folder` (hidden ones included): {relative path: (size, mtime_ns, SHA-256)}."""
    out = {}
    for root, dirs, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            with open(path, "rb") as handle:
                data = handle.read()
            info = os.stat(path)
            out[os.path.relpath(path, folder).replace(os.sep, "/")] = (
                len(data), info.st_mtime_ns, hashlib.sha256(data).hexdigest())
    return out


def load_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def doubles(value):
    """A value as the store gives it back: every number a double."""
    return json.loads(json.dumps(value), parse_int=float)


class FolderTest(unittest.TestCase):
    """A fresh Etta folder made by init, in a temporary folder removed afterward."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-syncstate-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.new_home("Etta", NOW, "Sam")

    def new_home(self, name, when, learner_name):
        home = os.path.join(self.tmp, name)
        store.init_home(home, {}, {"name": learner_name}, now=when)
        return home

    def learner(self, home=None):
        state = store.load(home or self.home)
        return {"created_at": state["created_at"], "name": state["learner"]["name"]}

    def link(self, home=None, label="computer"):
        home = home or self.home
        return syncstate.write_link(home, syncstate.make_link(SLUG, self.learner(home), label, now=NOW))

    def write(self, rel, data, mtime_ns=None, home=None):
        """A learner's file, written by the engine's raw writer with an exact time."""
        if isinstance(data, str):
            data = data.encode("utf-8")
        store.write_raw(home or self.home, rel, data, mtime_ns)

    def save(self, home=None, now=NOW, version=None):
        """One save of what the scan finds changed, as the save will make it: pack the changed
        keys, plan, and on confirmation record base.json first, then index.json. Returns
        (the plan, the scan)."""
        home = home or self.home
        link = syncstate.read_link(home)
        base = syncstate.read_base(home)
        found = syncstate.scan(home)
        streams = {key: syncpack.pack_folder_part(home, key, found["parts"][key]) for key in found["changed"]}
        plan = syncpack.plan_save(base["head"] if base else None, base["version"] if base else 0, streams,
                                  link["rec"], link["learner"], syncpack.new_plan_id(), link["device"],
                                  clock.iso(now), store.load(home)["seq"], "a" * 64, gone=found["gone"])
        syncstate.check_before_save(home, paths=[path for call in plan["calls"] for path in call])
        syncstate.write_plan(home, {"plan": plan["plan"], "calls": plan["calls"]})
        new_version = version if version is not None else (base["version"] + 1 if base else 1)
        syncstate.write_base(home, plan["head"], new_version, syncstate.HOW_SAVED, now=now)
        syncstate.update_index(home, {key: stream["index"] for key, stream in streams.items()}, gone=found["gone"])
        syncstate.clear_out(home)
        return plan, found


# --- places --------------------------------------------------------------------------------------------

class Places(FolderTest):

    def test_out_incoming_and_aside_are_inside_the_sync_folder(self):
        sync = os.path.join(os.path.abspath(self.home), ".etta-sync")
        self.assertEqual(syncstate.sync_dir(self.home), sync)
        self.assertEqual(syncstate.out_dir(self.home), os.path.join(sync, "out"))
        self.assertEqual(syncstate.plan_file(self.home), os.path.join(sync, "out", "plan.json"))
        self.assertEqual(syncstate.record_page_file(self.home), os.path.join(sync, "out", "record-page.html"))
        self.assertEqual(syncstate.out_file(self.home, "head.json"), os.path.join(sync, "out", "head.json"))
        self.assertEqual(syncstate.incoming_dir(self.home), os.path.join(sync, "incoming"))
        self.assertEqual(syncstate.aside_root(self.home), os.path.join(sync, "aside"))
        for path in (syncstate.out_dir(self.home), syncstate.incoming_dir(self.home), syncstate.aside_root(self.home)):
            rel = os.path.relpath(path, self.home).replace(os.sep, "/")
            self.assertIsNone(partkeys.part_key(rel + "/x.json"), rel)

    def test_a_file_in_out_has_a_plain_name(self):
        for name in ("", "a/b.json", "..", ".hidden", "x.json.tmp", "a b.json", None, "../link.json"):
            with self.assertRaises(ValueError, msg=repr(name)):
                syncstate.out_file(self.home, name)

    def test_a_new_aside_folder_is_named_by_the_time_without_colons(self):
        here = datetime.datetime(2026, 12, 21, 16, 30, 5, tzinfo=datetime.timezone(datetime.timedelta(hours=5)))
        path = syncstate.new_aside_dir(self.home, here)
        self.assertEqual(path, os.path.join(syncstate.aside_root(self.home), "20261221T113005Z"))
        self.assertFalse(os.path.exists(path), "the folder is made by whoever writes into it")
        self.assertNotIn(":", os.path.basename(path))

    def test_a_taken_aside_name_gets_a_number(self):
        root = syncstate.aside_root(self.home)
        os.makedirs(os.path.join(root, "20261221T100000Z"))
        os.makedirs(os.path.join(root, "20261221T100000Z-2.partial"))
        self.assertEqual(syncstate.new_aside_dir(self.home, NOW), os.path.join(root, "20261221T100000Z-3"))

    def test_aside_folders_are_listed_oldest_first_without_unfinished_ones(self):
        root = syncstate.aside_root(self.home)
        for name in ("20261221T100000Z-10", "20261221T100000Z-2", "20261221T100000Z", "20261220T235959Z",
                     "20261222T000000Z.partial"):
            os.makedirs(os.path.join(root, name))
        with open(os.path.join(root, "stray.txt"), "w") as handle:
            handle.write("not a folder")
        names = [os.path.basename(path) for path in syncstate.aside_dirs(self.home)]
        self.assertEqual(names, ["20261220T235959Z", "20261221T100000Z", "20261221T100000Z-2", "20261221T100000Z-10"])

    def test_no_aside_folder_means_an_empty_list(self):
        self.assertEqual(syncstate.aside_dirs(self.home), [])


class ChatWorkingCopies(FolderTest):

    def test_a_learner_s_working_copy_is_named_by_the_record_id(self):
        rec = syncids.record_id(self.learner()["created_at"])
        sandbox = os.path.join(self.tmp, "sandbox")
        self.assertEqual(syncstate.records_root(sandbox), os.path.join(sandbox, "etta-records"))
        self.assertEqual(syncstate.working_copy(sandbox, rec), os.path.join(sandbox, "etta-records", rec))
        self.assertEqual(syncstate.new_working_copy(sandbox), os.path.join(sandbox, "etta-records", "new"))
        self.assertEqual(syncstate.working_copy_name(syncstate.working_copy(sandbox, rec)), rec)
        self.assertEqual(syncstate.working_copy_name(syncstate.new_working_copy(sandbox)), "new")

    def test_only_record_ids_and_new_are_working_copy_names(self):
        sandbox = os.path.join(self.tmp, "sandbox")
        for bad in ("NOTANID", "abc", "", None, "../x"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                syncstate.working_copy(sandbox, bad)
        with self.assertRaises(ValueError):
            syncstate.records_root("")
        self.assertIsNone(syncstate.working_copy_name(self.home))
        self.assertIsNone(syncstate.working_copy_name(os.path.join(sandbox, "etta-records", "Sam")))
        self.assertIsNone(syncstate.working_copy_name(os.path.join(sandbox, "elsewhere", "new")))
        self.assertIsNone(syncstate.working_copy_name(None))

    def test_open_with_the_records_folder_as_root_finds_every_learner(self):
        sandbox = os.path.join(self.tmp, "sandbox")
        first = store.init_home(syncstate.new_working_copy(sandbox), {}, {"name": "Ada"}, now=NOW)
        rec = syncids.record_id(first["created_at"])
        second_home = syncstate.working_copy(sandbox, syncids.record_id(clock.iso(later(5))))
        store.init_home(second_home, {}, {"name": "Ben"}, now=later(5))
        found = store.discover([syncstate.records_root(sandbox)])
        self.assertEqual(sorted(item["learner"] for item in found), ["Ada", "Ben"])
        self.assertNotEqual(rec, os.path.basename(second_home))


# --- link.json ---------------------------------------------------------------------------------------------

class LinkFile(FolderTest):

    def test_a_link_holds_what_section_4_lists(self):
        learner = self.learner()
        link = syncstate.make_link(SLUG, learner, "computer", now=NOW, call_limit={"documents": 10})
        self.assertEqual(set(link), {"app", "kind", "format", "slug", "rec", "learner", "device", "label",
                                     "linked_at", "call_limit"})
        self.assertEqual(link["rec"], syncids.record_id(learner["created_at"]))
        self.assertEqual(link["learner"], {"created_at": learner["created_at"], "name": "Sam"})
        self.assertRegex(link["device"], r"^d[a-z0-9]{9}$")
        self.assertEqual(link["linked_at"], "2026-12-21T10:00:00Z")
        self.assertEqual(link["call_limit"], {"documents": 10})
        self.assertNotEqual(syncstate.make_link(SLUG, learner, "computer")["device"], link["device"])

    def test_written_and_read_back(self):
        self.assertIsNone(syncstate.read_link(self.home))
        self.assertFalse(syncids.is_linked(self.home))
        link = self.link()
        self.assertTrue(syncids.is_linked(self.home))
        self.assertEqual(syncstate.read_link(self.home), link)
        with open(os.path.join(self.home, ".etta-sync", "link.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle), link)

    def test_a_learner_without_a_name_is_kept_with_empty_text(self):
        link = syncstate.make_link(SLUG, {"created_at": "2026-01-01T00:00:00Z", "name": None}, "phone chat")
        self.assertEqual(link["learner"]["name"], "")

    def test_bad_arguments_are_refused(self):
        learner = self.learner()
        for args in ((" ", learner, "computer"), ("a b", learner, "computer"), (SLUG, {"name": "Sam"}, "computer"),
                     (SLUG, {"created_at": "", "name": "Sam"}, "computer"), (SLUG, learner, ""),
                     (SLUG, learner, " computer"), (SLUG, "Sam", "computer"),
                     (SLUG, {"created_at": "x", "name": 3}, "computer")):
            with self.assertRaises(ValueError, msg=repr(args)):
                syncstate.make_link(*args)
        for limit in ({}, {"documents": 0}, {"bytes": -1}, {"documents": 1.5}, {"documents": True},
                      {"calls": 3}, [10]):
            with self.assertRaises(ValueError, msg=repr(limit)):
                syncstate.make_link(SLUG, learner, "computer", call_limit=limit)

    def test_only_an_etta_folder_is_linked(self):
        empty = os.path.join(self.tmp, "empty")
        os.makedirs(empty)
        with self.assertRaises(EttaError) as caught:
            syncstate.write_link(empty, syncstate.make_link(SLUG, self.learner(), "computer"))
        self.assertEqual(caught.exception.code, "E_NO_HOME")
        self.assertEqual(os.listdir(empty), [])

    def test_a_link_for_another_learner_is_refused(self):
        other = {"created_at": "2025-01-01T00:00:00Z", "name": "Kai"}
        with self.assertRaises(EttaError) as caught:
            syncstate.write_link(self.home, syncstate.make_link(SLUG, other, "computer"),
                                 state=store.load(self.home))
        self.assertEqual(caught.exception.code, "E_SYNC_WRONG_RECORD")
        self.assertFalse(syncids.is_linked(self.home))

    def test_a_folder_linked_to_one_record_is_not_silently_moved_to_another(self):
        first = self.link()
        other = syncstate.make_link(SLUG, {"created_at": "2025-01-01T00:00:00Z", "name": "Kai"}, "computer")
        with self.assertRaises(EttaError) as caught:
            syncstate.write_link(self.home, other)
        self.assertEqual(caught.exception.code, "E_SYNC_WRONG_RECORD")
        self.assertIn("sync unlink", caught.exception.fix)
        self.assertEqual(syncstate.read_link(self.home), first)
        again = syncstate.make_link(SLUG, self.learner(), "phone chat")
        self.assertEqual(syncstate.write_link(self.home, again)["label"], "phone chat")
        self.assertEqual(syncstate.write_link(self.home, other, replace=True)["rec"], other["rec"])

    def test_a_link_must_be_one_make_link_made(self):
        link = syncstate.make_link(SLUG, self.learner(), "computer")
        for change in ({"rec": "aaaaaaaaaa"}, {"kind": "sync-base"}, {"format": 2}, {"slug": ""}):
            broken = dict(link, **change)
            with self.assertRaises(ValueError, msg=repr(change)):
                syncstate.write_link(self.home, broken)
        with self.assertRaises(ValueError):
            syncstate.write_link(self.home, "link")

    def test_a_folder_that_is_not_linked_says_so(self):
        with self.assertRaises(EttaError) as caught:
            syncstate.require_link(self.home)
        self.assertEqual(caught.exception.code, "E_SYNC_NOT_LINKED")
        self.assertIn("Nothing was changed", caught.exception.fix)

    def test_a_damaged_link_is_named_with_what_to_do(self):
        self.link()
        path = os.path.join(self.home, ".etta-sync", "link.json")
        good = load_json(path)
        cases = [b"{not json", b"\xff\xfe", json.dumps([1]).encode(),
                 json.dumps(dict(good, kind="sync-base")).encode(),
                 json.dumps(dict(good, app="Other")).encode(),
                 json.dumps(dict(good, format="one")).encode(),
                 json.dumps(dict(good, rec="aaaaaaaaaa")).encode(),
                 json.dumps(dict(good, learner={"name": "Sam"})).encode(),
                 json.dumps(dict(good, slug=None)).encode(),
                 json.dumps(dict(good, device="")).encode(),
                 json.dumps(dict(good, call_limit={"documents": 0})).encode()]
        for data in cases:
            with open(path, "wb") as handle:
                handle.write(data)
            with self.assertRaises(EttaError, msg=data) as caught:
                syncstate.read_link(self.home)
            self.assertEqual(caught.exception.code, "E_BAD_FILE")
            self.assertIn("link to the shared record", caught.exception.message)
            self.assertIn("sync link", caught.exception.fix)

    def test_a_link_written_by_a_newer_etta_is_refused(self):
        self.link()
        path = os.path.join(self.home, ".etta-sync", "link.json")
        data = load_json(path)
        data["format"] = syncstate.STATE_FORMAT + 1
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        with self.assertRaises(EttaError) as caught:
            syncstate.read_link(self.home)
        self.assertEqual(caught.exception.code, "E_SYNC_NEWER_FORMAT")
        self.assertIn("Update the Etta skill", caught.exception.fix)

    def test_fields_a_later_version_adds_are_kept(self):
        self.link()
        path = os.path.join(self.home, ".etta-sync", "link.json")
        data = load_json(path)
        data["codec"] = "zlib"
        data["call_limit"] = {"documents": 3.0}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        read = syncstate.read_link(self.home)
        self.assertEqual(read["codec"], "zlib")
        self.assertEqual(read["call_limit"], {"documents": 3})
        self.assertEqual(syncstate.update_link(self.home, {"label": "laptop"})["codec"], "zlib")

    def test_the_label_and_a_learned_limit_change_but_not_the_identity(self):
        link = self.link()
        changed = syncstate.set_call_limit(self.home, {"documents": 5, "bytes": 300000})
        self.assertEqual(changed["call_limit"], {"documents": 5, "bytes": 300000})
        self.assertEqual(syncsteps.call_limit(changed["call_limit"]), {"documents": 5, "bytes": 300000})
        self.assertIsNone(syncstate.set_call_limit(self.home, None)["call_limit"])
        updated = syncstate.update_link(self.home, {"label": "laptop", "note": "kept", "gone": None})
        self.assertEqual((updated["label"], updated["note"]), ("laptop", "kept"))
        self.assertEqual(syncstate.update_link(self.home, {"note": None}).get("note"), None)
        for name in ("rec", "slug", "learner", "device", "kind", "format", "app", "linked_at"):
            with self.assertRaises(ValueError, msg=name):
                syncstate.update_link(self.home, {name: "x"})
        with self.assertRaises(ValueError):
            syncstate.update_link(self.home, {"label": ""})
        final = syncstate.read_link(self.home)
        self.assertEqual((final["rec"], final["device"], final["slug"]), (link["rec"], link["device"], link["slug"]))


# --- base.json -------------------------------------------------------------------------------------------

class BaseFile(FolderTest):

    def setUp(self):
        FolderTest.setUp(self)
        self.link()

    def test_nothing_saved_or_loaded_means_no_base(self):
        self.assertIsNone(syncstate.read_base(self.home))

    def test_the_head_its_version_and_how_are_kept(self):
        plan, _ = self.save()
        base = syncstate.read_base(self.home)
        self.assertEqual(base["head"], plan["head"])
        self.assertEqual((base["version"], base["how"], base["rec"]), (1, "saved", plan["head"]["rec"]))
        self.assertEqual(base["chain"], [{"gen": 1, "plan": plan["plan"], "version": 1, "how": "saved",
                                          "at": "2026-12-21T10:00:00Z"}])
        self.assertEqual(base["not_held"], [])

    def test_a_head_read_back_as_doubles_is_kept_with_whole_numbers(self):
        plan, _ = self.save()
        syncstate.write_base(self.home, doubles(plan["head"]), 2.0, syncstate.HOW_LOADED)
        base = syncstate.read_base(self.home)
        self.assertEqual(base["head"], plan["head"])
        self.assertIs(type(base["version"]), int)
        self.assertIs(type(base["head"]["gen"]), int)

    def test_the_folder_s_own_chain_runs_newest_first_and_is_cut(self):
        plans = []
        for number in range(C.HEAD_CHAIN_LENGTH + 3):
            self.write("charts/c%d.svg" % number, "<svg/>")
            plans.append(self.save(now=later(number))[0])
        chain = syncstate.read_base(self.home)["chain"]
        self.assertEqual(len(chain), C.HEAD_CHAIN_LENGTH)
        self.assertEqual([entry["plan"] for entry in chain], [plan["plan"] for plan in reversed(plans)][:len(chain)])
        self.assertEqual(chain[0]["version"], C.HEAD_CHAIN_LENGTH + 3)

    def test_the_same_head_written_twice_is_one_entry(self):
        plan, _ = self.save()
        syncstate.write_base(self.home, plan["head"], 1, syncstate.HOW_LOADED)
        chain = syncstate.read_base(self.home)["chain"]
        self.assertEqual(len(chain), 1)
        self.assertEqual(chain[0]["how"], "loaded")

    def test_keys_not_held_are_marked_carried_forward_and_dropped_with_their_part(self):
        self.write("lessons/algebra/notes.md", "notes")
        self.write("charts/forces.svg", "<svg/>")
        plan, _ = self.save()
        syncstate.write_base(self.home, plan["head"], 1, syncstate.HOW_LOADED, not_held=["lessons-algebra"])
        self.assertEqual(syncstate.read_base(self.home)["not_held"], ["lessons-algebra"])
        self.assertEqual(syncids.read_not_held(self.home), ["lessons-algebra"])
        self.write("charts/more.svg", "<svg/>")
        self.save()
        self.assertEqual(syncstate.read_base(self.home)["not_held"], ["lessons-algebra"], "a save keeps the mark")
        syncstate.set_not_held(self.home, ["charts", "lessons-algebra"])
        self.assertEqual(syncids.read_not_held(self.home), ["charts", "lessons-algebra"])
        os.remove(os.path.join(self.home, "charts", "forces.svg"))
        os.remove(os.path.join(self.home, "charts", "more.svg"))
        syncstate.set_not_held(self.home, ["lessons-algebra"])
        self.save()
        self.assertNotIn("charts", syncstate.read_base(self.home)["head"]["parts"])
        syncstate.set_not_held(self.home, [])
        self.assertEqual(syncids.read_not_held(self.home), [])

    def test_the_core_and_keys_the_head_lacks_are_never_marked(self):
        plan, _ = self.save()
        for keys in (["core"], ["charts"], "core", [3]):
            with self.assertRaises(ValueError, msg=repr(keys)):
                syncstate.write_base(self.home, plan["head"], 1, syncstate.HOW_LOADED, not_held=keys)
            with self.assertRaises(ValueError, msg=repr(keys)):
                syncstate.set_not_held(self.home, keys)

    def test_another_learner_s_head_is_refused_and_nothing_written(self):
        other = self.new_home("Other", later(60), "Kai")
        syncstate.write_link(other, syncstate.make_link(SLUG, self.learner(other), "computer"))
        foreign, _ = self.save(home=other)
        before = snapshot(self.home)
        with self.assertRaises(EttaError) as caught:
            syncstate.write_base(self.home, foreign["head"], 1, syncstate.HOW_LOADED)
        self.assertEqual(caught.exception.code, "E_SYNC_WRONG_RECORD")
        self.assertEqual(snapshot(self.home), before)

    def test_a_newer_or_damaged_head_is_refused(self):
        plan, _ = self.save()
        newer = dict(plan["head"], etta=C.PACKED_HEAD_FORMAT + 1)
        newer["checksum"] = syncids.head_checksum(newer)
        with self.assertRaises(EttaError) as caught:
            syncstate.write_base(self.home, newer, 2, syncstate.HOW_LOADED)
        self.assertEqual(caught.exception.code, "E_SYNC_NEWER_FORMAT")
        damaged = dict(plan["head"], seq=plan["head"]["seq"] + 1)
        with self.assertRaises(EttaError) as caught:
            syncstate.write_base(self.home, damaged, 2, syncstate.HOW_LOADED)
        self.assertEqual(caught.exception.code, "E_SYNC_DAMAGED")
        for version, how in ((0, "saved"), (1.5, "saved"), (None, "saved"), (2, "copied")):
            with self.assertRaises(ValueError, msg=(version, how)):
                syncstate.write_base(self.home, plan["head"], version, how)
        self.assertEqual(syncstate.read_base(self.home)["version"], 1)

    def test_a_base_needs_a_link(self):
        plan, _ = self.save()
        os.remove(os.path.join(self.home, ".etta-sync", "link.json"))
        with self.assertRaises(EttaError) as caught:
            syncstate.write_base(self.home, plan["head"], 2, syncstate.HOW_LOADED)
        self.assertEqual(caught.exception.code, "E_SYNC_NOT_LINKED")

    def test_a_damaged_base_is_named_or_treated_as_missing(self):
        plan, _ = self.save()
        path = os.path.join(self.home, ".etta-sync", "base.json")
        good = load_json(path)
        tampered_head = dict(good["head"], gen=good["head"]["gen"] + 1)
        cases = [b"", b"{", json.dumps(dict(good, kind="sync-link")).encode(),
                 json.dumps(dict(good, head=tampered_head)).encode(),
                 json.dumps(dict(good, rec="aaaaaaaaaa")).encode(),
                 json.dumps(dict(good, version=0)).encode(),
                 json.dumps(dict(good, how="guessed")).encode(),
                 json.dumps(dict(good, chain="none")).encode(),
                 json.dumps(dict(good, chain=[{"gen": 1}])).encode(),
                 json.dumps(dict(good, not_held=["not a key"])).encode()]
        for data in cases:
            with open(path, "wb") as handle:
                handle.write(data)
            with self.assertRaises(EttaError, msg=data[:60]) as caught:
                syncstate.read_base(self.home)
            self.assertEqual(caught.exception.code, "E_BAD_FILE")
            self.assertIn("sync next --start", caught.exception.fix)
            self.assertIsNone(syncstate.read_base(self.home, damaged_as_missing=True))
        newer = dict(good, format=syncstate.STATE_FORMAT + 1)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(newer, handle)
        for missing in (False, True):
            with self.assertRaises(EttaError) as caught:
                syncstate.read_base(self.home, damaged_as_missing=missing)
            self.assertEqual(caught.exception.code, "E_SYNC_NEWER_FORMAT")


# --- index.json and the scan -------------------------------------------------------------------------------

class IndexFile(FolderTest):

    def setUp(self):
        FolderTest.setUp(self)
        self.link()

    def test_the_index_follows_the_base(self):
        with self.assertRaises(ValueError):
            syncstate.update_index(self.home, {}, whole=True)
        plan, _ = self.save()
        index = syncstate.read_index(self.home)
        self.assertEqual((index["rec"], index["gen"], index["plan"]), (plan["rec"], 1, plan["plan"]))
        walk = partkeys.carried_files(self.home)["parts"]
        self.assertEqual(sorted(index["files"]), sorted(item["path"] for items in walk.values() for item in items))
        for items in walk.values():
            for item in items:
                entry = index["files"][item["path"]]
                with open(os.path.join(self.home, item["path"]), "rb") as handle:
                    self.assertEqual(entry["sha256"], hashlib.sha256(handle.read()).hexdigest())
                self.assertEqual((entry["size"], entry["mtime_ns"]), (item["size"], str(item["mtime_ns"])))

    def test_each_key_s_entries_are_replaced_whole_and_gone_keys_dropped(self):
        self.write("charts/a.svg", "<svg>a</svg>", TIME)
        self.write("charts/b.svg", "<svg>b</svg>", TIME)
        self.write("lessons/algebra/n.md", "n", TIME)
        self.save()
        sha = hashlib.sha256(b"<svg>c</svg>").hexdigest()
        index = syncstate.update_index(self.home, {"charts": [{"path": "charts/c.svg", "size": 12,
                                                               "mtime_ns": TIME, "sha256": sha}]},
                                       gone=["lessons-algebra"])
        paths = sorted(index["files"])
        self.assertIn("charts/c.svg", paths)
        self.assertNotIn("charts/a.svg", paths)
        self.assertNotIn("lessons/algebra/n.md", paths)
        self.assertIn("state.json", paths, "keys not named keep their entries")
        self.assertEqual(index["files"]["charts/c.svg"], {"size": 12, "mtime_ns": str(TIME), "sha256": sha})
        whole = syncstate.update_index(self.home, {"charts": [{"path": "charts/c.svg", "size": 12,
                                                               "mtime_ns": str(TIME), "sha256": sha}]}, whole=True)
        self.assertEqual(sorted(whole["files"]), ["charts/c.svg"])

    def test_bad_entries_are_refused(self):
        self.save()
        sha = "0" * 64
        bad = [{"charts": [{"path": "lessons/algebra/n.md", "size": 1, "mtime_ns": 1, "sha256": sha}]},
               {"charts": [{"path": "charts/a.svg", "size": -1, "mtime_ns": 1, "sha256": sha}]},
               {"charts": [{"path": "charts/a.svg", "size": 1, "mtime_ns": 1.5, "sha256": sha}]},
               {"charts": [{"path": "charts/a.svg", "size": 1, "mtime_ns": 1, "sha256": "ABC"}]},
               {"charts": ["charts/a.svg"]},
               {"loose": []}, {"not a key": []}]
        for files in bad:
            with self.assertRaises(ValueError, msg=repr(files)):
                syncstate.update_index(self.home, files)
        with self.assertRaises(ValueError):
            syncstate.update_index(self.home, {"charts": []}, gone=["charts"])
        with self.assertRaises(ValueError):
            syncstate.update_index(self.home, [])

    def test_a_damaged_index_is_named_or_treated_as_missing(self):
        self.save()
        path = os.path.join(self.home, ".etta-sync", "index.json")
        good = load_json(path)
        for data in (b"[", json.dumps(dict(good, files=[])).encode(), json.dumps(dict(good, gen="x")).encode(),
                     json.dumps(dict(good, files={"state.json": {"size": 1}})).encode()):
            with open(path, "wb") as handle:
                handle.write(data)
            with self.assertRaises(EttaError) as caught:
                syncstate.read_index(self.home)
            self.assertEqual(caught.exception.code, "E_BAD_FILE")
            self.assertIsNone(syncstate.read_index(self.home, damaged_as_missing=True))

    def test_entries_for_paths_never_carried_are_dropped_on_reading(self):
        self.save()
        path = os.path.join(self.home, ".etta-sync", "index.json")
        data = load_json(path)
        data["files"]["backups/state-2026-12-20.json"] = {"size": 1, "mtime_ns": "1", "sha256": "0" * 64}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        self.assertNotIn("backups/state-2026-12-20.json", syncstate.read_index(self.home)["files"])


class Scan(FolderTest):

    def setUp(self):
        FolderTest.setUp(self)
        self.link()

    def test_before_the_first_save_every_key_is_changed_and_every_file_hashed(self):
        self.write("charts/forces.svg", "<svg/>")
        found = syncstate.scan(self.home)
        walk = partkeys.carried_files(self.home)["parts"]
        self.assertEqual(found["changed"], sorted(walk))
        self.assertEqual(found["gone"], [])
        self.assertFalse(found["trusted"])
        self.assertIn("not yet saved", found["why_not"])
        self.assertEqual(found["hashed"], sum(len(items) for items in walk.values()))
        self.assertTrue(found["unsaved"])

    def test_files_are_grouped_by_part_key_with_their_hashes(self):
        self.write("charts/forces.svg", "<svg/>", TIME)
        self.write("quizzes/2026-12/q-20261216-101500-alg_001.json", "{}", TIME)
        self.write("quizzes/2026-12/q-20261216-101500-alg_001.md", "# Quiz", TIME)
        self.write("charts/q-20261216-101500-alg_001.svg", "<svg/>", TIME)
        self.write("projects/bridge/plan.md", "plan", TIME)
        self.write("backups/state-2026-12-20.json", "{}", TIME)
        self.write("exports/etta-export-2026-12-20.zip", "zip", TIME)
        found = syncstate.scan(self.home)
        walk = partkeys.carried_files(self.home)["parts"]
        self.assertEqual(sorted(found["parts"]), sorted(walk))
        for key, items in walk.items():
            self.assertEqual([item["path"] for item in found["parts"][key]], [item["path"] for item in items])
            for item in found["parts"][key]:
                self.assertEqual(partkeys.part_key(item["path"]), key)
                with open(os.path.join(self.home, item["path"]), "rb") as handle:
                    self.assertEqual(item["sha256"], hashlib.sha256(handle.read()).hexdigest())
                self.assertIsInstance(item["mtime_ns"], str)
        self.assertEqual([item["path"] for item in found["parts"]["report-2026-12-3"]],
                         ["charts/q-20261216-101500-alg_001.svg", "quizzes/2026-12/q-20261216-101500-alg_001.md"])
        every = [item["path"] for items in found["parts"].values() for item in items]
        self.assertFalse([path for path in every if path.startswith(("backups/", "exports/", ".etta-sync/"))])

    def test_after_a_save_nothing_is_changed_and_nothing_hashed(self):
        self.write("charts/forces.svg", "<svg/>")
        self.save()
        found = syncstate.scan(self.home)
        self.assertEqual((found["changed"], found["gone"], found["unsaved"]), ([], [], False))
        self.assertTrue(found["trusted"])
        self.assertIsNone(found["why_not"])
        self.assertEqual((found["hashed"], found["hashed_bytes"]), (0, 0))

    def test_only_files_whose_size_or_time_changed_are_hashed(self):
        self.write("charts/a.svg", "<svg>aaaa</svg>", TIME)
        self.write("charts/b.svg", "<svg>bbbb</svg>", TIME)
        self.save()
        # The same size and time: taken from the index, not read. A wrong hash planted in the
        # index shows the file was not hashed again.
        path = os.path.join(self.home, ".etta-sync", "index.json")
        data = load_json(path)
        data["files"]["charts/a.svg"]["sha256"] = "f" * 64
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        self.write("charts/b.svg", "<svg>BBBB</svg>", TIME + 1)
        found = syncstate.scan(self.home)
        shas = {item["path"]: item["sha256"] for item in found["parts"]["charts"]}
        self.assertEqual(shas["charts/a.svg"], "f" * 64)
        self.assertEqual(shas["charts/b.svg"], hashlib.sha256(b"<svg>BBBB</svg>").hexdigest())
        self.assertEqual((found["hashed"], found["hashed_bytes"]), (1, 15))
        self.assertEqual(found["files"]["changed"], ["charts/b.svg"])

    def test_a_file_of_the_same_size_with_a_new_time_is_hashed_again(self):
        self.write("charts/a.svg", "<svg>aaaa</svg>", TIME)
        self.save()
        self.write("charts/a.svg", "<svg>zzzz</svg>", TIME + 1000)
        found = syncstate.scan(self.home)
        self.assertEqual(found["files"]["changed"], ["charts/a.svg"])
        self.assertEqual(found["changed"], ["charts"])

    def test_new_changed_touched_and_removed_files(self):
        for name in ("a", "b", "c", "d"):
            self.write("charts/%s.svg" % name, "<svg>%s</svg>" % name, TIME)
        self.write("lessons/algebra/n.md", "notes", TIME)
        self.write("lessons/geometry/n.md", "notes", TIME)
        self.save()
        self.write("charts/a.svg", "<svg>A!</svg>", TIME + 5)                     # changed
        self.write("charts/b.svg", "<svg>b</svg>", TIME + 5)                      # touched: same bytes
        os.remove(os.path.join(self.home, "charts", "c.svg"))                    # removed
        self.write("charts/e.svg", "<svg>e</svg>", TIME)                          # new
        self.write("lessons/physics/n.md", "notes", TIME)                         # a new key
        os.remove(os.path.join(self.home, "lessons", "geometry", "n.md"))       # a key gone
        found = syncstate.scan(self.home)
        self.assertEqual(found["files"], {"new": ["charts/e.svg", "lessons/physics/n.md"],
                                          "changed": ["charts/a.svg"], "touched": ["charts/b.svg"],
                                          "removed": ["charts/c.svg", "lessons/geometry/n.md"]})
        self.assertEqual(found["changed"], ["charts", "lessons-physics"])
        self.assertEqual(found["gone"], ["lessons-geometry"])
        self.assertTrue(found["unsaved"])
        self.save()
        self.assertFalse(syncstate.scan(self.home)["unsaved"])
        self.assertNotIn("lessons-geometry", syncstate.read_base(self.home)["head"]["parts"])

    def test_a_save_after_a_recorded_change_carries_only_the_core_and_the_week(self):
        self.save()
        state = store.load(self.home)
        store.commit(self.home, state, "note", {"text": "likes vectors"}, now=later(3))
        found = syncstate.scan(self.home)
        self.assertEqual(found["changed"], ["core", "log-2026-12-3"])

    def test_keys_not_held_are_never_changed_or_gone(self):
        self.write("lessons/algebra/n.md", "notes", TIME)
        self.write("charts/a.svg", "<svg/>", TIME)
        plan, _ = self.save()
        syncstate.set_not_held(self.home, ["lessons-algebra", "charts"])
        self.write("lessons/algebra/n.md", "other notes", TIME + 1)
        os.remove(os.path.join(self.home, "charts", "a.svg"))
        found = syncstate.scan(self.home)
        self.assertEqual((found["changed"], found["gone"]), ([], []))
        self.assertEqual(found["not_held"], ["charts", "lessons-algebra"])
        self.assertIn("lessons-algebra", found["parts"], "the files are still listed, for a repair")

    def test_files_kept_on_this_device_only_are_reported(self):
        self.write("photo.raw", b"x" * (C.OTHER_FILE_MAX_BYTES + 1))
        self.write("projects/bridge/video.mov", b"y" * (C.PROJECT_FILE_MAX_BYTES + 1))
        self.write("projects/bridge/plan.md", "plan")
        found = syncstate.scan(self.home)
        self.assertEqual(sorted(item["path"] for item in found["left_out"]),
                         ["photo.raw", "projects/bridge/video.mov"])
        self.assertEqual(found["left_out"], partkeys.carried_files(self.home)["left_out"])
        every = [item["path"] for items in found["parts"].values() for item in items]
        self.assertNotIn("photo.raw", every)
        self.assertIn("projects/bridge/plan.md", every)

    def test_the_learner_is_told_once_about_each_file_kept_here(self):
        self.write("photo.raw", b"x" * (C.OTHER_FILE_MAX_BYTES + 1))
        first = syncstate.left_out_to_tell(self.home, syncstate.scan(self.home)["left_out"])
        self.assertEqual([item["path"] for item in first], ["photo.raw"])
        self.assertEqual(syncstate.left_out_to_tell(self.home, syncstate.scan(self.home)["left_out"]), [])
        self.write("film.raw", b"y" * (C.OTHER_FILE_MAX_BYTES + 1))
        peek = syncstate.left_out_to_tell(self.home, syncstate.scan(self.home)["left_out"], mark=False)
        self.assertEqual([item["path"] for item in peek], ["film.raw"])
        self.assertEqual([item["path"] for item in syncstate.left_out_to_tell(
            self.home, syncstate.scan(self.home)["left_out"])], ["film.raw"])
        os.remove(os.path.join(self.home, "photo.raw"))
        self.assertEqual(syncstate.left_out_to_tell(self.home, syncstate.scan(self.home)["left_out"]), [])
        self.assertEqual(syncstate.read_link(self.home)["told_left_out"], ["film.raw"])
        self.write("photo.raw", b"x" * (C.OTHER_FILE_MAX_BYTES + 1))
        again = syncstate.left_out_to_tell(self.home, syncstate.scan(self.home)["left_out"])
        self.assertEqual([item["path"] for item in again], ["photo.raw"], "kept back again: told again")
        os.remove(os.path.join(self.home, "photo.raw"))
        os.remove(os.path.join(self.home, "film.raw"))
        self.assertEqual(syncstate.left_out_to_tell(self.home, []), [])
        self.assertNotIn("told_left_out", syncstate.read_link(self.home))
        with self.assertRaises(ValueError):
            syncstate.left_out_to_tell(self.home, ["photo.raw"])

    def test_a_file_growing_past_the_limit_leaves_its_part(self):
        self.write("projects/bridge/plan.md", "plan", TIME)
        self.write("projects/bridge/photo.jpg", b"p" * 100, TIME)
        self.save()
        self.write("projects/bridge/photo.jpg", b"p" * (C.PROJECT_FILE_MAX_BYTES + 1), TIME + 1)
        found = syncstate.scan(self.home)
        self.assertEqual(found["files"]["removed"], ["projects/bridge/photo.jpg"])
        self.assertEqual(found["changed"], ["project-bridge"])
        self.assertEqual([item["path"] for item in found["left_out"]], ["projects/bridge/photo.jpg"])

    def test_an_index_of_an_earlier_base_is_not_trusted(self):
        self.write("charts/a.svg", "<svg/>", TIME)
        self.save()
        stale = syncstate.read_index(self.home)
        self.write("charts/b.svg", "<svg/>", TIME)
        self.save()
        # A save confirmed in base.json whose index.json was not yet written: the index is behind.
        found = syncstate.scan(self.home, index=stale)
        self.assertFalse(found["trusted"])
        self.assertIn("earlier", found["why_not"])
        self.assertEqual(found["changed"], sorted(partkeys.carried_files(self.home)["parts"]))
        self.assertEqual(found["files"], {"new": [], "changed": [], "touched": [], "removed": []})
        self.assertEqual(found["hashed"], 1, "the stale index still spares hashing files it describes")

    def test_a_key_the_head_lacks_is_saved_even_when_the_index_lists_its_files(self):
        # Another device's save dropped the charts; this folder still holds them, and its index
        # still lists them (say a load recorded the new head without dropping their entries).
        self.write("charts/a.svg", "<svg/>", TIME)
        self.save()
        entries = [item for item in syncstate.scan(self.home)["parts"]["charts"]]
        kept = os.path.join(self.tmp, "a.svg")
        shutil.move(os.path.join(self.home, "charts", "a.svg"), kept)
        self.save()
        self.assertNotIn("charts", syncstate.read_base(self.home)["head"]["parts"])
        shutil.move(kept, os.path.join(self.home, "charts", "a.svg"))
        syncstate.update_index(self.home, {"charts": entries})
        found = syncstate.scan(self.home)
        self.assertTrue(found["trusted"])
        self.assertEqual(found["files"]["new"], [])
        self.assertEqual(found["changed"], ["charts"])

    def test_a_damaged_or_missing_index_means_every_key_is_changed(self):
        self.write("charts/a.svg", "<svg/>")
        self.save()
        with open(os.path.join(self.home, ".etta-sync", "index.json"), "w") as handle:
            handle.write("{")
        found = syncstate.scan(self.home)
        self.assertFalse(found["trusted"])
        self.assertEqual(found["changed"], sorted(found["parts"]))
        os.remove(os.path.join(self.home, ".etta-sync", "index.json"))
        self.assertEqual(syncstate.scan(self.home)["changed"], sorted(found["parts"]))

    def test_saving_every_changed_key_again_writes_nothing_new(self):
        # An untrusted index makes every key "changed"; the pack then leaves out the parts whose
        # stream matches the base head's, so nothing that did not change is written.
        self.write("charts/a.svg", "<svg/>", TIME)
        self.save()
        os.remove(os.path.join(self.home, ".etta-sync", "index.json"))
        plan, found = self.save()
        self.assertEqual(found["changed"], sorted(found["parts"]))
        self.assertEqual(plan["slots"], [])
        self.assertTrue(syncstate.scan(self.home)["trusted"])
        self.assertFalse(syncstate.scan(self.home)["unsaved"])

    def test_a_head_with_a_loose_part_is_folded_in(self):
        plan, _ = self.save()
        head = plan["head"]
        parts = dict(head["parts"])
        parts["loose"] = {"pid": syncids.new_part_id("loose", "b" * 64), "sha": "b" * 64, "bytes": 10, "files": 1,
                          "slots": [[syncids.new_slot_id(), 1]]}
        loose_head = syncpack.make_head(head["rec"], head["learner"], head["gen"] + 1, syncpack.new_plan_id(),
                                        "dother0000", clock.iso(later(1)), head["seq"], head["tip"], parts,
                                        chain=head["chain"])
        syncstate.write_base(self.home, loose_head, 2, syncstate.HOW_LOADED)
        syncstate.update_index(self.home, {})       # the index describes this head: only the loose part differs
        self.assertEqual(syncstate.read_index(self.home)["plan"], loose_head["plan"])
        found = syncstate.scan(self.home)
        self.assertFalse(found["trusted"])
        self.assertEqual(found["changed"], sorted(found["parts"]))
        self.assertEqual(found["gone"], ["loose"])

    def test_a_file_that_vanishes_during_the_scan_is_not_there(self):
        real = partkeys.carried_files

        def with_a_ghost(home):
            walk = real(home)
            walk["parts"].setdefault("charts", []).append({"path": "charts/ghost.svg", "size": 3, "mtime_ns": 1})
            return walk
        with mock.patch.object(partkeys, "carried_files", side_effect=with_a_ghost):
            found = syncstate.scan(self.home)
        self.assertNotIn("charts", found["parts"])
        self.assertNotIn("charts", found["changed"])

    def test_a_file_that_cannot_be_read_is_named(self):
        self.write("charts/a.svg", "<svg/>")
        real_open = open

        def refusing(path, *args, **kwargs):
            if str(path).endswith("a.svg"):
                raise PermissionError(13, "Permission denied")
            return real_open(path, *args, **kwargs)
        with mock.patch("builtins.open", side_effect=refusing):
            with self.assertRaises(EttaError) as caught:
                syncstate.scan(self.home)
        self.assertEqual(caught.exception.code, "E_BAD_FILE")
        self.assertIn("charts/a.svg", caught.exception.message)

    def test_the_scan_writes_nothing(self):
        self.write("charts/a.svg", "<svg/>")
        self.save()
        self.write("charts/a.svg", "<svg>changed</svg>")
        before = snapshot(self.home)
        syncstate.scan(self.home)
        self.assertEqual(snapshot(self.home), before)

    def test_a_folder_loaded_from_another_finds_nothing_to_save(self):
        # Another device's folder is copied in byte for byte, with its times, as a load applies
        # it; the index then comes from the stream index of what was loaded.
        self.write("charts/a.svg", "<svg/>", TIME)
        self.write("lessons/algebra/n.md", "notes", TIME)
        plan, found = self.save()
        copy = os.path.join(self.tmp, "copy")
        os.makedirs(copy)
        streams = {}
        for key, items in found["parts"].items():
            streams[key] = syncpack.pack_folder_part(self.home, key, items)
            for entry in streams[key]["index"]:
                with open(os.path.join(self.home, entry["path"]), "rb") as handle:
                    store.write_raw(copy, entry["path"], handle.read(), entry["mtime_ns"])
        syncstate.write_link(copy, dict(syncstate.read_link(self.home), device="dcopy00000", label="phone chat"))
        syncstate.write_base(copy, plan["head"], 1, syncstate.HOW_LOADED)
        syncstate.update_index(copy, {key: stream["index"] for key, stream in streams.items()}, whole=True)
        again = syncstate.scan(copy)
        self.assertTrue(again["trusted"])
        self.assertEqual((again["changed"], again["gone"], again["hashed"]), ([], [], 0))


# --- step.json ---------------------------------------------------------------------------------------------

class StepFile(FolderTest):

    def test_written_and_read_back(self):
        self.assertIsNone(syncstate.read_step(self.home))
        printed = syncsteps.say_step("Loading your record.")
        step = syncstate.write_step(self.home, printed, surface="chat", began="2026-12-21T09:58:00Z",
                                    data={"round": 1}, now=NOW)
        self.assertEqual(syncstate.read_step(self.home), step)
        self.assertEqual((step["waits_for"], step["surface"], step["began"], step["at"], step["data"]),
                         ("next", "chat", "2026-12-21T09:58:00Z", "2026-12-21T10:00:00Z", {"round": 1}))
        self.assertEqual(step["printed"], printed)

    def test_what_each_step_waits_for(self):
        for printed, waits in (({"step": "read"}, "saved"), ({"step": "write"}, "wrote"), ({"step": "wait"}, "next"),
                               ({"step": "say"}, "next"), ({"step": "ready"}, "nothing")):
            self.assertEqual(syncstate.write_step(self.home, printed)["waits_for"], waits)
        self.assertEqual(syncstate.write_step(self.home, {"step": "write"}, waits_for="next")["waits_for"], "next")

    def test_a_step_needs_no_link(self):
        self.assertFalse(syncids.is_linked(self.home))
        syncstate.write_step(self.home, {"step": "ready"})
        self.assertFalse(syncids.is_linked(self.home))

    def test_bad_steps_are_refused(self):
        for kwargs in ({"printed": {"step": "jump"}}, {"printed": "ready"}, {"printed": {"step": "ready"}, "surface": "x"},
                       {"printed": {"step": "ready"}, "waits_for": "later"},
                       {"printed": {"step": "ready"}, "began": 5}, {"printed": {"step": "ready"}, "data": [1]}):
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                syncstate.write_step(self.home, **kwargs)
        self.assertIsNone(syncstate.read_step(self.home))

    def test_a_damaged_step_is_named_or_treated_as_missing(self):
        syncstate.write_step(self.home, {"step": "ready"})
        path = os.path.join(self.home, ".etta-sync", "step.json")
        good = load_json(path)
        for data in (b"nope", json.dumps(dict(good, printed=None)).encode(),
                     json.dumps(dict(good, waits_for="later")).encode(),
                     json.dumps(dict(good, surface="desk")).encode(), json.dumps(dict(good, data=[])).encode()):
            with open(path, "wb") as handle:
                handle.write(data)
            with self.assertRaises(EttaError) as caught:
                syncstate.read_step(self.home)
            self.assertEqual(caught.exception.code, "E_BAD_FILE")
            self.assertIn("sync next --check", caught.exception.fix)
            self.assertIsNone(syncstate.read_step(self.home, damaged_as_missing=True))

    def test_cleared(self):
        syncstate.write_step(self.home, {"step": "ready"})
        self.assertEqual(syncstate.clear_step(self.home), [".etta-sync/step.json"])
        self.assertEqual(syncstate.clear_step(self.home), [])
        self.assertIsNone(syncstate.read_step(self.home))


# --- out/: the pending save --------------------------------------------------------------------------------

class PendingSave(FolderTest):

    def setUp(self):
        FolderTest.setUp(self)
        self.link()

    def test_documents_are_written_into_out(self):
        path = syncstate.write_out_file(self.home, "head.json", '{"etta": 1}')
        self.assertEqual(path, syncstate.out_file(self.home, "head.json"))
        self.assertTrue(os.path.isabs(path))
        with open(path, "rb") as handle:
            self.assertEqual(handle.read(), b'{"etta": 1}')
        syncstate.write_out_file(self.home, "s0123456789.json", b"\x00\x01")
        with open(syncstate.out_file(self.home, "s0123456789.json"), "rb") as handle:
            self.assertEqual(handle.read(), b"\x00\x01")
        for name, content in (("plan.json", "{}"), ("../link.json", "{}"), ("x.json", 3)):
            with self.assertRaises(ValueError, msg=name):
                syncstate.write_out_file(self.home, name, content)

    def test_no_plan_means_no_outcome(self):
        self.assertIsNone(syncstate.read_plan(self.home))
        self.assertIsNone(syncstate.plan_outcome(self.home))

    def test_a_written_plan_has_an_unknown_outcome(self):
        plan = syncstate.write_plan(self.home, {"plan": "pabc", "outcome": "refused", "calls": [["etta/x"]]})
        self.assertEqual(plan["outcome"], "unknown")
        self.assertEqual(syncstate.read_plan(self.home), plan)
        self.assertEqual(syncstate.plan_outcome(self.home), "unknown")
        for bad in ({}, {"plan": ""}, "pabc"):
            with self.assertRaises(ValueError):
                syncstate.write_plan(self.home, bad)

    def test_a_definite_refusal_is_recorded(self):
        syncstate.write_plan(self.home, {"plan": "pabc"})
        plan = syncstate.mark_plan_refused(self.home, "version conflict on etta/x/p/head", now=NOW)
        self.assertEqual((plan["outcome"], plan["refused_at"], plan["refused_because"]),
                         ("refused", "2026-12-21T10:00:00Z", "version conflict on etta/x/p/head"))
        self.assertEqual(syncstate.plan_outcome(self.home), "refused")
        with self.assertRaises(ValueError):
            syncstate.mark_plan_refused(self.home, "")
        syncstate.clear_out(self.home)
        with self.assertRaises(ValueError):
            syncstate.mark_plan_refused(self.home, "no plan")

    def test_a_plan_the_base_holds_is_confirmed(self):
        plan, _ = self.save()
        syncstate.write_plan(self.home, {"plan": plan["plan"]})
        self.assertEqual(syncstate.plan_outcome(self.home), "confirmed", "the base head is its head")
        self.write("charts/a.svg", "<svg/>")
        self.save()
        syncstate.write_plan(self.home, {"plan": plan["plan"]})
        self.assertEqual(syncstate.plan_outcome(self.home), "confirmed", "the base head's chain names it")
        base = syncstate.read_base(self.home)
        self.assertEqual(syncstate.plan_outcome(self.home, base=None), "unknown")
        landed_elsewhere = dict(base, head=dict(base["head"], chain=[]))
        self.assertEqual(syncstate.plan_outcome(self.home, base=landed_elsewhere), "confirmed",
                         "this folder's own chain names it")
        loaded_later = dict(base, chain=[])
        self.assertEqual(syncstate.plan_outcome(self.home, base=loaded_later), "confirmed",
                         "the store's chain names it, though this folder only loaded the heads after it")
        neither = dict(base, chain=[], head=dict(base["head"], chain=[]))
        self.assertEqual(syncstate.plan_outcome(self.home, base=neither), "unknown")

    def test_a_damaged_plan_has_an_unknown_outcome(self):
        for data in (b"{", json.dumps({"calls": []}).encode(), json.dumps({"plan": "p", "outcome": "won"}).encode()):
            with open(syncstate.plan_file(self.home) if os.path.isdir(syncstate.out_dir(self.home))
                      else self._made(syncstate.plan_file(self.home)), "wb") as handle:
                handle.write(data)
            self.assertEqual(syncstate.plan_outcome(self.home), "unknown")
            self.assertIsNone(syncstate.read_plan(self.home, damaged_as_missing=True))
            with self.assertRaises(EttaError) as caught:
                syncstate.read_plan(self.home)
            self.assertEqual(caught.exception.code, "E_BAD_FILE")

    def _made(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        return path

    def test_clearing_out_keeps_the_record_page(self):
        syncstate.write_plan(self.home, {"plan": "pabc"})
        syncstate.write_out_file(self.home, "head.json", "{}")
        syncstate.write_out_file(self.home, "record-page.html", "<p>Etta learner record</p>")
        os.makedirs(os.path.join(syncstate.out_dir(self.home), "leftover"))
        removed = syncstate.clear_out(self.home)
        self.assertEqual(sorted(removed), [".etta-sync/out/head.json", ".etta-sync/out/leftover/",
                                           ".etta-sync/out/plan.json"])
        self.assertEqual(os.listdir(syncstate.out_dir(self.home)), ["record-page.html"])
        self.assertEqual(syncstate.clear_out(self.home, keep_page=False), [".etta-sync/out/record-page.html"])
        self.assertEqual(syncstate.clear_out(self.home), [])

    def test_clearing_out_never_follows_a_link_out_of_the_folder(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "keep.txt"), "w") as handle:
            handle.write("keep")
        os.symlink(outside, syncstate.out_dir(self.home))
        with self.assertRaises(EttaError) as caught:
            syncstate.clear_out(self.home)
        self.assertEqual(caught.exception.code, "E_BAD_PATH")
        self.assertEqual(os.listdir(outside), ["keep.txt"])


# --- incoming/ and the half-applied load ---------------------------------------------------------------------

class HalfAppliedLoad(FolderTest):

    def setUp(self):
        FolderTest.setUp(self)
        self.link()

    def test_a_load_is_half_applied_from_its_start_until_its_end(self):
        self.assertIsNone(syncstate.apply_pending(self.home))
        marker = syncstate.begin_apply(self.home, {"write": ["charts/a.svg"], "remove": [], "version": 3}, now=NOW)
        self.assertEqual(syncstate.apply_pending(self.home), marker)
        self.assertEqual(marker["started_at"], "2026-12-21T10:00:00Z")
        self.assertEqual(marker["details"]["version"], 3)
        self.assertEqual(syncstate.end_apply(self.home), [".etta-sync/apply.json"])
        self.assertIsNone(syncstate.apply_pending(self.home))
        self.assertEqual(syncstate.end_apply(self.home), [])
        with self.assertRaises(ValueError):
            syncstate.begin_apply(self.home, ["charts/a.svg"])

    def test_a_damaged_marker_still_means_half_applied(self):
        path = os.path.join(self.home, ".etta-sync", "apply.json")
        for data in (b"{", json.dumps({"kind": "sync-apply"}).encode()):
            with open(path, "wb") as handle:
                handle.write(data)
            pending = syncstate.apply_pending(self.home)
            self.assertIsNotNone(pending)
            self.assertIn("damaged", pending)
        marker = syncstate.begin_apply(self.home, {})
        marker["format"] = syncstate.STATE_FORMAT + 1
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(marker, handle)
        with self.assertRaises(EttaError) as caught:
            syncstate.apply_pending(self.home)
        self.assertEqual(caught.exception.code, "E_SYNC_NEWER_FORMAT")

    def test_incoming_is_kept_while_a_load_is_half_applied(self):
        store.write_raw(syncstate.incoming_dir(self.home), "charts/a.svg", b"<svg/>", TIME)
        syncstate.begin_apply(self.home, {"write": ["charts/a.svg"]})
        with self.assertRaises(EttaError) as caught:
            syncstate.clear_incoming(self.home)
        self.assertEqual(caught.exception.code, "E_SYNC_LOAD_UNFINISHED")
        self.assertTrue(os.path.isfile(os.path.join(syncstate.incoming_dir(self.home), "charts", "a.svg")))
        syncstate.end_apply(self.home)
        self.assertTrue(syncstate.clear_incoming(self.home))
        self.assertFalse(os.path.exists(syncstate.incoming_dir(self.home)))
        self.assertFalse(syncstate.clear_incoming(self.home))

    def test_removing_the_sync_state_leaves_the_learner_s_files(self):
        self.save()
        syncstate.write_step(self.home, {"step": "ready"})
        store.write_raw(syncstate.incoming_dir(self.home), "charts/a.svg", b"<svg/>", TIME)
        learner_files = {path: value for path, value in snapshot(self.home).items()
                         if not path.startswith(".etta-sync/")}
        self.assertTrue(syncstate.remove_sync_state(self.home))
        self.assertFalse(os.path.exists(syncstate.sync_dir(self.home)))
        self.assertEqual(snapshot(self.home), learner_files)
        self.assertFalse(syncids.is_linked(self.home))
        self.assertFalse(syncstate.remove_sync_state(self.home))


# --- the checks before every save ------------------------------------------------------------------------------

class ChecksBeforeSave(FolderTest):

    def setUp(self):
        FolderTest.setUp(self)
        self.link()

    def codes(self, **kwargs):
        return [problem.code for problem in syncstate.save_problems(self.home, **kwargs)]

    def test_a_folder_in_step_may_save(self):
        self.assertEqual(self.codes(), [])
        plan, _ = self.save()
        paths = [path for call in plan["calls"] for path in call]
        self.assertEqual(self.codes(paths=paths), [])
        found = syncstate.check_before_save(self.home, state=store.load(self.home), paths=paths)
        self.assertEqual(found["link"], syncstate.read_link(self.home))
        self.assertEqual(found["base"]["head"], plan["head"])

    def test_a_folder_that_is_not_linked_cannot_save(self):
        os.remove(os.path.join(self.home, ".etta-sync", "link.json"))
        self.assertEqual(self.codes(), ["E_SYNC_NOT_LINKED"])

    def test_paths_outside_this_record_are_refused(self):
        rec = syncstate.read_link(self.home)["rec"]
        other = syncids.record_id("2025-01-01T00:00:00Z")
        self.assertEqual(self.codes(paths=[syncids.entry_path(rec), syncids.head_path(rec),
                                           syncids.slot_path(rec, "s012345678")]), [])
        for path in (syncids.head_path(other), "etta/%s" % other, "etta/%sx/p/head" % rec, "elsewhere/p/head",
                     "etta/%s/q/head" % rec):
            problems = syncstate.save_problems(self.home, paths=[syncids.head_path(rec), path])
            self.assertEqual([problem.code for problem in problems], ["E_SYNC_WRONG_RECORD"], path)
            self.assertIn(path, problems[0].message)
        with self.assertRaises(ValueError):
            syncstate.save_problems(self.home, paths=syncids.head_path(rec))

    def test_a_base_of_another_record_is_refused(self):
        self.save()
        kai = syncstate.make_link(SLUG, {"created_at": "2025-01-01T00:00:00Z", "name": "Kai"}, "computer")
        syncstate.write_link(self.home, kai, replace=True)
        codes = self.codes(state={"created_at": "2025-01-01T00:00:00Z"})
        self.assertEqual(codes, ["E_SYNC_WRONG_RECORD"])
        problem = syncstate.save_problems(self.home, state={"created_at": "2025-01-01T00:00:00Z"})[0]
        self.assertIn("does not agree with itself", problem.message)
        self.assertIn(kai["rec"], problem.message)

    def test_a_folder_of_another_learner_is_refused(self):
        problems = syncstate.save_problems(self.home, state={"created_at": "2025-01-01T00:00:00Z"})
        self.assertEqual([problem.code for problem in problems], ["E_SYNC_WRONG_RECORD"])
        self.assertIn("different learner", problems[0].message)
        self.assertIn("Nothing was written", problems[0].fix)

    def test_the_state_is_read_from_the_folder_when_not_given(self):
        self.assertEqual(self.codes(), [])
        state = store.load(self.home)
        with mock.patch.object(store, "load", return_value=dict(state, created_at="2025-01-01T00:00:00Z")):
            self.assertEqual(self.codes(), ["E_SYNC_WRONG_RECORD"])

    def test_a_state_that_names_no_start_time_is_refused(self):
        for state in ({}, {"created_at": ""}, {"created_at": 5}):
            self.assertEqual(self.codes(state=state), ["E_STATE_UNRECOVERABLE"])

    def test_a_damaged_base_stops_the_save(self):
        self.save()
        with open(os.path.join(self.home, ".etta-sync", "base.json"), "w") as handle:
            handle.write("{")
        self.assertEqual(self.codes(), ["E_BAD_FILE"])

    def test_an_unknown_outcome_stops_a_new_plan(self):
        plan, _ = self.save()
        syncstate.write_plan(self.home, {"plan": "pnotlanded0"})
        problems = syncstate.save_problems(self.home)
        self.assertEqual([problem.code for problem in problems], ["E_SYNC_UNKNOWN_OUTCOME"])
        self.assertIn("pnotlanded0", problems[0].message)
        self.assertIn("sync next --check", problems[0].fix)
        with self.assertRaises(EttaError) as caught:
            syncstate.check_before_save(self.home)
        self.assertEqual(caught.exception.code, "E_SYNC_UNKNOWN_OUTCOME")
        syncstate.mark_plan_refused(self.home, "version conflict")
        self.assertEqual(self.codes(), [], "a refused plan's outcome is known")
        syncstate.write_plan(self.home, {"plan": plan["plan"]})
        self.assertEqual(self.codes(), [], "a plan the base holds has landed")
        with open(syncstate.plan_file(self.home), "w") as handle:
            handle.write("{")
        self.assertEqual(self.codes(), ["E_SYNC_UNKNOWN_OUTCOME"])

    def test_a_half_applied_load_comes_first(self):
        syncstate.write_plan(self.home, {"plan": "pnotlanded0"})
        syncstate.begin_apply(self.home, {"write": []}, now=NOW)
        problems = syncstate.save_problems(self.home)
        self.assertEqual([problem.code for problem in problems], ["E_SYNC_LOAD_UNFINISHED", "E_SYNC_UNKNOWN_OUTCOME"])
        self.assertIn("2026-12-21T10:00:00Z", problems[0].message)
        self.assertIn("sync next", problems[0].fix)
        with self.assertRaises(EttaError) as caught:
            syncstate.check_before_save(self.home)
        self.assertEqual(caught.exception.code, "E_SYNC_LOAD_UNFINISHED")

    def test_the_checks_write_nothing(self):
        plan, _ = self.save()
        syncstate.write_plan(self.home, {"plan": "pnotlanded0"})
        syncstate.begin_apply(self.home, {})
        before = snapshot(self.home)
        syncstate.save_problems(self.home, state={"created_at": "2025-01-01T00:00:00Z"},
                                paths=["etta/aaaaaaaaaa/p/head"])
        with self.assertRaises(EttaError):
            syncstate.check_before_save(self.home)
        self.assertEqual(snapshot(self.home), before)


# --- the checks before every load ------------------------------------------------------------------------------

class ChecksBeforeLoad(FolderTest):

    def setUp(self):
        FolderTest.setUp(self)
        self.link()
        self.plan, _ = self.save()
        self.head = self.plan["head"]
        self.rec = self.head["rec"]

    def other_head(self):
        other = self.new_home("Other", later(60), "Kai")
        syncstate.write_link(other, syncstate.make_link(SLUG, self.learner(other), "computer"))
        return self.save(home=other)[0]["head"]

    def refused(self, data, code, path=None):
        before = snapshot(self.home)
        with self.assertRaises(EttaError) as caught:
            syncstate.check_before_load(self.home, data, path=path)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(snapshot(self.home), before, "nothing is written")
        return caught.exception

    def test_this_record_s_head_is_returned_with_whole_numbers(self):
        head = syncstate.check_before_load(self.home, doubles(self.head), path=syncids.head_path(self.rec))
        self.assertEqual(head, self.head)
        self.assertIs(type(head["gen"]), int)

    def test_another_learner_s_record_is_refused(self):
        error = self.refused(doubles(self.other_head()), "E_SYNC_WRONG_RECORD")
        self.assertIn("different learner", error.message)
        self.assertIn("Nothing was written", error.fix)

    def test_a_head_read_from_another_record_s_path_is_refused(self):
        other = syncids.record_id("2025-01-01T00:00:00Z")
        self.refused(self.head, "E_SYNC_WRONG_RECORD", path=syncids.head_path(other))
        self.refused(self.head, "E_SYNC_WRONG_RECORD", path=syncids.entry_path(self.rec))

    def test_a_record_id_and_learner_are_both_checked(self):
        with self.assertRaises(EttaError) as caught:
            syncstate.check_head(self.head, self.rec, "2025-01-01T00:00:00Z")
        self.assertEqual(caught.exception.code, "E_SYNC_WRONG_RECORD")
        with self.assertRaises(EttaError) as caught:
            syncstate.check_head(self.head, syncids.record_id("2025-01-01T00:00:00Z"), "2025-01-01T00:00:00Z")
        self.assertEqual(caught.exception.code, "E_SYNC_WRONG_RECORD")
        for rec, created_at in (("nope", self.head["learner"]["created_at"]), (self.rec, ""), (self.rec, None)):
            with self.assertRaises(ValueError):
                syncstate.check_head(self.head, rec, created_at)

    def test_a_newer_format_is_refused(self):
        newer = dict(self.head, etta=C.PACKED_HEAD_FORMAT + 1, something_new={"x": 1})
        newer["checksum"] = syncids.head_checksum(newer)
        error = self.refused(newer, "E_SYNC_NEWER_FORMAT")
        self.assertIn("update", error.fix.lower())
        unreadable = {"etta": C.PACKED_HEAD_FORMAT + 1, "layout": "different"}
        self.refused(unreadable, "E_SYNC_NEWER_FORMAT")

    def test_a_record_last_saved_in_an_older_data_format_is_refused_with_its_head(self):
        # C375: the head names the data format its record was last saved in. One older than
        # this engine reads is refused here, before any part is read into the folder.
        older = dict(self.head, skill=dict(self.head["skill"], schema=C.SCHEMA_OLDEST_READ - 1))
        older["checksum"] = syncids.head_checksum(older)
        error = self.refused(doubles(older), "E_OLDER_SCHEMA")
        self.assertIn("The shared record was made by an earlier version of Etta", error.message)
        self.assertIn("Your shared Etta record", error.say)
        self.assertIn("start a new record", error.say)
        self.assertIn("sync link --slug <slug> --new", error.fix)
        with self.assertRaises(EttaError) as caught:
            syncstate.check_head(older, self.rec, self.head["learner"]["created_at"])
        self.assertEqual(caught.exception.code, "E_OLDER_SCHEMA")
        self.assertEqual(self.head["skill"]["schema"], C.SCHEMA_VERSION, "this engine's own head passes")
        other = dict(self.other_head())
        other["skill"] = dict(other["skill"], schema=C.SCHEMA_OLDEST_READ - 1)
        other["checksum"] = syncids.head_checksum(other)
        self.refused(other, "E_SYNC_WRONG_RECORD")       # another learner's record is said first

    def test_a_newer_format_of_another_learner_says_another_learner_first(self):
        other = self.other_head()
        newer = dict(other, etta=C.PACKED_HEAD_FORMAT + 1)
        self.refused(newer, "E_SYNC_WRONG_RECORD")
        newer = {"etta": C.PACKED_HEAD_FORMAT + 1, "rec": self.rec, "learner": {"created_at": "2025-01-01T00:00:00Z"}}
        self.refused(newer, "E_SYNC_WRONG_RECORD")

    def test_a_damaged_head_is_named_as_damaged(self):
        self.refused(dict(self.head, gen=self.head["gen"] + 1), "E_SYNC_DAMAGED")
        self.refused("not a head", "E_SYNC_DAMAGED")
        self.refused(dict(self.head, etta=None), "E_SYNC_DAMAGED")

    def test_an_unlinked_folder_is_checked_against_the_record_chosen(self):
        os.remove(os.path.join(self.home, ".etta-sync", "link.json"))
        self.refused(self.head, "E_SYNC_NOT_LINKED")
        self.assertEqual(syncstate.check_head(self.head, self.rec, self.head["learner"]["created_at"]), self.head)


# --- how the files are written ------------------------------------------------------------------------------

class HowFilesAreWritten(FolderTest):

    def every_write(self):
        """Run every function that writes, and return the relative paths store.write_raw was given."""
        seen = []
        real = store.write_raw

        def recording(home, relpath, data, mtime_ns):
            seen.append(relpath)
            return real(home, relpath, data, mtime_ns)

        def refuse(*args, **kwargs):
            raise AssertionError("sync state is never written through write_text")
        with mock.patch.object(store, "write_raw", side_effect=recording), \
                mock.patch.object(store, "write_text", side_effect=refuse):
            self.link()
            syncstate.set_call_limit(self.home, {"documents": 9})
            syncstate.update_link(self.home, {"label": "laptop"})
            self.save()
            syncstate.set_not_held(self.home, [])
            syncstate.write_step(self.home, {"step": "ready"})
            syncstate.write_plan(self.home, {"plan": "pabc"})
            syncstate.mark_plan_refused(self.home, "rate")
            syncstate.write_out_file(self.home, "head.json", "{}")
            syncstate.begin_apply(self.home, {})
        return seen

    def test_every_write_goes_through_the_raw_writer_into_the_sync_folder(self):
        learner_files = {path: value for path, value in snapshot(self.home).items()}
        seen = self.every_write()
        names = set(seen)
        for expected in (".etta-sync/link.json", ".etta-sync/base.json", ".etta-sync/index.json",
                         ".etta-sync/step.json", ".etta-sync/out/plan.json", ".etta-sync/out/head.json",
                         ".etta-sync/apply.json"):
            self.assertIn(expected, names)
        self.assertEqual([path for path in seen if not path.startswith(".etta-sync/")], [])
        after = {path: value for path, value in snapshot(self.home).items() if not path.startswith(".etta-sync/")}
        self.assertEqual(after, learner_files, "the learner's own files are never touched")
        leftovers = [path for path in snapshot(self.home) if path.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_a_failed_write_leaves_the_file_as_it_was(self):
        link = self.link()
        with mock.patch.object(store, "_write_file_at", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(EttaError) as caught:
                syncstate.update_link(self.home, {"label": "laptop"})
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        self.assertEqual(syncstate.read_link(self.home), link)

    def test_a_sync_folder_that_leads_outside_is_never_written(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        os.symlink(outside, os.path.join(self.home, ".etta-sync"))
        with self.assertRaises(EttaError) as caught:
            self.link()
        self.assertEqual(caught.exception.code, "E_BAD_PATH")
        with self.assertRaises(EttaError):
            syncstate.write_step(self.home, {"step": "ready"})
        self.assertEqual(os.listdir(outside), [])
        self.assertTrue(syncstate.remove_sync_state(self.home))
        self.assertTrue(os.path.isdir(outside), "only the link is removed, never what it leads to")

    def test_the_folder_still_loads_and_its_doctor_is_content(self):
        self.every_write()
        state = store.load(self.home)
        self.assertEqual(state["learner"]["name"], "Sam")
        self.assertIsNone(partkeys.part_key(".etta-sync/link.json"))


# --- plain words ------------------------------------------------------------------------------------------------

class PlainWords(FolderTest):

    SHORTHAND = re.compile(r"\b(?:x\d|\d+/wk|e\.g\.|i\.e\.|etc\.|w/|w/o)|\bopt(?:ion)? [A-Z]\b")

    def errors(self):
        out = []
        self.link()
        self.save()
        rec = syncstate.read_link(self.home)["rec"]
        out.extend(syncstate.save_problems(self.home, state={"created_at": "2025-01-01T00:00:00Z"},
                                           paths=["etta/aaaaaaaaaa/p/head"]))
        out.append(syncstate.not_linked(self.home))
        out.append(syncstate.unknown_outcome("pabc"))
        out.append(syncstate.unknown_outcome())
        out.append(syncstate.load_unfinished({"started_at": "2026-12-21T10:00:00Z"}))
        out.append(syncstate.load_unfinished())
        for name in ("link.json", "base.json", "index.json", "step.json", "apply.json", "plan.json"):
            out.append(syncstate._bad_file(name, "it is not readable JSON"))
            out.append(syncstate._newer_state(name, 2))
        try:
            syncstate.check_head(dict(syncstate.read_base(self.home)["head"], etta=9), rec, "x")
        except EttaError as exc:
            out.append(exc)
        return out

    def test_every_error_says_what_happened_and_what_to_do(self):
        errors = self.errors()
        self.assertGreater(len(errors), 15)
        for error in errors:
            with self.subTest(code=error.code, message=error.message):
                self.assertTrue(error.code.startswith("E_"))
                self.assertTrue(error.message.endswith("."), error.message)
                self.assertTrue(error.fix and error.fix.endswith("."), error.fix)
                self.assertTrue(error.message[0].isupper() and error.fix[0].isupper())
                # But for the test's own folder: its name is random, and "x1" can be a part of it.
                said = (error.message + " " + error.fix).replace(self.tmp, "")
                self.assertIsNone(self.SHORTHAND.search(said))
                self.assertNotIn("E_", error.message + error.fix)


if __name__ == "__main__":
    unittest.main()
