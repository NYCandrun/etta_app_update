"""`sync unlink` never removes the only copy of set-aside work (docs/design/SYNC.md, section 1.3,
move 5, and section 7.1).

A sitting set aside in .etta-sync/aside/ can be the only copy of what the learner did in it.
`sync unlink` removes .etta-sync/, so it must make every such sitting safe first. Two cases
were found in review in which it did not, and each test for them fails on the engine as it was:

- link.json is missing (a join that stopped partway, a partial restore, a file deleted by
  hand) while a sitting is still set aside: the unlink said "nothing to unlink" and removed
  .etta-sync/ with the sitting in it. `sync status` on such a folder said nothing about it;
- .etta-sync/aside/ is there but cannot be listed (an input or output error, say): the error
  was read as "no sittings", and the unlink went on to remove them.

Beside them, the controls that must stay as they were: the unlink of a linked folder, which
writes a sitting file or moves a damaged sitting to exports/ whole, and a folder that was
never linked, whose replies and files do not change at all.
"""

import errno
import hashlib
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

import etta  # noqa: E402
from ettalib import lessons, replayaside, store, sync, synccmds, syncids, syncstate  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

START = datetime(2026, 3, 2, 5, 0, tzinfo=timezone.utc)
NOTE = b"Keep this note"
SITTING_FILE = "exports/etta-sitting-2026-03-02.zip"
NOT_LINKED = "This folder is not linked to a shared record, so there is nothing to unlink."
REFUSAL = "permission_denied: not the owner"       # what the store answers a save in these tests


def at(minutes):
    """START plus this many minutes."""
    return START + timedelta(minutes=minutes)


def snapshot(folder):
    """{path: SHA-256} of every file under a folder, and every folder's own path (None)."""
    out = {}
    for base, folders, names in os.walk(folder):
        for name in folders:
            out[os.path.relpath(os.path.join(base, name), folder)] = None
        for name in names:
            with open(os.path.join(base, name), "rb") as handle:
                out[os.path.relpath(os.path.join(base, name), folder)] = hashlib.sha256(handle.read()).hexdigest()
    return out


def holding(folder, text):
    """The files under a folder that hold `text` (bytes), as paths with "/"; a zip counts when one
    of its members holds it."""
    found = []
    for base, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as handle:
                data = handle.read()
            if zipfile.is_zipfile(path):
                with zipfile.ZipFile(path) as archive:
                    data = b"".join(archive.read(member) for member in archive.namelist())
            if text in data:
                found.append(os.path.relpath(path, folder).replace(os.sep, "/"))
    return sorted(found)


def command_line(argv, home, when):
    """One command through etta.py's own command line, in this process: (exit code, the reply)."""
    saved = os.environ.get("ETTA_NOW")
    try:
        return etta.run(["--home", home, "--now", when.strftime("%Y-%m-%dT%H:%M:%SZ")] + argv)
    finally:
        if saved is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = saved


def listing_fails(root):
    """A patch of os.listdir under which listing the folder `root` fails with an input or output
    error, as a disk or a network drive in trouble does. Every other folder is listed as usual."""
    real = os.listdir

    def flaky(path="."):
        if os.path.abspath(path) == root:
            raise OSError(errno.EIO, "Input/output error")
        return real(path)

    return mock.patch("os.listdir", flaky)


class SetAsideCase(unittest.TestCase):
    """A folder linked to a shared record, with one sitting of this device (one note) set aside in
    .etta-sync/aside/ and waiting to be replayed. The note is nowhere else in the folder."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-review-unlink-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        device = os.path.join(self.tmp, "device", "Etta")
        self.home = os.path.join(self.tmp, "linked", "Etta")
        state = store.init_home(device, {}, {"name": "Ada"}, at(0))
        shutil.copytree(device, self.home)
        syncstate.write_link(self.home, syncstate.make_link(
            "example", {"created_at": state["created_at"], "name": "Ada"}, "computer", now=at(0)))
        lessons.add_note(device, state, NOTE.decode("ascii"), at(1))
        self.aside = syncstate.new_aside_dir(self.home, now=at(2))
        replayaside.set_aside(device, 0, self.aside, self.home, now=at(2))
        self.aside_rel = os.path.relpath(self.aside, self.home).replace(os.sep, "/")
        self.kept = "exports/etta-sitting-kept-%s" % os.path.basename(self.aside)
        self.assertEqual(holding(self.home, NOTE), [self.aside_rel + "/" + replayaside.EVENTS_FILE,
                                                    self.aside_rel + "/" + replayaside.STATE_COPY])

    def lose_the_link(self):
        os.remove(os.path.join(self.home, syncids.SYNC_DIR, syncids.LINK_FILE))
        self.assertIsNone(syncstate.read_link(self.home))

    def damage_the_sitting(self):
        """Damage the set-aside copy of the old state.json, so the sitting can be neither replayed
        nor written as a sitting file; its events are untouched."""
        with open(os.path.join(self.aside, replayaside.STATE_COPY), "wb") as handle:
            handle.write(b"{")

    def block_exports(self):
        """Put a file where exports/ would be, so nothing can be written or moved there."""
        with open(os.path.join(self.home, "exports"), "w") as handle:
            handle.write("in the way")

    def has_sync_folder(self):
        return os.path.lexists(os.path.join(self.home, syncids.SYNC_DIR))

    def unlink_to_the_end(self, minutes=4):
        """`sync unlink --keep folder` as the tutor runs it on a linked folder: when the first call
        begins a save, the store refuses it (no store stands behind these folders), the steps
        are followed to "ready", and the command is run again."""
        out = synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=at(minutes))
        for _ in range(6):
            if out.get("step") == "write":
                out = sync.next_step(home=self.home, refused=REFUSAL, now=at(minutes))
            elif out.get("step") == "say":
                out = sync.next_step(home=self.home, now=at(minutes))
            else:
                break
        if out.get("step") == "ready":
            out = synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=at(minutes + 1))
        return out


# --- the controls: a linked folder -----------------------------------------------------------------------

class LinkedFolder(SetAsideCase):
    """What the unlink of a linked folder did before this fix, and still does."""

    def test_a_whole_sitting_becomes_a_sitting_file(self):
        out = self.unlink_to_the_end()
        self.assertTrue(out["unlinked"])
        self.assertEqual((out["files"], out["kept_aside"]), ([SITTING_FILE], []))
        self.assertIn(SITTING_FILE, out["say"])
        self.assertIn(SITTING_FILE, holding(self.home, NOTE))
        self.assertFalse(self.has_sync_folder())

    def test_a_damaged_sitting_is_moved_to_exports_whole(self):
        self.damage_the_sitting()
        before = snapshot(self.aside)
        out = self.unlink_to_the_end()
        self.assertTrue(out["unlinked"])
        self.assertEqual((out["files"], out["kept_aside"]), ([], [self.kept]))
        self.assertEqual(snapshot(os.path.join(self.home, *self.kept.split("/"))), before)
        self.assertEqual(holding(self.home, NOTE), [self.kept + "/" + replayaside.EVENTS_FILE])
        self.assertFalse(self.has_sync_folder())

    def test_status_counts_the_waiting_sitting(self):
        out = synccmds.status(self.home, now=at(3))
        self.assertTrue(out["linked"])
        self.assertEqual(out["sittings_waiting"], 1)


# --- the first reported case: link.json is missing -----------------------------------------------------

class LinkMissing(SetAsideCase):
    """The folder still holds the set-aside sitting, but its link.json is gone."""

    def test_the_unlink_writes_the_sitting_file_and_names_it_before_removing_anything(self):
        self.lose_the_link()
        code, out = command_line(["sync", "unlink", "--keep", "folder"], self.home, at(4))
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.assertIs(out["unlinked"], False)
        self.assertIs(out["removed_sync_state"], True)
        self.assertEqual((out["files"], out["dirty"], out["kept_aside"]), ([SITTING_FILE], [SITTING_FILE], []))
        self.assertTrue(out["say"].startswith(NOT_LINKED))
        self.assertIn(SITTING_FILE, out["say"])
        self.assertNotIn("load_unfinished", out)
        self.assertEqual(holding(self.home, NOTE), [SITTING_FILE])
        self.assertFalse(self.has_sync_folder())

    def test_the_sitting_file_is_the_one_a_linked_unlink_writes(self):
        twin = os.path.join(self.tmp, "twin", "Etta")
        shutil.copytree(self.home, twin)
        linked = synccmds._unlink_now(twin, synccmds.KEEP_FOLDER, at(4))
        self.lose_the_link()
        out = synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=at(4))
        self.assertEqual(out["files"], linked["files"])
        self.assertEqual(snapshot(os.path.join(self.home, "exports")), snapshot(os.path.join(twin, "exports")))

    def test_a_damaged_sitting_is_moved_to_exports_whole(self):
        self.lose_the_link()
        self.damage_the_sitting()
        before = snapshot(self.aside)
        out = synccmds.unlink(self.home, now=at(4))
        self.assertIs(out["unlinked"], False)
        self.assertEqual((out["files"], out["dirty"], out["kept_aside"]), ([], [], [self.kept]))
        self.assertEqual(snapshot(os.path.join(self.home, *self.kept.split("/"))), before, "moved as it was")
        self.assertIn(self.kept, out["say"])
        self.assertIn("not lost", out["say"])
        self.assertEqual(holding(self.home, NOTE), [self.kept + "/" + replayaside.EVENTS_FILE])
        self.assertFalse(self.has_sync_folder())

    def test_a_sitting_that_cannot_be_kept_stops_the_unlink_with_nothing_removed(self):
        self.lose_the_link()
        self.damage_the_sitting()
        self.block_exports()
        before = snapshot(self.home)
        code, out = command_line(["sync", "unlink"], self.home, at(4))
        self.assertEqual((code, out["ok"], out["code"]), (2, False, "E_WRITE_FAILED"), out)
        self.assertIn("Nothing was removed", out["fix"])
        self.assertEqual(snapshot(self.home), before)
        # Once exports/ can be made, the same command keeps the work and clears the rest.
        os.remove(os.path.join(self.home, "exports"))
        out = synccmds.unlink(self.home, now=at(5))
        self.assertEqual(out["kept_aside"], [self.kept])
        self.assertFalse(self.has_sync_folder())

    def test_a_load_half_moved_in_is_named_and_the_sitting_is_still_kept(self):
        syncstate.begin_apply(self.home, {"moves": "moves.json"}, now=at(3))
        self.lose_the_link()
        out = synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=at(4))
        self.assertEqual(out["files"], [SITTING_FILE])
        self.assertIs(out["load_unfinished"], True)
        self.assertIn("may hold a mix", out["say"])
        self.assertEqual(holding(self.home, NOTE), [SITTING_FILE])
        self.assertFalse(self.has_sync_folder())

    def test_status_says_that_set_aside_work_is_still_waiting_and_writes_nothing(self):
        self.lose_the_link()
        before = snapshot(self.home)
        code, out = command_line(["sync", "status"], self.home, at(3))
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.assertIs(out["linked"], False)
        self.assertEqual((out["sittings_waiting"], out["load_unfinished"]), (1, False))
        self.assertEqual(len(out["warnings"]), 1)
        self.assertIn("1 sitting)", out["warnings"][0])
        self.assertIn("`sync unlink`", out["warnings"][0])
        self.assertEqual(snapshot(self.home), before)

    def test_status_says_that_a_load_was_half_moved_in(self):
        syncstate.begin_apply(self.home, {"moves": "moves.json"}, now=at(3))
        self.lose_the_link()
        shutil.rmtree(self.aside)
        out = synccmds.status(self.home, now=at(3))
        self.assertIs(out["linked"], False)
        self.assertEqual((out["sittings_waiting"], out["load_unfinished"]), (0, True))
        self.assertEqual(len(out["warnings"]), 1)
        self.assertIn("`sync next`", out["warnings"][0])


# --- link.json is there and cannot be read (C013) ------------------------------------------------------

class LinkDamaged(SetAsideCase):
    """The folder's link.json is damaged. Every sync command reads it first and refuses, and the
    advice of that refusal names `sync unlink`: so `sync unlink` must work, as it does on a
    folder whose link.json is gone, keeping the set-aside work first."""

    def damage_the_link(self, data=b"{not json"):
        with open(os.path.join(self.home, syncids.SYNC_DIR, syncids.LINK_FILE), "wb") as handle:
            handle.write(data)
        with self.assertRaises(EttaError) as caught:
            syncstate.read_link(self.home)
        return caught.exception

    def test_the_unlink_keeps_the_set_aside_work_and_clears_the_rest(self):
        self.assertEqual(self.damage_the_link().code, "E_BAD_FILE")
        code, out = command_line(["sync", "unlink", "--keep", "folder"], self.home, at(4))
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.assertIs(out["unlinked"], False)
        self.assertIs(out["link_unreadable"], True)
        self.assertIs(out["removed_sync_state"], True)
        self.assertEqual((out["files"], out["dirty"], out["kept_aside"]), ([SITTING_FILE], [SITTING_FILE], []))
        self.assertIn("could not be read", out["say"])
        self.assertNotIn("is not linked", out["say"])
        self.assertIn(SITTING_FILE, out["say"])
        self.assertEqual(holding(self.home, NOTE), [SITTING_FILE])
        self.assertFalse(self.has_sync_folder())
        # The folder can then be used on its own, and linked again.
        code, out = command_line(["sync", "status"], self.home, at(5))
        self.assertEqual((code, out["linked"]), (0, False), out)

    def test_with_nothing_set_aside_it_clears_the_sync_state(self):
        shutil.rmtree(self.aside)
        self.damage_the_link()
        out = synccmds.unlink(self.home, now=at(4))
        self.assertIs(out["link_unreadable"], True)
        self.assertNotIn("files", out)
        self.assertFalse(self.has_sync_folder())

    def test_a_load_half_moved_in_is_named_and_no_longer_blocks_the_folder(self):
        syncstate.begin_apply(self.home, {"moves": "moves.json"}, now=at(3))
        self.damage_the_link()
        code, out = command_line(["set", "days_per_week", "4"], self.home, at(4))
        self.assertEqual((code, out["code"]), (2, "E_SYNC_LOAD_UNFINISHED"), out)
        code, out = command_line(["sync", "next"], self.home, at(4))
        self.assertEqual((code, out["code"]), (2, "E_BAD_FILE"), out)
        self.assertIn("`sync unlink`", out["fix"])
        code, out = command_line(["sync", "unlink"], self.home, at(4))
        self.assertEqual((code, out["ok"]), (0, True), out)
        self.assertIs(out["load_unfinished"], True)
        self.assertIn("may hold a mix", out["say"])
        self.assertEqual(out["files"], [SITTING_FILE])
        self.assertFalse(self.has_sync_folder())
        code, out = command_line(["set", "days_per_week", "4"], self.home, at(5))
        self.assertEqual((code, out["ok"]), (0, True), out)

    def test_a_damaged_sitting_is_moved_to_exports_whole(self):
        self.damage_the_link()
        self.damage_the_sitting()
        out = synccmds.unlink(self.home, now=at(4))
        self.assertEqual((out["files"], out["kept_aside"]), ([], [self.kept]))
        self.assertFalse(self.has_sync_folder())

    def test_a_link_written_by_a_newer_etta_is_still_refused_with_nothing_removed(self):
        link = syncstate.read_link(self.home)
        error = self.damage_the_link(json.dumps(dict(link, format=syncstate.STATE_FORMAT + 1)).encode("utf-8"))
        self.assertEqual(error.code, "E_SYNC_NEWER_FORMAT")
        before = snapshot(self.home)
        code, out = command_line(["sync", "unlink"], self.home, at(4))
        self.assertEqual((code, out["code"]), (2, "E_SYNC_NEWER_FORMAT"), out)
        self.assertEqual(snapshot(self.home), before)

    def test_the_advice_for_a_damaged_link_says_to_unlink_first(self):
        fix = self.damage_the_link().fix
        self.assertLess(fix.index("`sync unlink`"), fix.index("`sync link`"))
        self.assertIn("then", fix)

    def test_a_damaged_set_aside_copy_names_the_command_that_gets_past_it(self):
        self.damage_the_sitting()
        with self.assertRaises(EttaError) as caught:
            replayaside.read_aside(self.aside)
        self.assertEqual(caught.exception.code, "E_BAD_FILE")
        self.assertIn("`sync unlink`", caught.exception.fix)
        self.assertIn("exports/", caught.exception.fix)


# --- the second reported case: aside/ cannot be listed -------------------------------------------------

class AsideCannotBeListed(SetAsideCase):
    """.etta-sync/aside/ is there, with the sitting in it, but listing it fails."""

    def assertStopped(self, error):
        self.assertEqual(error.code, "E_BAD_FILE")
        self.assertIn(syncstate.aside_root(self.home), error.message)
        self.assertIn("Nothing was removed", error.fix)

    def test_only_a_strict_listing_refuses_and_a_missing_folder_is_empty_either_way(self):
        with listing_fails(syncstate.aside_root(self.home)):
            self.assertEqual(syncstate.aside_dirs(self.home), [])
            with self.assertRaises(EttaError) as caught:
                syncstate.aside_dirs(self.home, strict=True)
        self.assertStopped(caught.exception)
        self.assertEqual(syncstate.aside_dirs(self.home, strict=True), [self.aside])
        shutil.rmtree(syncstate.aside_root(self.home))
        self.assertEqual(syncstate.aside_dirs(self.home), [])
        self.assertEqual(syncstate.aside_dirs(self.home, strict=True), [])

    def test_the_unlink_of_a_linked_folder_stops_with_nothing_removed(self):
        before = snapshot(self.home)
        with listing_fails(syncstate.aside_root(self.home)):
            with self.assertRaises(EttaError) as caught:
                synccmds._unlink_now(self.home, synccmds.KEEP_FOLDER, at(4))
        self.assertStopped(caught.exception)
        self.assertEqual(snapshot(self.home), before)
        self.assertIsNotNone(syncstate.read_link(self.home), "still linked")

    def test_the_whole_unlink_of_a_linked_folder_stops_and_works_once_the_folder_can_be_read(self):
        with listing_fails(syncstate.aside_root(self.home)):
            with self.assertRaises(EttaError) as caught:
                self.unlink_to_the_end()
        self.assertStopped(caught.exception)
        self.assertIsNotNone(syncstate.read_link(self.home), "still linked")
        self.assertIn(self.aside_rel + "/" + replayaside.EVENTS_FILE, holding(self.home, NOTE))
        out = self.unlink_to_the_end(minutes=8)
        self.assertTrue(out["unlinked"])
        self.assertEqual(out["files"], [SITTING_FILE])
        self.assertIn(SITTING_FILE, holding(self.home, NOTE))
        self.assertFalse(self.has_sync_folder())

    def test_the_unlink_of_a_folder_without_its_link_stops_with_nothing_removed(self):
        self.lose_the_link()
        before = snapshot(self.home)
        with listing_fails(syncstate.aside_root(self.home)):
            with self.assertRaises(EttaError) as caught:
                synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=at(4))
        self.assertStopped(caught.exception)
        self.assertEqual(snapshot(self.home), before)
        out = synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=at(5))
        self.assertEqual(out["files"], [SITTING_FILE])
        self.assertEqual(holding(self.home, NOTE), [SITTING_FILE])

    def test_a_file_where_aside_should_be_stops_the_unlink_through_the_command_line(self):
        """The same refusal with no patch: listing a path that is a file fails on any system."""
        self.lose_the_link()
        kept_elsewhere = os.path.join(self.tmp, "aside-moved-away")
        os.replace(syncstate.aside_root(self.home), kept_elsewhere)
        with open(syncstate.aside_root(self.home), "w") as handle:
            handle.write("not a folder")
        before = snapshot(self.home)
        code, out = command_line(["sync", "unlink"], self.home, at(4))
        self.assertEqual((code, out["ok"], out["code"]), (2, False, "E_BAD_FILE"), out)
        self.assertIn("Nothing was removed", out["fix"])
        self.assertEqual(snapshot(self.home), before)


# --- a folder that was never linked behaves as before -------------------------------------------------

class NeverLinked(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-review-unlink-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "Etta")
        state = store.init_home(self.home, {}, {"name": "Ben"}, at(0))
        lessons.add_note(self.home, state, "Studied alone.", at(1))

    def test_unlink_gives_the_same_reply_and_changes_nothing(self):
        before = snapshot(self.home)
        out = synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=at(2))
        self.assertEqual(out, {"unlinked": False, "home": self.home, "removed_sync_state": False, "say": NOT_LINKED})
        code, printed = command_line(["sync", "unlink"], self.home, at(3))
        self.assertEqual((code, printed["ok"], printed["unlinked"], printed["say"]), (0, True, False, NOT_LINKED))
        for added in ("files", "dirty", "kept_aside", "load_unfinished"):
            self.assertNotIn(added, printed)
        self.assertEqual(snapshot(self.home), before)
        self.assertFalse(os.path.lexists(os.path.join(self.home, syncids.SYNC_DIR)))

    def test_status_gives_the_same_reply_and_writes_nothing(self):
        before = snapshot(self.home)
        out = synccmds.status(self.home, now=at(2))
        self.assertEqual(out, {"linked": False, "home": self.home, "last_whole_export": None})
        self.assertEqual(snapshot(self.home), before)

    def test_sync_state_that_holds_no_work_is_removed_with_the_same_reply(self):
        """A .etta-sync/ left with no set-aside sitting in it (here an empty aside/ and a step
        note) is cleared as before, and the reply gains nothing."""
        os.makedirs(syncstate.aside_root(self.home))
        with open(os.path.join(self.home, syncids.SYNC_DIR, syncids.STEP_FILE), "w") as handle:
            handle.write("{}")
        self.assertEqual(synccmds.status(self.home, now=at(2)),
                         {"linked": False, "home": self.home, "last_whole_export": None})
        out = synccmds.unlink(self.home, now=at(3))
        self.assertEqual(out, {"unlinked": False, "home": self.home, "removed_sync_state": True, "say": NOT_LINKED})
        self.assertFalse(os.path.lexists(os.path.join(self.home, syncids.SYNC_DIR)))
        self.assertFalse(os.path.lexists(os.path.join(self.home, "exports")))


if __name__ == "__main__":
    unittest.main()
