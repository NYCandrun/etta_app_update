"""Tests of the sync commands other than `sync next`, and of every move between the ways of keeping
a record (docs/design/SYNC.md, sections 1.3, 1.4, 5.4, 6.2, 7.4 and 8.2).

Each move is played end to end the way a tutor would play it: the command (ettalib/synccmds.py),
then every step it prints, carried out by the tutor of tests/sync_driver.py against the stand-in
store of tests/sync_fake_store.py. What is checked is what matters to the learner: which copy
holds what afterward, that nothing is lost or combined across learners, that a full copy is
kept before a folder with history changes, and what the learner is told.
"""

import copy
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
from datetime import timedelta
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants as C  # noqa: E402
from ettalib import lessons, partkeys, store, sync, syncids, syncjoin, syncload, syncpack, syncstate  # noqa: E402
from ettalib import placement, synccmds, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402
import sync_driver as D  # noqa: E402
from sync_fake_store import FakeStore, version_of  # noqa: E402

_PARSE_SYNC_NEXT = D.parse_command


def parse_any(text, values):
    """The driver's parser, also taking the `sync verify --saved ...` commands verify prints."""
    if text.split()[:2] == ["sync", "verify"]:
        out = _PARSE_SYNC_NEXT("sync next" + text.strip()[len("sync verify"):], values)
        out["_verify"] = True
        return out
    return _PARSE_SYNC_NEXT(text, values)


class Tutor(D.Tutor):
    """The driver's tutor, which also follows the reads `sync verify` prints."""

    def call(self, kwargs):
        if kwargs.get("_verify"):
            return synccmds.verify(self.home, saved=kwargs.get("saved"), cursor=kwargs.get("cursor"),
                                   surface=self.kind, now=self.now)
        return D.Tutor.call(self, kwargs)

    def verify(self):
        return self.follow(synccmds.verify(self.home, surface=self.kind, now=self.now))


class Careless(Tutor):
    """A tutor that slips once during a save (C356). `skip` is the number of the write step,
    counted from 1 as they are printed, that it reports as made without making it, with the
    version any new document has. `repeat` is the number of the write step it makes honestly
    and then reports twice, so that the step printed in between is never carried out."""

    def __init__(self, *args, **kwargs):
        self.skip = kwargs.pop("skip", None)
        self.repeat = kwargs.pop("repeat", None)
        Tutor.__init__(self, *args, **kwargs)
        self.printed = 0
        self.slipped = False

    def _write(self, step):
        self.printed += 1
        if self.printed == self.skip:
            self.slipped = True
            return self.call(D.parse_command(step["then"], lambda words: "1"))
        if self.printed == self.repeat:
            self.slipped = True
            answer = self.surface.call(step["code_tool"], copy.deepcopy(step["code_args"]))
            self.writes += 1
            report = D.parse_command(
                step["then"], lambda words: str(version_of(answer, re.search(r"for (\S+)$", words).group(1))))
            self.call(report)               # prints the next step, which this tutor never carries out
            return self.call(report)        # the same report, run again
        return Tutor._write(self, step)


def carried(home):
    """{path: SHA-256} of every file the record carries, the views left out."""
    out = {}
    for key, entries in partkeys.carried_files(home)["parts"].items():
        if key == partkeys.VIEWS:
            continue
        for entry in entries:
            with open(os.path.join(home, *entry["path"].split("/")), "rb") as handle:
                out[entry["path"]] = syncpack.sha256_hex(handle.read())
    return out


def notes_of(home):
    return sorted(event["payload"].get("text") for event in D.events(home) if event["type"] == "note")


def head_of(fake, rec):
    found = fake.document(syncids.head_path(rec))
    return syncpack.read_head(found["data"], rec=rec) if found else None


def entries_in(fake):
    """The directory entries the page holds: {record id: learner's name}."""
    return dict((path.split("/")[1], doc["data"].get("name")) for path, doc in fake.documents("etta/").items()
                if len(path.split("/")) == 2)


def exports(home, prefix):
    try:
        return sorted(name for name in os.listdir(os.path.join(home, "exports")) if name.startswith(prefix))
    except OSError:
        return []


def rewrite_history(home):
    """Every history line written again with other spacing: the same events, but no line the record
    holds, as in a folder whose history was written out again by another program."""
    for path in store.history_paths(home):
        with open(path, "rb") as handle:
            events = [json.loads(raw.decode("utf-8")) for raw in handle if raw.strip()]
        with open(path, "w", encoding="utf-8") as handle:
            for event in events:
                handle.write(json.dumps(event, separators=(", ", ": "), ensure_ascii=False) + "\n")


class MovesTest(unittest.TestCase):
    """Ada, whose computer folder is linked to a record in the page and saved once."""

    def setUp(self):
        patcher = mock.patch.object(D, "parse_command", parse_any)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.tmp = tempfile.mkdtemp(prefix="etta-syncmoves-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.fake = FakeStore()
        self.addCleanup(self.fake.close)
        self.start = self.fake.now()
        self.home = D.new_learner(os.path.join(self.tmp, "Etta"), "Ada", self.start)
        D.link_new(self.home, self.fake.slug, "computer", self.start)
        self.rec = syncstate.read_link(self.home)["rec"]
        self.computer = Tutor(self.fake, self.fake.default, home=self.home, now=self.at(1))
        self.assertEqual(self.computer.next()["step"], "ready")

    def at(self, minutes=0, days=0):
        return self.start + timedelta(days=days, minutes=minutes)

    def phone(self, name="phone", when=None, choose="Ada"):
        surface = self.fake.surface(name)
        return Tutor(self.fake, surface, kind="chat", now=when or self.at(60), choose=choose)

    def laptop(self, home, when):
        return Tutor(self.fake, self.fake.surface("laptop-%d" % len(self.fake.surfaces)), home=home, now=when)

    def note_and_save(self, tutor, text, when):
        tutor.now = when
        D.note(tutor.home, text, when)
        field, last = tutor.save_recorded()
        self.assertEqual(last["step"], "ready", tutor.steps[-3:])
        return last

    def twin(self, name="Twin"):
        """A copy of Ada's folder as it is now, not linked: the same learner and history."""
        path = os.path.join(self.tmp, name)
        shutil.copytree(self.home, path, ignore=shutil.ignore_patterns(syncids.SYNC_DIR))
        return path

    def assertSameRecord(self, *homes):
        first = carried(homes[0])
        for other in homes[1:]:
            self.assertEqual(first, carried(other))

    def assertStoreHolds(self, home, name="Ada"):
        """A fresh chat loading the record now gets exactly what `home` holds."""
        where = os.path.join(self.tmp, "reader-%d" % len(self.fake.surfaces))
        reader = self.phone("reader-%d" % len(self.fake.surfaces), when=self.at(900), choose=name)
        self.assertEqual(reader.start(slug=self.fake.slug, root=where)["step"], "ready")
        self.assertSameRecord(home, reader.home)
        return reader

    def link_record(self, tutor, choose=None, expect_ask=None):
        """`sync link --record` as a tutor plays it: the load to "ready", then the command again
        (with the learner's choice when asked). Returns (the comparison, the last step)."""
        first = synccmds.link(tutor.home, self.fake.slug, record=self.rec, surface="code", now=tutor.now)
        self.assertEqual(first["after_ready"], "sync link --slug %s --record %s" % (self.fake.slug, self.rec))
        loaded = tutor.follow(first)
        self.assertEqual(loaded["step"], "ready")
        comparison = loaded["join"]
        self.assertIsNone(syncstate.read_link(tutor.home))
        reply = synccmds.link(tutor.home, self.fake.slug, record=self.rec, surface="code", now=tutor.now)
        if reply.get("ask"):
            self.assertNotEqual(expect_ask, False, reply["say"])
            self.assertIsNone(syncstate.read_link(tutor.home))
            command = [item["then"] for item in reply["choices"] if item["choice"] == choose]
            self.assertEqual(command, ["sync link --slug %s --record %s --choose %s" % (self.fake.slug, self.rec, choose)])
            reply = synccmds.link(tutor.home, self.fake.slug, record=self.rec, choose=choose, surface="code",
                                  now=tutor.now)
        else:
            self.assertNotEqual(expect_ask, True, comparison)
        last = tutor.follow(reply)
        self.assertEqual(last["step"], "ready")
        self.assertEqual(syncstate.read_link(tutor.home)["rec"], self.rec)
        self.assertIsNone(syncstate.apply_pending(tutor.home))
        return comparison, last


# --- move 1: a folder to both, with a new record ----------------------------------------------------

class NewRecord(MovesTest):

    def test_a_folder_with_study_is_linked_to_a_new_record_and_a_full_copy_is_kept_first(self):
        ben = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        D.note(ben, "Ben's first note.", self.at(3))
        tutor = self.laptop(ben, self.at(4))
        first = synccmds.link(ben, self.fake.slug, new=True, surface="code", now=self.at(4))
        self.assertTrue(first["before_link"].startswith("exports/etta-before-link-"))
        self.assertTrue(os.path.isfile(os.path.join(ben, first["before_link"])))
        self.assertIn("'Etta learner record'", first["when_ready"])
        self.assertIn("<the page's link>", first["when_ready"])
        self.assertIn("Deleting that page deletes the shared copy, not this folder", first["when_ready"])
        self.assertEqual(tutor.follow(first)["step"], "ready")
        link = syncstate.read_link(ben)
        self.assertEqual(link["rec"], syncids.record_id(store.load(ben)["created_at"]))
        self.assertEqual(entries_in(self.fake), {self.rec: "Ada", link["rec"]: "Ben"})
        self.assertFalse(synccmds.status(ben)["unsaved"])
        reader = self.assertStoreHolds(ben, name="Ben")
        self.assertEqual(notes_of(reader.home), ["Ben's first note."])

    def test_a_new_learner_without_study_keeps_no_copy_and_a_chat_copy_gets_the_chat_words(self):
        sandbox = os.path.join(self.tmp, "sandbox")
        cai = D.new_learner(syncstate.new_working_copy(sandbox), "Cai", self.at(2))
        first = synccmds.link(cai, self.fake.slug, new=True, surface="chat", now=self.at(3))
        self.assertIsNone(first["before_link"])
        self.assertIn("keep it, so a new chat can find your record", first["when_ready"])
        chat = Tutor(self.fake, self.fake.surface("chat"), home=cai, kind="chat", now=self.at(3))
        self.assertEqual(chat.follow(first)["step"], "ready")
        self.assertEqual(exports(cai, "etta-before-link-"), [])
        self.assertIn(syncstate.read_link(cai)["rec"], entries_in(self.fake))

    def test_two_folders_of_one_learner_linking_new_at_once_give_one_record(self):
        # Both copies of a learner not yet in a page: Dan, studied on two computers.
        dan = D.new_learner(os.path.join(self.tmp, "Dan"), "Dan", self.at(5))
        dan_two = os.path.join(self.tmp, "Dan-two")
        shutil.copytree(dan, dan_two)
        D.note(dan, "On the desk computer.", self.at(6))
        D.note(dan_two, "On the laptop.", self.at(7))
        desk, laptop = self.laptop(dan, self.at(8)), self.laptop(dan_two, self.at(8))
        first_desk = synccmds.link(dan, self.fake.slug, new=True, surface="code", now=self.at(8))
        first_laptop = synccmds.link(dan_two, self.fake.slug, new=True, surface="code", now=self.at(8))
        self.assertEqual(desk.follow(first_desk)["step"], "ready")
        laptop.now = self.at(9)
        self.assertEqual(laptop.follow(first_laptop)["step"], "ready")
        rec = syncstate.read_link(dan)["rec"]
        self.assertEqual(syncstate.read_link(dan_two)["rec"], rec)
        self.assertEqual(sorted(entries_in(self.fake)), sorted([self.rec, rec]))
        self.assertEqual(len(self.fake.calls(surface=laptop.surface.name, kind="write", outcome="refused")), 1)
        self.assertEqual(notes_of(dan_two), ["On the desk computer.", "On the laptop."])
        self.assertEqual(synccmds.status(dan_two)["replays"], 1)
        desk.now = self.at(20)
        self.assertEqual(desk.start()["step"], "ready")
        self.assertSameRecord(dan, dan_two)
        self.assertStoreHolds(dan, name="Dan")

    def test_linking_a_linked_folder_again_goes_on_with_its_link_and_keeps_the_page_link(self):
        link = "https://claude.ai/example/record-page"
        reply = synccmds.link(self.home, self.fake.slug, new=True, page_link=link, now=self.at(2))
        self.assertTrue(reply["already_linked"])
        self.assertEqual(self.computer.follow(reply)["step"], "ready")
        self.assertEqual(synccmds.status(self.home)["page"]["link"], link)
        with self.assertRaises(EttaError) as caught:
            synccmds.link(self.home, "another-page", new=True, now=self.at(3))
        self.assertEqual(caught.exception.code, "E_USAGE")
        self.assertIn("sync unlink", caught.exception.fix)

    def test_sibling_learners_share_the_page_and_never_touch_each_others_record(self):
        ada_head = self.fake.document(syncids.head_path(self.rec))["version"]
        ben = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        tutor = self.laptop(ben, self.at(3))
        self.assertEqual(tutor.follow(synccmds.link(ben, self.fake.slug, new=True, now=self.at(3)))["step"], "ready")
        self.note_and_save(tutor, "Ben studies too.", self.at(4))
        self.assertEqual(self.fake.document(syncids.head_path(self.rec))["version"], ada_head)
        self.assertEqual(sorted(entries_in(self.fake).values()), ["Ada", "Ben"])
        chat = self.phone(choose="Ben")
        self.assertEqual(chat.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))["step"], "ready")
        self.assertEqual(len(chat.asked), 1)
        self.assertEqual(notes_of(chat.home), ["Ben studies too."])
        self.assertEqual(notes_of(self.home), [])
        # Ben's folder cannot join Ada's record.
        with self.assertRaises(EttaError) as caught:
            synccmds.link(ben, self.fake.slug, record=self.rec, now=self.at(5))
        self.assertEqual(caught.exception.code, "E_USAGE")


# --- moves 2 and 7: joining a folder that has history (section 1.4) ---------------------------------------

class Joining(MovesTest):

    def test_a_different_learner_is_refused_before_anything_is_written(self):
        ben = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        D.note(ben, "Ben's own.", self.at(3))
        before = sorted(os.listdir(ben))
        calls = len(self.fake.log)
        with self.assertRaises(EttaError) as caught:
            synccmds.link(ben, self.fake.slug, record=self.rec, now=self.at(4))
        self.assertEqual(caught.exception.code, syncpack.WRONG_RECORD)
        self.assertIn("--new", caught.exception.fix)
        self.assertIn("--home <an empty folder>", caught.exception.fix)
        self.assertIn("never combined", caught.exception.fix)
        self.assertEqual(sorted(os.listdir(ben)), before)
        self.assertEqual(len(self.fake.log), calls)

    def test_the_same_history_is_linked_and_nothing_moves(self):
        twin = self.twin()
        before = carried(twin)
        tutor = self.laptop(twin, self.at(30))
        comparison, last = self.link_record(tutor, expect_ask=False)
        self.assertEqual(comparison["case"], syncjoin.SAME_HISTORY)
        self.assertEqual(carried(twin), before)
        self.assertEqual(exports(twin, "etta-before-link-"), [])
        self.assertEqual(self.fake.calls(surface=tutor.surface.name, kind="write"), [])

    def test_a_folder_behind_takes_the_record_and_is_told_what_was_updated(self):
        twin = self.twin()
        self.note_and_save(self.computer, "Only in the record.", self.at(20))
        tutor = self.laptop(twin, self.at(30))
        comparison, last = self.link_record(tutor, expect_ask=False)
        self.assertEqual(comparison["case"], syncjoin.FOLDER_BEHIND)
        self.assertEqual(notes_of(twin), ["Only in the record."])
        self.assertTrue(tutor.said_text())
        self.assertSameRecord(self.home, twin)

    def test_a_folder_ahead_is_saved_as_the_new_head(self):
        twin = self.twin()
        D.note(twin, "Only in the old folder.", self.at(20))
        tutor = self.laptop(twin, self.at(30))
        comparison, last = self.link_record(tutor, expect_ask=False)
        self.assertEqual(comparison["case"], syncjoin.FOLDER_AHEAD)
        self.assertFalse(synccmds.status(twin)["unsaved"])
        self.assertStoreHolds(twin)
        self.computer.now = self.at(40)
        self.computer.start()
        self.assertEqual(notes_of(self.home), ["Only in the old folder."])

    def both_have_work(self):
        twin = self.twin()
        D.note(twin, "Only in the old folder.", self.at(20))
        self.note_and_save(self.computer, "Only in the record.", self.at(21))
        return twin, self.laptop(twin, self.at(30))

    def test_both_have_work_asks_and_changes_nothing_until_the_learner_chooses(self):
        twin, tutor = self.both_have_work()
        before = carried(twin)
        tutor.follow(synccmds.link(twin, self.fake.slug, record=self.rec, now=self.at(30)))
        reply = synccmds.link(twin, self.fake.slug, record=self.rec, now=self.at(31))
        self.assertTrue(reply["ask"])
        self.assertEqual(reply["case"], syncjoin.BOTH_HAVE_WORK)
        self.assertEqual([item["choice"] for item in reply["choices"]],
                         [syncjoin.COMBINE, syncjoin.KEEP_SHARED, syncjoin.KEEP_FOLDER])
        self.assertIn("a note", reply["say"])
        self.assertEqual(carried(twin), before)
        self.assertIsNone(syncstate.read_link(twin))
        self.assertEqual(exports(twin, "etta-"), [])
        # Asked again, it asks again: nothing was used up.
        self.assertTrue(synccmds.link(twin, self.fake.slug, record=self.rec, now=self.at(32))["ask"])

    def test_both_have_work_combined_keeps_a_copy_and_saves_both(self):
        twin, tutor = self.both_have_work()
        comparison, last = self.link_record(tutor, choose=syncjoin.COMBINE, expect_ask=True)
        self.assertEqual(notes_of(twin), ["Only in the old folder.", "Only in the record."])
        self.assertEqual(len(exports(twin, "etta-before-link-")), 1)
        self.assertFalse(synccmds.status(twin)["unsaved"])
        self.assertStoreHolds(twin)

    def test_both_have_work_keeping_the_shared_record_replaces_the_folder_after_a_copy(self):
        twin, tutor = self.both_have_work()
        self.link_record(tutor, choose=syncjoin.KEEP_SHARED, expect_ask=True)
        self.assertEqual(notes_of(twin), ["Only in the record."])
        copies = exports(twin, "etta-before-link-")
        self.assertEqual(len(copies), 1)
        with zipfile.ZipFile(os.path.join(twin, "exports", copies[0])) as archive:
            self.assertEqual(archive.namelist()[0], transfer.MANIFEST_NAME)
        self.assertSameRecord(self.home, twin)

    def test_both_have_work_keeping_the_folder_replaces_the_shared_record_after_a_copy(self):
        twin, tutor = self.both_have_work()
        self.link_record(tutor, choose=syncjoin.KEEP_FOLDER, expect_ask=True)
        self.assertEqual(notes_of(twin), ["Only in the old folder."])
        self.assertEqual(len(exports(twin, "etta-shared-before-link-")), 1)
        self.assertStoreHolds(twin)
        self.computer.now = self.at(60)
        self.computer.start()
        self.assertSameRecord(self.home, twin)

    def test_no_shared_history_offers_no_combine(self):
        twin = self.twin()
        D.note(twin, "Rebuilt from an old export.", self.at(20))
        rewrite_history(twin)
        self.note_and_save(self.computer, "Only in the record.", self.at(21))
        tutor = self.laptop(twin, self.at(30))
        tutor.follow(synccmds.link(twin, self.fake.slug, record=self.rec, now=self.at(30)))
        reply = synccmds.link(twin, self.fake.slug, record=self.rec, now=self.at(31))
        self.assertEqual(reply["case"], syncjoin.NO_SHARED_HISTORY)
        self.assertEqual([item["choice"] for item in reply["choices"]], [syncjoin.KEEP_SHARED, syncjoin.KEEP_FOLDER])
        with self.assertRaises(EttaError) as caught:
            synccmds.link(twin, self.fake.slug, record=self.rec, choose=syncjoin.COMBINE, now=self.at(32))
        self.assertEqual(caught.exception.code, "E_USAGE")
        self.assertIsNone(syncstate.read_link(twin))
        last = tutor.follow(synccmds.link(twin, self.fake.slug, record=self.rec, choose=syncjoin.KEEP_SHARED,
                                          now=self.at(33)))
        self.assertEqual(last["step"], "ready")
        self.assertSameRecord(self.home, twin)

    def test_a_linked_folder_with_no_history_in_common_is_joined_again_and_asks(self):
        # The record was replaced by a folder of the same learner rebuilt from an old export.
        twin = self.twin()
        D.note(twin, "Rebuilt from an old export.", self.at(20))
        rewrite_history(twin)
        tutor = self.laptop(twin, self.at(30))
        tutor.follow(synccmds.link(twin, self.fake.slug, record=self.rec, now=self.at(30)))
        tutor.follow(synccmds.link(twin, self.fake.slug, record=self.rec, choose=syncjoin.KEEP_FOLDER,
                                   now=self.at(31)))
        # The computer, still linked, cannot put its note on top of that record, nor the record on top of it.
        self.computer.now = self.at(40)
        D.note(self.home, "On the computer.", self.at(40))
        field, last = self.computer.save_recorded()
        self.assertTrue(last["unsaved"])
        self.assertEqual(last["next"], "sync link --slug %s --record %s" % (self.fake.slug, self.rec))
        # The command it names joins the folder again rather than stopping in the same place.
        first = synccmds.link(self.home, self.fake.slug, record=self.rec, now=self.at(41))
        self.assertIn("no history in common", first["joining_again"]["why"])
        self.assertEqual(first["after_ready"], last["next"])
        self.assertIn("On the computer.", notes_of(self.home))
        self.assertEqual(self.computer.follow(first)["step"], "ready")
        reply = synccmds.link(self.home, self.fake.slug, record=self.rec, now=self.at(42))
        self.assertEqual(reply["case"], syncjoin.NO_SHARED_HISTORY)
        self.assertEqual([item["choice"] for item in reply["choices"]], [syncjoin.KEEP_SHARED, syncjoin.KEEP_FOLDER])
        last = self.computer.follow(synccmds.link(self.home, self.fake.slug, record=self.rec,
                                                  choose=syncjoin.KEEP_FOLDER, now=self.at(43)))
        self.assertEqual(last["step"], "ready")
        self.assertEqual(syncstate.read_link(self.home)["rec"], self.rec)
        self.assertStoreHolds(self.home)

    def test_a_relink_after_both_sides_studied_combines_them(self):
        # Move 5 (the computer stops), then study on both sides, then move 7.
        out = synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=self.at(10))
        self.assertTrue(out["unlinked"])
        self.assertFalse(os.path.exists(os.path.join(self.home, syncids.SYNC_DIR)))
        phone = self.phone(when=self.at(60))
        phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))
        self.note_and_save(phone, "Studied on the phone.", self.at(62))
        D.note(self.home, "Studied on the unlinked computer.", self.at(70))
        self.assertIsNone(sync.reply_field(self.home))
        relinked = self.laptop(self.home, self.at(80))
        comparison, last = self.link_record(relinked, choose=syncjoin.COMBINE, expect_ask=True)
        self.assertEqual(comparison["case"], syncjoin.BOTH_HAVE_WORK)
        self.assertEqual(notes_of(self.home), ["Studied on the phone.", "Studied on the unlinked computer."])
        self.assertStoreHolds(self.home)

    def test_a_join_interrupted_is_finished_by_running_the_command_again(self):
        twin, tutor = self.both_have_work()
        tutor.follow(synccmds.link(twin, self.fake.slug, record=self.rec, now=self.at(30)))
        real_complete = sync.complete_join
        with mock.patch.object(sync, "complete_join", side_effect=RuntimeError("the session ended")):
            with self.assertRaises(RuntimeError):
                synccmds.link(twin, self.fake.slug, record=self.rec, choose=syncjoin.COMBINE, now=self.at(31))
        self.assertIsNotNone(syncstate.apply_pending(twin))
        self.assertIs(sync.complete_join, real_complete)
        last = tutor.follow(synccmds.link(twin, self.fake.slug, record=self.rec, choose=syncjoin.COMBINE,
                                          now=self.at(32)))
        self.assertEqual(last["step"], "ready")
        self.assertEqual(syncstate.read_link(twin)["rec"], self.rec)
        self.assertEqual(notes_of(twin), ["Only in the old folder.", "Only in the record."])
        self.assertStoreHolds(twin)

    def test_a_page_without_this_learners_record_starts_it_from_the_folder(self):
        ben = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        D.note(ben, "Ben's own.", self.at(3))
        rec = syncids.record_id(store.load(ben)["created_at"])
        tutor = self.laptop(ben, self.at(4))
        loaded = tutor.follow(synccmds.link(ben, self.fake.slug, record=rec, now=self.at(4)))
        self.assertEqual(loaded["step"], "ready")
        last = tutor.follow(synccmds.link(ben, self.fake.slug, record=rec, now=self.at(5)))
        self.assertEqual(last["step"], "ready")
        self.assertEqual(syncstate.read_link(ben)["rec"], rec)
        self.assertStoreHolds(ben, name="Ben")


# --- move 3: the shared record into an empty folder on a computer ------------------------------------

class CopyOnComputer(MovesTest):

    def test_an_empty_folder_gets_the_whole_record_and_is_linked(self):
        self.note_and_save(self.computer, "Before the copy.", self.at(5))
        target = os.path.join(self.tmp, "Second computer", "Etta")
        tutor = self.laptop(target, self.at(10))
        first = synccmds.link(target, self.fake.slug, record=self.rec, now=self.at(10))
        self.assertEqual(first["when_ready"],
                         "Your whole record is now in %s on this computer as well, and work here is saved to both."
                         % target)
        self.assertEqual(tutor.follow(first)["step"], "ready")
        self.assertEqual(syncstate.read_link(target)["rec"], self.rec)
        self.assertSameRecord(self.home, target)
        self.note_and_save(tutor, "From the second computer.", self.at(20))
        self.computer.now = self.at(30)
        self.computer.start()
        self.assertEqual(notes_of(self.home), ["Before the copy.", "From the second computer."])

    def test_a_folder_holding_other_files_is_never_written_into(self):
        target = os.path.join(self.tmp, "Busy")
        os.makedirs(target)
        with open(os.path.join(target, "letter.txt"), "w") as handle:
            handle.write("not Etta's")
        with self.assertRaises(EttaError) as caught:
            synccmds.link(target, self.fake.slug, record=self.rec, now=self.at(10))
        self.assertEqual(caught.exception.code, "E_NO_HOME")
        self.assertEqual(os.listdir(target), ["letter.txt"])
        with self.assertRaises(EttaError) as caught:
            synccmds.link(os.path.join(self.tmp, "Empty"), self.fake.slug, record=self.rec,
                          choose=syncjoin.COMBINE, now=self.at(10))
        self.assertEqual(caught.exception.code, "E_USAGE")


# --- moves 4, 5 and 6: unlinking ------------------------------------------------------------------------

class Unlinking(MovesTest):

    def unlink_all(self, tutor, keep):
        """`sync unlink` as a tutor plays it: the save to "ready" if one is printed, then again."""
        out = synccmds.unlink(tutor.home, keep=keep, now=tutor.now)
        if "step" in out:
            self.assertEqual(out["after_ready"], "sync unlink --keep %s" % keep)
            tutor.follow(out)
            out = synccmds.unlink(tutor.home, keep=keep, now=tutor.now)
        self.assertTrue(out["unlinked"])
        self.assertFalse(os.path.exists(os.path.join(tutor.home, syncids.SYNC_DIR)))
        self.assertTrue(store.is_home(tutor.home))
        return out

    def test_shared_only_to_folder_only_is_a_copy_then_an_unlink(self):
        target = os.path.join(self.tmp, "Kept")
        tutor = self.laptop(target, self.at(10))
        tutor.follow(synccmds.link(target, self.fake.slug, record=self.rec, now=self.at(10)))
        documents = dict((path, doc["version"]) for path, doc in self.fake.documents("etta/").items())
        out = self.unlink_all(tutor, synccmds.KEEP_FOLDER)
        self.assertIsNone(out["lacking"])
        self.assertEqual(out["say"], "Your record is now in %s and no longer linked. The page 'Etta learner record' "
                                     "still holds the shared record. If you studied on another device after this "
                                     "sitting began, that work is on the page and not in this folder: bring it over "
                                     "before you delete the page. Otherwise you can delete it from your artifacts "
                                     "when you no longer want it." % target)
        self.assertEqual(dict((path, doc["version"]) for path, doc in self.fake.documents("etta/").items()), documents)
        self.assertSameRecord(self.home, target)
        self.assertIsNone(sync.reply_field(target))

    def test_both_to_folder_only_saves_first(self):
        self.computer.now = self.at(10)
        D.note(self.home, "Saved before unlinking.", self.at(10))
        out = self.unlink_all(self.computer, synccmds.KEEP_FOLDER)
        self.assertIsNone(out["lacking"])
        self.assertStoreHolds(self.home)

    def test_an_unlink_whose_save_cannot_be_made_says_what_the_record_lacks(self):
        self.note_and_save(self.computer, "Saved on Monday.", self.at(5))
        D.note(self.home, "Written when the store was full.", self.at(6, days=1))
        self.computer.surface.refuse("quota", times=10)
        self.computer.now = self.at(7, days=1)
        out = self.unlink_all(self.computer, synccmds.KEEP_FOLDER)
        day = "January %d" % self.at(5).day
        self.assertIn("This folder has a note on", out["say"])
        self.assertIn("your shared record stops at the note written on %s" % day, out["say"])
        self.assertEqual(notes_of(self.home), ["Saved on Monday.", "Written when the store was full."])

    def test_an_unlink_whose_save_cannot_be_made_names_a_corrected_lesson_page_as_the_last_thing_saved(self):
        # C411: `lesson notes` saves an event of its own, which was worded "the last change saved".
        home = self.home
        for minute, call in ((2, lambda state: D.lessons.start(home, state, D.CUR, "alg_001", self.at(2))),
                             (3, lambda state: D.lessons.done(home, state, D.CUR, "alg_001", self.at(3),
                                                              notes_text="The page.")),
                             (5, lambda state: D.lessons.rewrite_notes(home, state, D.CUR, "alg_001", self.at(5),
                                                                       "The corrected page."))):
            D.stamp(home, call(store.load(home)).get("dirty"), self.at(minute))
        self.computer.now = self.at(5)
        self.assertEqual(self.computer.save_recorded()[1]["step"], "ready")
        D.note(home, "Written when the store was full.", self.at(6, days=1))
        self.computer.surface.refuse("quota", times=10)
        self.computer.now = self.at(7, days=1)
        out = self.unlink_all(self.computer, synccmds.KEEP_FOLDER)
        self.assertIn("your shared record stops at the lesson page corrected on January %d" % self.at(5).day,
                      out["say"])

    def test_both_to_shared_only_says_the_folder_is_a_snapshot(self):
        # C366: the sentence is given only once `sync verify` has checked the head this folder is
        # based on, so the move is played as references/sync-moves.md now tells it: the closing save,
        # the check, then the unlink. (This test used to unlink with no check at all.)
        self.computer.now = self.at(10)
        self.assertEqual(self.computer.closing()["step"], "ready")
        self.assertEqual(self.computer.verify()["step"], "ready")
        out = self.unlink_all(self.computer, synccmds.KEEP_SHARED)
        self.assertEqual(out["say"], "Your shared record holds everything up to now. This folder is no longer "
                                     "linked; it is a snapshot as of today, which you can keep as a backup or delete.")
        self.assertNotIn("only_here", out)

    def assertKeepTheFolder(self, out):
        """The words of an unlink that could not vouch for the shared record: keep the folder."""
        self.assertIsNone(out["lacking"])
        self.assertNotIn("holds everything", out["say"])
        self.assertNotIn("or delete", out["say"])
        self.assertNotIn("only_here", out)
        self.assertIn("This folder is no longer linked.", out["say"])
        self.assertIn("keep this folder", out["say"])

    def test_shared_only_without_a_check_of_the_record_never_says_the_folder_may_be_deleted(self):
        # C366: every document of the record is gone from the store, and nothing read it.
        self.note_and_save(self.computer, "Saved twice.", self.at(5))
        for path in list(self.fake.documents("etta/")):
            self.fake.remove_document(path)
        self.computer.now = self.at(10)
        calls = len(self.fake.calls())
        out = synccmds.unlink(self.home, keep=synccmds.KEEP_SHARED, now=self.at(10))
        self.assertTrue(out["unlinked"])
        self.assertEqual(len(self.fake.calls()), calls)
        self.assertKeepTheFolder(out)
        self.assertEqual(out["say"], synccmds._SAY_SHARED_NOT_CONFIRMED)

    def test_a_check_of_an_older_save_does_not_vouch_for_the_record(self):
        self.computer.now = self.at(5)
        self.assertEqual(self.computer.verify()["step"], "ready")
        self.note_and_save(self.computer, "Saved after the check.", self.at(6))
        self.computer.now = self.at(10)
        self.assertKeepTheFolder(self.unlink_all(self.computer, synccmds.KEEP_SHARED))

    def checked(self, home):
        base = syncstate.read_base(home)
        return synccmds._record_checked(home, base, syncstate.scan(home, base=base))

    def test_a_check_that_ended_in_a_repair_does_not_vouch_until_the_record_is_checked_again(self):
        D.chart(self.home, "kept", "a chart", self.at(3))
        self.note_and_save(self.computer, "With a chart.", self.at(4))
        head = head_of(self.fake, self.rec)
        self.fake.remove_document(syncids.slot_path(self.rec, head["parts"][partkeys.CHARTS]["slots"][0][0]))
        self.computer.now = self.at(6)
        self.assertEqual(self.computer.verify()["step"], "ready")
        self.assertTrue([step for step in self.computer.steps if (step.get("verify") or {}).get("repair")])
        self.assertFalse(self.checked(self.home))
        self.assertEqual(self.computer.verify()["say"], "Every part of your shared record passed its check.")
        self.assertTrue(self.checked(self.home))

    def test_a_check_that_found_a_part_it_could_not_repair_does_not_vouch_for_the_record(self):
        D.chart(self.home, "kept", "a chart", self.at(3))
        self.note_and_save(self.computer, "With a chart.", self.at(4))
        head = head_of(self.fake, self.rec)
        self.fake.remove_document(syncids.slot_path(self.rec, head["parts"][partkeys.CHARTS]["slots"][0][0]))
        phone = self.phone(when=self.at(10))
        phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))
        last = phone.verify()
        self.assertEqual(last["step"], "ready")
        self.assertEqual([item["key"] for item in last["verify"]["parts"]["failed"]], [partkeys.CHARTS])
        self.assertIsNone(last["verify"]["repair"])
        # Even with the folder's own mark of the damaged part taken away, the check's result stands.
        syncstate.set_not_held(phone.home, [])
        self.assertFalse(self.checked(phone.home))
        out = synccmds.unlink(phone.home, keep=synccmds.KEEP_SHARED, now=self.at(11))
        if "step" in out:
            phone.follow(out)
            out = synccmds.unlink(phone.home, keep=synccmds.KEEP_SHARED, now=self.at(11))
        self.assertNotIn("holds everything", out["say"])
        self.assertNotIn("or delete", out["say"])

    def test_a_part_this_folder_was_told_is_damaged_does_not_let_it_be_called_a_snapshot(self):
        # C366, third trigger: the folder's own base.json says a part failed its check on load.
        self.computer.now = self.at(5)
        self.assertEqual(self.computer.closing()["step"], "ready")
        self.assertEqual(self.computer.verify()["step"], "ready")
        key = sorted(key for key in head_of(self.fake, self.rec)["parts"] if key != partkeys.CORE)[0]
        syncstate.set_not_held(self.home, [key])
        self.assertKeepTheFolder(synccmds.unlink(self.home, keep=synccmds.KEEP_SHARED, now=self.at(6)))

    def test_files_kept_on_this_device_only_are_named_and_the_folder_is_not_called_deletable(self):
        # C366, with no fault anywhere: files over the size the shared record carries stay in
        # the folder, so the folder is not a copy that may simply be deleted.
        os.makedirs(os.path.join(self.home, "projects", "alg_p01"))
        with open(os.path.join(self.home, "projects", "alg_p01", "my-report.pdf"), "wb") as handle:
            handle.write(b"r" * (C.PROJECT_FILE_MAX_BYTES + 1))
        with open(os.path.join(self.home, "big-photo.raw"), "wb") as handle:
            handle.write(b"x" * (C.OTHER_FILE_MAX_BYTES + 1))
        self.computer.now = self.at(10)
        self.assertEqual(self.computer.closing()["step"], "ready")
        self.assertEqual(self.computer.verify()["step"], "ready")
        status = synccmds.status(self.home, now=self.at(11))
        self.assertFalse(status["unsaved"])
        kept_here = sorted(item["path"] for item in status["kept_here"])
        self.assertEqual(kept_here, ["big-photo.raw", "projects/alg_p01/my-report.pdf"])
        out = self.unlink_all(self.computer, synccmds.KEEP_SHARED)
        self.assertIsNone(out["lacking"])
        self.assertEqual(out["only_here"], kept_here)
        self.assertNotIn("holds everything up to now", out["say"])
        self.assertNotIn("or delete", out["say"])
        for path in kept_here:
            self.assertIn(path, out["say"])
        self.assertIn("2 files are kept in this folder only", out["say"])
        self.assertIn("Deleting this folder deletes them", out["say"])
        self.assertIn("holds everything else up to now", out["say"])
        # Keeping the folder is not an invitation to delete anything, so it says nothing new.
        self.assertTrue(os.path.isfile(os.path.join(self.home, "big-photo.raw")))

    def test_keeping_the_shared_record_when_its_save_failed_writes_the_work_to_a_sitting_file(self):
        self.note_and_save(self.computer, "Saved.", self.at(5))
        D.note(self.home, "Not saved.", self.at(6))
        self.computer.surface.refuse("quota", times=10)
        self.computer.now = self.at(7)
        out = self.unlink_all(self.computer, synccmds.KEEP_SHARED)
        self.assertEqual(len(out["files"]), 1)
        self.assertTrue(out["files"][0].startswith("exports/etta-sitting-"))
        self.assertIn(out["files"][0], out["say"])
        # Later, on a copy of the record, the sitting file brings the work back.
        self.computer.surface.clear_faults()
        target = os.path.join(self.tmp, "Later")
        tutor = self.laptop(target, self.at(60))
        tutor.follow(synccmds.link(target, self.fake.slug, record=self.rec, now=self.at(60)))
        last = tutor.follow(synccmds.adopt(target, os.path.join(self.home, out["files"][0]), now=self.at(61)))
        self.assertEqual(last["step"], "ready")
        self.assertEqual(notes_of(target), ["Not saved.", "Saved."])
        self.assertStoreHolds(target)

    def test_an_unlink_given_up_after_its_save_tries_the_save_again_later(self):
        D.note(self.home, "First attempt.", self.at(5))
        self.computer.now = self.at(5)
        first = synccmds.unlink(self.home, keep=synccmds.KEEP_FOLDER, now=self.at(5))
        self.assertEqual(self.computer.follow(first)["step"], "ready")
        # The learner changed their mind and studied on; a later unlink saves the new work first.
        self.note_and_save(self.computer, "Studied on.", self.at(60))
        D.note(self.home, "Just before unlinking.", self.at(70))
        self.computer.now = self.at(70)
        out = self.unlink_all(self.computer, synccmds.KEEP_FOLDER)
        self.assertIsNone(out["lacking"])
        self.assertStoreHolds(self.home)

    def test_unlinking_a_folder_that_is_not_linked_changes_nothing(self):
        ben = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        before = sorted(os.listdir(ben))
        out = synccmds.unlink(ben, now=self.at(3))
        self.assertFalse(out["unlinked"])
        self.assertEqual(sorted(os.listdir(ben)), before)


# --- move 8, sitting files and exports brought back (section 7.4) -----------------------------------------

class BringingBack(MovesTest):

    def test_an_export_from_trial_mode_becomes_a_shared_record(self):
        trial = D.new_learner(os.path.join(self.tmp, "Trial"), "Eve", self.at(2))
        D.note(trial, "Studied in trial mode.", self.at(3))
        zip_path = os.path.join(self.tmp, "eve-export.zip")
        transfer.export_zip(trial, zip_path, now=self.at(4))
        fresh = D.new_learner(os.path.join(self.tmp, "Eve-computer"), "Eve", self.at(5))
        imported = transfer.import_zip(fresh, zip_path, now=self.at(5), cur=D.CUR)
        D.stamp(fresh, imported["dirty"][-2:], self.at(5))
        tutor = self.laptop(fresh, self.at(6))
        self.assertEqual(tutor.follow(synccmds.link(fresh, self.fake.slug, new=True, now=self.at(6)))["step"],
                         "ready")
        reader = self.assertStoreHolds(fresh, name="Eve")
        self.assertEqual(notes_of(reader.home), ["Studied in trial mode."])

    def test_an_export_of_the_same_learner_joins_as_the_shared_record_would(self):
        twin = self.twin()
        self.note_and_save(self.computer, "Only in the record.", self.at(5))
        zip_path = os.path.join(self.tmp, "ada-export.zip")
        transfer.export_zip(twin, zip_path, now=self.at(6))
        # An import counts as no study, so the imported copy shares the record's history.
        fresh = D.new_learner(os.path.join(self.tmp, "Imported"), "Ada", self.at(7))
        imported = transfer.import_zip(fresh, zip_path, now=self.at(7), cur=D.CUR)
        D.stamp(fresh, imported["dirty"][-2:], self.at(7))
        tutor = self.laptop(fresh, self.at(8))
        comparison, last = self.link_record(tutor, expect_ask=False)
        self.assertEqual(comparison["case"], syncjoin.FOLDER_BEHIND)
        self.assertIn("Only in the record.", notes_of(fresh))

    def test_a_sitting_file_from_a_full_store_in_a_chat_is_adopted_later_on_the_computer(self):
        phone = self.phone()
        phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))
        D.note(phone.home, "Studied on the bus.", self.at(65))
        phone.surface.refuse("quota", times=5)
        phone.now = self.at(66)
        field, last = phone.save_recorded()
        self.assertTrue(last.get("unsaved"))
        kept = os.path.join(self.tmp, os.path.basename(last["sitting_file"]))
        shutil.copyfile(last["sitting_file"], kept)
        phone.surface.reset_sandbox(phone.home)
        self.computer.now = self.at(120)
        reply = synccmds.adopt(self.home, kept, now=self.at(120))
        self.assertEqual(reply["adopted"]["kind"], "sitting")
        self.assertEqual(reply["adopted"]["events"], 1)
        self.assertEqual(self.computer.follow(reply)["step"], "ready")
        self.assertEqual(notes_of(self.home), ["Studied on the bus."])
        self.assertIn("Added to your record", self.computer.said_text())
        self.assertEqual(syncstate.aside_dirs(self.home), [])
        self.assertStoreHolds(self.home)

    def test_the_sitting_file_command_writes_only_what_the_record_lacks(self):
        out = synccmds.sitting_file(self.home, now=self.at(2))
        self.assertIsNone(out["file"])
        self.assertIn("already in your shared record", out["say"])
        D.note(self.home, "Since the save.", self.at(3))
        out = synccmds.sitting_file(self.home, now=self.at(4))
        self.assertEqual(out["kind"], "sitting")
        self.assertEqual(out["events"], 1)
        self.assertTrue(out["path"].startswith("exports/etta-sitting-"))
        self.assertIn("Please download this file now", out["say"])

    def test_an_export_of_the_same_learner_with_work_the_record_lacks_is_adopted(self):
        twin = self.twin()
        D.note(twin, "Only in the export.", self.at(5))
        zip_path = os.path.join(self.tmp, "ada.zip")
        transfer.export_zip(twin, zip_path, now=self.at(6))
        reply = synccmds.adopt(self.home, zip_path, now=self.at(7))
        self.assertEqual(reply["adopted"]["case"], syncjoin.FOLDER_BEHIND)
        self.computer.now = self.at(7)
        self.assertEqual(self.computer.follow(reply)["step"], "ready")
        self.assertEqual(notes_of(self.home), ["Only in the export."])
        self.assertStoreHolds(self.home)

    def test_an_export_when_both_have_work_asks_then_combines(self):
        twin = self.twin()
        D.note(twin, "Only in the export.", self.at(5))
        zip_path = os.path.join(self.tmp, "ada.zip")
        transfer.export_zip(twin, zip_path, now=self.at(6))
        self.note_and_save(self.computer, "Only in the record.", self.at(7))
        reply = synccmds.adopt(self.home, zip_path, now=self.at(8))
        self.assertTrue(reply["ask"])
        self.assertIn("the export", reply["say"])
        self.assertFalse(os.path.exists(syncstate.incoming_dir(self.home)))
        self.assertEqual(reply["choices"][0]["then"], "sync adopt --file %s --choose combine" % zip_path)
        reply = synccmds.adopt(self.home, zip_path, choose=syncjoin.COMBINE, now=self.at(9))
        self.computer.now = self.at(9)
        self.assertEqual(self.computer.follow(reply)["step"], "ready")
        self.assertEqual(notes_of(self.home), ["Only in the export.", "Only in the record."])
        self.assertStoreHolds(self.home)

    def test_another_learners_files_and_a_json_export_are_refused_with_nothing_written(self):
        ben = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        D.note(ben, "Ben's.", self.at(3))
        zip_path = os.path.join(self.tmp, "ben.zip")
        transfer.export_zip(ben, zip_path, now=self.at(4))
        before = carried(self.home)
        with self.assertRaises(EttaError) as caught:
            synccmds.adopt(self.home, zip_path, now=self.at(5))
        self.assertEqual(caught.exception.code, syncpack.WRONG_RECORD)
        D.link_new(ben, self.fake.slug, "computer", self.at(5))
        D.note(ben, "Ben's unsaved.", self.at(6))
        sitting = synccmds.sitting_file(ben, now=self.at(7))
        with self.assertRaises(EttaError) as caught:
            synccmds.adopt(self.home, sitting["file"], now=self.at(8))
        self.assertEqual(caught.exception.code, syncpack.WRONG_RECORD)
        old = os.path.join(self.tmp, "old-export.json")
        with open(old, "w") as handle:
            json.dump({"app": "Etta", "kind": "skill-export", "export_version": 3}, handle)
        with self.assertRaises(EttaError) as caught:
            synccmds.adopt(self.home, old, now=self.at(9))
        # C165: until 1.15 the fix said to `init` a folder and `import` this file there. The
        # import no longer reads a one-file JSON export, so the file is refused as what it
        # is to this version, no export at all, and the tutor is not sent to a command that
        # would refuse it too.
        self.assertEqual(caught.exception.code, "E_BAD_FILE")
        self.assertIn("neither a sitting file nor an export", caught.exception.message)
        self.assertNotIn("import", caught.exception.fix)
        self.assertIn("Nothing was changed", caught.exception.fix)
        self.assertEqual(carried(self.home), before)
        self.assertEqual(syncstate.aside_dirs(self.home), [])
        self.assertFalse(os.path.exists(syncstate.incoming_dir(self.home)))

    # --- C019: whose sitting file it is ---------------------------------------------------------------

    def someone_with_a_record(self, name, started):
        """Another person's Etta folder, linked to a record in a page of their own (another Claude
        account) and saved once. Returns (the folder, their tutor)."""
        page = FakeStore()
        self.addCleanup(page.close)
        home = D.new_learner(os.path.join(self.tmp, name), name, started)
        D.link_new(home, page.slug, "computer", started)
        tutor = Tutor(page, page.default, home=home, now=started + timedelta(minutes=1))
        self.assertEqual(tutor.next()["step"], "ready")
        return home, tutor

    def sitting_file_of(self, home, text, when):
        """A note the folder's shared record lacks, in a sitting file kept outside the folder."""
        D.note(home, text, when)
        out = synccmds.sitting_file(home, now=when + timedelta(minutes=1))
        self.assertEqual(out["kind"], "sitting")
        kept = os.path.join(self.tmp, "%s-%s" % (os.path.basename(home), out["path"].split("/")[-1]))
        shutil.copyfile(out["file"], kept)
        return kept

    def test_the_same_learner_s_sitting_file_from_another_device_is_adopted_without_a_question(self):
        # A laptop holding the same record makes the file; the computer has studied and saved
        # since. The computer's history still holds the line the file goes on from.
        laptop = self.laptop(os.path.join(self.tmp, "Laptop"), self.at(2))
        self.assertEqual(laptop.start(slug=self.fake.slug, record=self.rec)["step"], "ready")
        kept = self.sitting_file_of(laptop.home, "Studied on the laptop.", self.at(3))
        self.note_and_save(self.computer, "Studied on the computer.", self.at(5))
        reply = synccmds.adopt(self.home, kept, now=self.at(6))
        self.computer.now = self.at(6)
        self.assertEqual(self.computer.follow(reply)["step"], "ready")
        self.assertEqual(notes_of(self.home), ["Studied on the computer.", "Studied on the laptop."])
        self.assertStoreHolds(self.home)

    def test_a_folder_that_has_not_loaded_the_newest_work_is_sent_to_load_first_and_is_then_asked_nothing(self):
        # The phone saved once and was then refused. Its file goes on from the save the computer
        # has not loaded yet, so the computer's folder lacks that event for an ordinary reason,
        # which the engine cannot see without the store: the fix sends the tutor to load first.
        phone = self.phone()
        phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))
        self.note_and_save(phone, "Saved from the bus.", self.at(62))
        D.note(phone.home, "Studied on the bus.", self.at(65))
        phone.surface.refuse("quota", times=5)
        phone.now = self.at(66)
        field, last = phone.save_recorded()
        self.assertTrue(last.get("unsaved"))
        kept = os.path.join(self.tmp, os.path.basename(last["sitting_file"]))
        shutil.copyfile(last["sitting_file"], kept)
        with self.assertRaises(EttaError) as caught:
            synccmds.adopt(self.home, kept, now=self.at(120))
        self.assertEqual(caught.exception.code, syncpack.WRONG_RECORD)
        self.assertIn("Load the record again first, as at the start of a sitting (`sync next --start` and its steps "
                      "to \"ready\"), and run the same `sync adopt` command again", caught.exception.fix)
        self.assertEqual(syncstate.aside_dirs(self.home), [])
        self.computer.now = self.at(121)
        self.assertEqual(self.computer.start()["step"], "ready")
        reply = synccmds.adopt(self.home, kept, now=self.at(122))
        self.computer.now = self.at(122)
        self.assertEqual(self.computer.follow(reply)["step"], "ready")
        self.assertEqual(notes_of(self.home), ["Saved from the bus.", "Studied on the bus."])
        self.assertStoreHolds(self.home)

    def test_a_sitting_file_of_a_learner_who_started_in_the_same_second_is_stopped_until_the_learner_says(self):
        # Ben started his own record, in his own account, in the very second Ada started hers,
        # so both have one record id. His file is offered in Ada's folder by mistake.
        ben, _tutor = self.someone_with_a_record("Ben", self.start)
        self.assertEqual(store.load(ben)["created_at"], store.load(self.home)["created_at"])
        kept = self.sitting_file_of(ben, "Ben prefers accounting examples.", self.at(3))
        self.note_and_save(self.computer, "Ada likes diagrams.", self.at(5))
        before = carried(self.home)
        head = head_of(self.fake, self.rec)
        step = syncstate.read_step(self.home)
        with self.assertRaises(EttaError) as caught:
            synccmds.adopt(self.home, kept, now=self.at(6))
        refusal = caught.exception.to_dict()
        self.assertEqual(list(refusal), ["ok", "code", "message", "fix", "say"])
        self.assertEqual(refusal["code"], syncpack.WRONG_RECORD)
        self.assertIn("may belong to a different learner", refusal["message"])
        self.assertTrue(refusal["fix"].startswith("Nothing was changed. Load the record again first"), refusal["fix"])
        self.assertIn("ask the learner the question under `say`, and wait for their own answer", refusal["fix"])
        self.assertIn("run the same `sync adopt` command again with `--same-learner` added", refusal["fix"])
        self.assertIn("Is this file from your own Etta sessions?", refusal["say"])
        self.assertNotIn("Ben", json.dumps(refusal), "nothing of the other learner's is quoted")
        # nothing was written, in the folder or in the record
        self.assertEqual(carried(self.home), before)
        self.assertEqual(syncstate.aside_dirs(self.home), [])
        self.assertEqual(syncstate.read_step(self.home), step)
        self.assertEqual(head_of(self.fake, self.rec), head)
        self.assertEqual(notes_of(self.home), ["Ada likes diagrams."])

    def test_a_sitting_file_the_learner_says_is_theirs_is_adopted(self):
        # The same two folders. Whether the file is Ada's own (her record replaced since by one
        # that went another way) or Ben's cannot be told from the files, so her yes decides.
        ben, _tutor = self.someone_with_a_record("Ben", self.start)
        kept = self.sitting_file_of(ben, "Wants more word problems.", self.at(3))
        with self.assertRaises(EttaError):
            synccmds.adopt(self.home, kept, now=self.at(6))
        reply = synccmds.adopt(self.home, kept, same_learner=True, now=self.at(7))
        self.assertEqual(reply["adopted"], {"kind": "sitting", "file": kept, "events": 1})
        self.computer.now = self.at(7)
        self.assertEqual(self.computer.follow(reply)["step"], "ready")
        self.assertEqual(notes_of(self.home), ["Wants more word problems."])
        self.assertIn("Added to your record", self.computer.said_text())
        self.assertStoreHolds(self.home)

    def test_a_sitting_file_of_a_learner_who_started_a_second_later_is_refused_whatever_is_said(self):
        ben, _tutor = self.someone_with_a_record("Ben", self.start + timedelta(seconds=1))
        kept = self.sitting_file_of(ben, "Ben's.", self.at(3))
        before = carried(self.home)
        for said in (False, True):
            with self.assertRaises(EttaError) as caught:
                synccmds.adopt(self.home, kept, same_learner=said, now=self.at(6))
            refusal = caught.exception.to_dict()
            self.assertEqual(refusal["code"], syncpack.WRONG_RECORD)
            self.assertEqual(list(refusal), ["ok", "code", "message", "fix"], "nothing to ask the learner")
            self.assertIn("belongs to a different learner's record", refusal["message"])
            self.assertNotIn("--same-learner", refusal["fix"])
        self.assertEqual(carried(self.home), before)
        self.assertEqual(syncstate.aside_dirs(self.home), [])

    def test_the_learner_s_word_is_not_taken_for_an_export(self):
        # An export carries its whole history, so the engine compares the two itself: one that
        # shares no line with this folder already stops and asks which to keep, and offers no
        # combining (test_no_shared_history_offers_no_combine).
        twin = self.twin()
        zip_path = os.path.join(self.tmp, "ada.zip")
        transfer.export_zip(twin, zip_path, now=self.at(6))
        before = carried(self.home)
        with self.assertRaises(EttaError) as caught:
            synccmds.adopt(self.home, zip_path, same_learner=True, now=self.at(7))
        self.assertEqual(caught.exception.code, "E_USAGE")
        self.assertIn("--same-learner is for a sitting file", caught.exception.message)
        self.assertTrue(caught.exception.fix.endswith("Nothing was changed."), caught.exception.fix)
        self.assertEqual(carried(self.home), before)


# --- sync verify ------------------------------------------------------------------------------------------

class Verifying(MovesTest):

    def damage(self, key):
        head = head_of(self.fake, self.rec)
        path = syncids.slot_path(self.rec, head["parts"][key]["slots"][0][0])
        found = self.fake.document(path)
        data = dict(found["data"])
        data["blob"] = ("A" if data["blob"][0] != "A" else "B") + data["blob"][1:]
        self.fake.put_document(path, data, version=found["version"])
        return head["parts"][key]

    def test_a_sound_record_passes_and_its_measured_use_goes_to_status(self):
        self.note_and_save(self.computer, "A note.", self.at(5))
        self.computer.now = self.at(6)
        last = self.computer.verify()
        self.assertEqual(last["step"], "ready")
        report = last["verify"]
        self.assertEqual(report["parts"]["checked"], report["parts"]["passed"])
        self.assertEqual(report["parts"]["failed"], [])
        self.assertEqual(report["strays"], {"found": 0, "adoptable": 0})
        self.assertEqual(last["say"], "Every part of your shared record passed its check.")
        self.assertEqual(report["documents"], self.fake.usage()["documents"])
        use = synccmds.status(self.home)["store_use"]
        self.assertTrue(use["measured"])
        self.assertEqual(use["documents"], self.fake.usage()["documents"])
        # A chat makes the same check with its generic reads.
        phone = self.phone(when=self.at(10))
        phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))
        self.assertEqual(phone.verify()["say"], "Every part of your shared record passed its check.")
        self.assertNotIn("code_tool", phone.steps[-2])

    def test_a_part_this_device_cannot_unpack_is_not_said_to_have_passed(self):
        # C017: on a Python without lzma an xz part cannot be checked; it did not pass.
        self.note_and_save(self.computer, "A note.", self.at(5))
        self.computer.now = self.at(6)
        with mock.patch.object(syncpack, "lzma", None):
            last = self.computer.verify()
        self.assertEqual(last["step"], "ready")
        parts = last["verify"]["parts"]
        self.assertEqual(parts["failed"], [])
        self.assertEqual(len(parts["unchecked"]), parts["checked"] - parts["passed"])
        self.assertTrue(parts["unchecked"])
        self.assertNotIn("Every part", last["say"])
        self.assertIn("could not be checked on this device", last["say"])
        self.assertIn("no lzma module", last["say"])
        for item in parts["unchecked"]:
            self.assertIn(item["what"], last["say"])
        self.assertNotIn("didn't pass", last["say"], "a part that could not be read is not called damaged")
        self.assertIsNone(last["verify"]["repair"])
        # With lzma back, the same record passes whole.
        self.assertEqual(self.computer.verify()["say"], "Every part of your shared record passed its check.")

    def test_stray_documents_are_listed_and_adopted_by_the_next_commit(self):
        stray = "s" + "q" * 9
        self.fake.put_document(syncids.slot_path(self.rec, stray),
                               {"etta": 1, "rec": self.rec, "key": "core", "base": 0, "blob": ""})
        self.computer.now = self.at(5)
        last = self.computer.verify()
        self.assertEqual(last["verify"]["strays"], {"found": 1, "adoptable": 1})
        self.assertIn("leftover document", last["say"])
        self.assertEqual([item["slot"] for item in syncload.read_strays(self.home)["strays"]], [stray])
        self.note_and_save(self.computer, "The next save.", self.at(6))
        self.assertIn(stray, [item[0] for item in head_of(self.fake, self.rec)["free"]])
        self.assertEqual(self.computer.verify()["verify"]["strays"]["found"], 0)

    def test_a_damaged_part_this_folder_holds_intact_is_repaired(self):
        D.chart(self.home, "kept", "a chart", self.at(3))
        self.note_and_save(self.computer, "With a chart.", self.at(4))
        self.note_and_save(self.computer, "Free slots can now be reused.", self.at(5))
        self.assertTrue(syncpack.reusable_slots(head_of(self.fake, self.rec)))
        old = self.damage(partkeys.CHARTS)
        self.computer.now = self.at(6)
        last = self.computer.verify()
        self.assertEqual(last["step"], "ready")
        first = [step for step in self.computer.steps if step.get("verify")][0]
        self.assertEqual(first["step"], "write")
        self.assertEqual(first["verify"]["parts"]["failed"][0]["key"], partkeys.CHARTS)
        self.assertEqual(first["verify"]["repair"]["keys"], [partkeys.CHARTS])
        self.assertTrue(all(item["expect_version"] == "new" for item in first["verify"]["repair"]["documents"]
                            if item["path"] != syncids.head_path(self.rec)))
        self.assertIn("so I'm saving a fresh copy", first["say"])
        head = head_of(self.fake, self.rec)
        self.assertNotEqual(head["parts"][partkeys.CHARTS]["pid"], old["pid"])
        self.assertEqual(head["parts"][partkeys.CHARTS]["sha"], old["sha"])
        self.assertIn(old["slots"][0], [item[:2] for item in head["free"]])
        self.assertEqual(self.computer.verify()["say"], "Every part of your shared record passed its check.")
        reader = self.assertStoreHolds(self.home)
        self.assertNotIn("didn't pass its check", reader.said_text())

    def test_a_missing_slot_is_left_out_of_free_and_no_version_is_assumed(self):
        D.chart(self.home, "kept", "a chart", self.at(3))
        self.note_and_save(self.computer, "With a chart.", self.at(5))
        old = head_of(self.fake, self.rec)["parts"][partkeys.CHARTS]
        self.fake.remove_document(syncids.slot_path(self.rec, old["slots"][0][0]))
        self.computer.now = self.at(6)
        last = self.computer.verify()
        self.assertEqual(last["step"], "ready")
        head = head_of(self.fake, self.rec)
        self.assertNotIn(old["slots"][0][0], [item[0] for item in head["free"]])
        self.assertEqual(self.computer.verify()["verify"]["parts"]["failed"], [])

    def test_a_folder_with_unsaved_work_does_not_repair_and_says_why(self):
        D.chart(self.home, "kept", "a chart", self.at(3))
        self.note_and_save(self.computer, "With a chart.", self.at(5))
        self.damage(partkeys.CHARTS)
        D.note(self.home, "Not saved yet.", self.at(6))
        self.computer.now = self.at(7)
        writes = len(self.fake.calls(kind="write"))
        last = self.computer.verify()
        self.assertEqual(last["step"], "ready")
        self.assertIsNone(last["verify"]["repair"])
        self.assertIn("save them with `sync next` first", last["say"])
        self.assertEqual(len(self.fake.calls(kind="write")), writes)

    def test_a_head_that_moved_during_the_check_starts_the_listing_again(self):
        D.chart(self.home, "kept", "a chart", self.at(3))
        self.note_and_save(self.computer, "With a chart.", self.at(5))
        path = syncids.slot_path(self.rec, head_of(self.fake, self.rec)["parts"][partkeys.CHARTS]["slots"][0][0])
        sound = self.fake.document(path)
        phone = self.phone(when=self.at(10))
        phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))
        D.note(phone.home, "Saved during the check.", self.at(11))
        field = sync.reply_field(phone.home, recorded=True, now=self.at(11))
        self.damage(partkeys.CHARTS)
        done = []

        def phone_saves_before_the_head_is_read_again(step):
            # C364: a Claude Code step names the document in the tool's arguments only (this read
            # step.get("path")).
            if step.get("op") == "get" and step["code_args"]["path"] == syncids.head_path(self.rec) and not done:
                done.append(step)
                # What looked like damage was a save landing: the part is sound again and the head moved.
                self.fake.put_document(path, sound["data"], version=sound["version"])
                phone.follow(dict(field["step"], home=phone.home))

        self.computer.before_call = phone_saves_before_the_head_is_read_again
        self.computer.now = self.at(12)
        last = self.computer.verify()
        self.assertEqual(len(done), 1)
        self.assertEqual(last["step"], "ready")
        self.assertEqual(last["verify"]["rounds"], 2)
        self.assertEqual(last["verify"]["parts"]["failed"], [])
        self.assertIsNone(last["verify"]["repair"])


# --- work recorded into a part this device does not hold (C016) -------------------------------------------

class HistoryNotUploaded(MovesTest):
    """C016, the shared record's half. A history week that fails its check on load is marked not
    held, and saves leave that part of the record as it is: what this device then records into
    that week reaches no other device. Neither `sync status` here nor a check of the record
    anywhere may say that nothing is missing."""

    def week(self):
        """(key, store path, document) of the newest history week of Ada's record."""
        head = head_of(self.fake, self.rec)
        key = sorted(key for key in head["parts"] if key.startswith(partkeys.LOG + "-"))[-1]
        path = syncids.slot_path(self.rec, head["parts"][key]["slots"][0][0])
        return key, path, self.fake.document(path)

    def phone_without_the_week(self):
        key, path, was = self.week()
        self.fake.remove_document(path)
        phone = self.phone(when=self.at(10))
        self.assertEqual(phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))["step"], "ready")
        self.assertIn("didn't pass its check", phone.said_text())
        return phone, key, path, was

    def test_status_does_not_say_nothing_is_unsaved_while_work_sits_in_a_part_not_held(self):
        phone, key, path, was = self.phone_without_the_week()
        quiet = synccmds.status(phone.home, now=self.at(10))
        self.assertEqual([item["key"] for item in quiet["not_held"]], [key])
        self.assertEqual(quiet["held_back"], [])
        self.assertFalse(quiet["unsaved"], "nothing was recorded here yet")
        self.note_and_save(phone, "Written on the phone.", self.at(11))
        status = synccmds.status(phone.home, now=self.at(12))
        self.assertEqual([item["key"] for item in status["held_back"]], [key])
        self.assertTrue(status["unsaved"])
        self.assertIn(key, [item["key"] for item in status["unsaved_parts"]])
        told = [text for text in status["warnings"] if "in this folder only" in text]
        self.assertEqual(len(told), 1, status["warnings"])
        self.assertIn(syncpack.describe_key(key), told[0])
        # A save has nothing to carry all the same, and a plain `sync next` does not go round.
        phone.now = self.at(13)
        self.assertEqual(phone.next()["step"], "ready")

    def test_a_check_says_when_the_history_stops_short_of_the_record(self):
        phone, key, path, was = self.phone_without_the_week()
        self.note_and_save(phone, "Written on the phone.", self.at(11))
        # The week's document is back as it was: every part passes, and the note's line is in none.
        self.fake.put_document(path, was["data"], version=was["version"])
        tablet = self.phone("tablet", when=self.at(20))
        self.assertEqual(tablet.start(slug=self.fake.slug, root=os.path.join(self.tmp, "tablet"))["step"], "ready")
        self.assertEqual(notes_of(tablet.home), [])
        last = tablet.verify()
        self.assertEqual(last["verify"]["parts"]["failed"], [])
        self.assertEqual(last["verify"]["history"], {"events": 1, "short": 1, "holes": 0})
        self.assertIn("Every part of your shared record passed its check, but", last["say"])
        self.assertIn("stops 1 change short", last["say"])
        self.assertIn("Your plan and progress are whole", last["say"])
        # The next change recorded by a device that loaded the record closes the gap.
        self.note_and_save(tablet, "Written on the tablet.", self.at(21))
        tablet.now = self.at(22)
        last = tablet.verify()
        self.assertEqual(last["verify"]["history"]["short"], 0)
        self.assertEqual(last["verify"]["history"]["holes"], 0)
        self.assertEqual(last["say"], "Every part of your shared record passed its check.")

    def test_a_check_says_when_the_history_has_a_gap(self):
        self.note_and_save(self.computer, "One.", self.at(2))
        self.note_and_save(self.computer, "Two.", self.at(3))
        self.note_and_save(self.computer, "Three.", self.at(4))
        day = store.history_paths(self.home)[-1]
        with open(day, "rb") as handle:
            lines = handle.read().splitlines(True)
        with open(day, "wb") as handle:
            handle.writelines(lines[:2] + lines[3:])
        os.utime(day, ns=(D.ns(self.at(5)), D.ns(self.at(5))))
        self.computer.now = self.at(5)
        self.assertEqual(self.computer.next()["step"], "ready")
        last = self.computer.verify()
        self.assertEqual(last["verify"]["history"]["holes"], 1)
        self.assertEqual(last["verify"]["history"]["short"], 0)
        self.assertIn("has a gap of 1 change", last["say"])
        self.assertNotEqual(last["say"], "Every part of your shared record passed its check.")

    def test_a_check_counts_a_history_line_that_lost_its_patch_as_a_gap_as_the_folder_s_own_check_does(self):
        # C441: a line that carries its number and no patch says nothing of what it changed.
        # The folder's own check counts it as a hole (store.check_history); the check of the
        # shared record counted it as an event, so the two disagreed about one history.
        self.note_and_save(self.computer, "One.", self.at(2))
        self.note_and_save(self.computer, "Two.", self.at(3))
        self.note_and_save(self.computer, "Three.", self.at(4))
        day = store.history_paths(self.home)[-1]
        with open(day, "rb") as handle:
            lines = handle.read().splitlines(True)
        event = json.loads(lines[2].decode("utf-8"))
        del event["patch"]
        lines[2] = json.dumps(event).encode("utf-8") + b"\n"
        with open(day, "wb") as handle:
            handle.writelines(lines)
        os.utime(day, ns=(D.ns(self.at(5)), D.ns(self.at(5))))
        self.computer.now = self.at(5)
        self.assertEqual(self.computer.next()["step"], "ready")
        here = store.check_history(self.home, store.load(self.home)["seq"])
        self.assertEqual((here["events"], here["holes"]), (len(lines) - 1, 1))
        last = self.computer.verify()
        self.assertEqual(last["verify"]["history"], {"events": here["events"], "short": 0, "holes": here["holes"]})
        self.assertIn("has a gap of 1 change", last["say"])

    def test_a_sound_record_reports_its_history_whole(self):
        self.note_and_save(self.computer, "One.", self.at(2))
        last = self.computer.verify()
        self.assertEqual(last["verify"]["history"], {"events": 2, "short": 0, "holes": 0})


# --- a quiz record that can no longer be read (C057) -------------------------------------------------------

class DamagedQuizRecord(MovesTest):
    """C057, the shared record's half: a save never puts a quiz record this folder can no longer
    read in the place of the copy the shared record holds."""

    def recorded_quiz(self):
        """A quiz recorded and saved; returns (the record's path in the folder, its bytes)."""
        quiz_id = D.quiz(self.home, self.at(2))
        self.computer.now = self.at(5)
        self.assertEqual(self.computer.next()["step"], "ready")
        rel = [path for path in carried(self.home) if path.endswith("/%s.json" % quiz_id)][0]
        with open(os.path.join(self.home, *rel.split("/")), "rb") as handle:
            return rel, handle.read()

    def put(self, rel, data, when):
        path = os.path.join(self.home, *rel.split("/"))
        with open(path, "wb") as handle:
            handle.write(data)
        os.utime(path, ns=(D.ns(when), D.ns(when)))

    def loaded_copy(self, rel, when):
        reader = self.phone("reader-%d" % len(self.fake.surfaces), when=when)
        self.assertEqual(reader.start(slug=self.fake.slug, root=os.path.join(
            self.tmp, "reader-%d" % len(self.fake.surfaces)))["step"], "ready")
        with open(os.path.join(reader.home, *rel.split("/")), "rb") as handle:
            return reader, handle.read()

    def test_a_record_cut_short_stays_out_of_the_save_and_the_shared_copy_stays(self):
        rel, good = self.recorded_quiz()
        self.put(rel, good[:20], self.at(6))
        last = self.note_and_save(self.computer, "Written after the damage.", self.at(7))
        self.assertEqual(last["step"], "ready")
        reader, loaded = self.loaded_copy(rel, self.at(20))
        self.assertEqual(loaded, good, "the shared record's readable copy was replaced")
        self.assertEqual(notes_of(reader.home), ["Written after the damage."])
        status = synccmds.status(self.home, now=self.at(21))
        self.assertTrue(status["unsaved"])
        key = partkeys.part_key(rel)
        self.assertEqual([item["key"] for item in status["kept_shared"]], [key])
        self.assertEqual(status["kept_shared"][0]["paths"], [rel])
        told = [text for text in status["warnings"] if "cannot be read" in text]
        self.assertEqual(len(told), 1, status["warnings"])
        self.assertIn(rel, told[0])
        self.assertIn("doctor", told[0])
        # Nothing in the folder was changed for it: the damaged file is still what doctor reports.
        self.assertEqual(store.quiz_record_problem(self.home, os.path.basename(rel)[:-len(".json")]), "unreadable")
        # A plain `sync next` has nothing to send and does not go round.
        writes = len(self.fake.calls(kind="write"))
        self.computer.now = self.at(22)
        self.assertEqual(self.computer.next()["step"], "ready")
        self.assertEqual(len(self.fake.calls(kind="write")), writes)

    def test_once_the_record_reads_again_the_week_is_saved(self):
        rel, good = self.recorded_quiz()
        self.put(rel, good[:20], self.at(6))
        self.note_and_save(self.computer, "Written after the damage.", self.at(7))
        D.quiz(self.home, self.at(8), cid="alg_002", tag="r")
        self.computer.now = self.at(11)
        self.assertEqual(self.computer.next()["step"], "ready")
        self.assertTrue(synccmds.status(self.home, now=self.at(12))["unsaved"])
        self.put(rel, good, self.at(13))
        self.computer.now = self.at(14)
        self.assertEqual(self.computer.next()["step"], "ready")
        status = synccmds.status(self.home, now=self.at(15))
        self.assertFalse(status["unsaved"])
        self.assertEqual(status["kept_shared"], [])
        self.assertStoreHolds(self.home)

    def test_a_record_that_was_never_readable_in_the_shared_record_does_not_hold_the_week_back(self):
        # The copy the record holds is the same damaged file: there is no readable copy to keep.
        quiz_id = D.quiz(self.home, self.at(2))
        rel = [path for path in carried(self.home) if path.endswith("/%s.json" % quiz_id)][0]
        self.put(rel, b'{"quiz_id": "cut sho', self.at(3))
        self.computer.now = self.at(5)
        self.assertEqual(self.computer.next()["step"], "ready")
        D.quiz(self.home, self.at(8), cid="alg_002", tag="r")
        self.computer.now = self.at(11)
        self.assertEqual(self.computer.next()["step"], "ready")
        status = synccmds.status(self.home, now=self.at(12))
        self.assertFalse(status["unsaved"])
        self.assertEqual(status["kept_shared"], [])
        self.assertStoreHolds(self.home)


# --- a quiz in progress, and a record whose core was repaired without it (C018) ---------------------------

class QuizInProgressElsewhere(MovesTest):
    """C018. The computer holds a quiz in progress, saved. The record's core is then damaged, and
    a fresh chat that loads the record repairs the core from the history, which holds no quiz
    in progress. The computer's next load must not take its own sound quiz away for that."""

    def open_quiz(self, when):
        out = D.quizflow.new(self.home, store.load(self.home), D.CUR, "alg_001", "standard",
                             copy.deepcopy(D.standard_quiz("open")), when)
        D.stamp(self.home, out.get("dirty"), when)
        self.computer.now = when + timedelta(minutes=1)
        self.assertEqual(self.computer.next()["step"], "ready")
        return out["quiz_id"]

    def damage_core(self):
        head = head_of(self.fake, self.rec)
        path = syncids.slot_path(self.rec, head["parts"][partkeys.CORE]["slots"][0][0])
        found = self.fake.document(path)
        data = dict(found["data"])
        data["blob"] = ("A" if data["blob"][0] != "A" else "B") + data["blob"][1:]
        self.fake.put_document(path, data, version=found["version"])

    def test_the_device_that_holds_the_quiz_keeps_it_and_saves_it_back(self):
        quiz_id = self.open_quiz(self.at(2))
        self.damage_core()
        phone = self.phone(when=self.at(10))
        self.assertEqual(phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))["step"], "ready")
        said = phone.said_text()
        self.assertIn("rebuilt your plan and progress from your history", said)
        self.assertIn("a quiz that was still in progress", said)
        self.assertIn("the device it was started on may still hold it", said)
        self.assertIsNone(store.read_pending(phone.home))
        self.note_and_save(phone, "Written on the phone.", self.at(11))
        self.assertNotIn(store.PENDING_FILE, carried(self.assertStoreHolds(phone.home).home))
        # The computer loads the repaired record: its own quiz in progress stays.
        self.computer.now = self.at(20)
        self.assertEqual(self.computer.next(start=True)["step"], "ready")
        self.assertEqual(notes_of(self.home), ["Written on the phone."])
        pending = store.read_pending(self.home)
        self.assertIsNotNone(pending, "the quiz in progress was taken away")
        self.assertEqual(pending["quiz_id"], quiz_id)
        # Its next save puts the quiz back, and another device gets it.
        self.computer.now = self.at(21)
        self.assertEqual(self.computer.next()["step"], "ready")
        reader = self.assertStoreHolds(self.home)
        self.assertEqual(store.read_pending(reader.home)["quiz_id"], quiz_id)

    def test_a_placement_check_that_was_recorded_is_not_told_as_a_quiz_in_progress(self):
        now, ids = self.at(2), [probe["id"] for probe in placement.probes(D.CUR)]
        quiz = [{"id": "q%d" % number, "type": "fill_in_blank", "concept_id": cid, "blanks": [str(number + 4)],
                 "prompt": "Number %d: what is %d plus 4?" % (number, number)} for number, cid in enumerate(ids, 1)]
        D.quizflow.new(self.home, store.load(self.home), D.CUR, None, "placement", quiz, now, accept_warnings=True)
        D.quizflow.submit(self.home, store.load(self.home), D.CUR,
                          dict((q["id"], q["blanks"][0]) for q in quiz), self.at(3))
        D.quizflow.record(self.home, store.load(self.home), D.CUR, {}, None, self.at(4))
        self.computer.now = self.at(5)
        self.assertEqual(self.computer.next()["step"], "ready")
        self.damage_core()
        phone = self.phone(when=self.at(10))
        self.assertEqual(phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))["step"], "ready")
        self.assertIn("rebuilt your plan and progress from your history", phone.said_text())
        self.assertNotIn("still in progress", phone.said_text())

    def test_a_quiz_dropped_on_another_device_is_still_removed(self):
        self.open_quiz(self.at(2))
        phone = self.phone(when=self.at(10))
        self.assertEqual(phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))["step"], "ready")
        self.assertIsNotNone(store.read_pending(phone.home))
        out = D.quizflow.discard(phone.home, store.load(phone.home), self.at(11))
        D.stamp(phone.home, out.get("dirty"), self.at(11))
        phone.now = self.at(12)
        field, last = phone.save_recorded()
        self.assertEqual(last["step"], "ready")
        self.computer.now = self.at(20)
        self.assertEqual(self.computer.next(start=True)["step"], "ready")
        self.assertIsNone(store.read_pending(self.home))
        self.assertSameRecord(self.home, phone.home)

    def test_a_quiz_finished_on_another_device_is_still_removed(self):
        self.open_quiz(self.at(2))
        phone = self.phone(when=self.at(10))
        self.assertEqual(phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))["step"], "ready")
        sheet = D.standard_quiz("open")
        for when, call in ((self.at(11), lambda state: D.quizflow.submit(phone.home, state, D.CUR,
                                                                        D.answers_for(sheet, ()), self.at(11))),
                           (self.at(12), lambda state: D.quizflow.record(phone.home, state, D.CUR,
                                                                        D.judgments_for(sheet, ()), None,
                                                                        self.at(12)))):
            D.stamp(phone.home, call(store.load(phone.home)).get("dirty"), when)
        phone.now = self.at(13)
        field, last = phone.save_recorded()
        self.assertEqual(last["step"], "ready")
        self.computer.now = self.at(20)
        self.assertEqual(self.computer.next(start=True)["step"], "ready")
        self.assertIsNone(store.read_pending(self.home))
        self.assertSameRecord(self.home, phone.home)

    def test_a_sound_load_says_nothing_of_a_quiz(self):
        self.open_quiz(self.at(2))
        phone = self.phone(when=self.at(10))
        self.assertEqual(phone.start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox"))["step"], "ready")
        self.assertNotIn("in progress", phone.said_text())


# --- a record with neither a sound core nor a history to rebuild it from (C359) ---------------------------

class NothingToRebuildFrom(MovesTest):

    def spoil(self, key):
        head = head_of(self.fake, self.rec)
        slots = [slot for entry in head.get("keep", []) for slot in entry["slots"]] if key == "keep" \
            else head["parts"][key]["slots"]
        for slot in slots:
            path = syncids.slot_path(self.rec, slot[0])
            found = self.fake.document(path)
            data = dict(found["data"])
            data["blob"] = ("A" if data["blob"][0] != "A" else "B") + data["blob"][1:]
            self.fake.put_document(path, data, version=found["version"])

    def test_a_new_chat_is_told_where_the_repair_is_made_and_the_check_there_makes_it(self):
        self.note_and_save(self.computer, "A note.", self.at(5))
        head = head_of(self.fake, self.rec)
        for key in ["core", "keep"] + sorted(key for key in head["parts"] if key.startswith(partkeys.LOG + "-")):
            self.spoil(key)
        phone = self.phone(when=self.at(10))
        root = os.path.join(self.tmp, "sandbox")
        with self.assertRaises(EttaError) as caught:
            phone.start(slug=self.fake.slug, root=root)
        self.assertEqual(caught.exception.code, "E_SYNC_DAMAGED")
        self.assertIn("`sync verify`", caught.exception.fix)
        self.assertFalse(os.path.exists(os.path.join(phone.home, "etta.json")), "no half-made record is left")
        # Opening Etta on the computer is not enough; the check there repairs the record.
        self.computer.now = self.at(20)
        self.assertEqual(self.computer.next(start=True)["step"], "ready")
        last = self.computer.verify()
        self.assertNotIn("verify", last, "the first check ends with the repair's own write")
        last = self.computer.verify()
        self.assertEqual(last["verify"]["parts"]["failed"], [])
        again = self.phone("phone-again", when=self.at(30))
        self.assertEqual(again.start(slug=self.fake.slug, root=os.path.join(self.tmp, "again"))["step"], "ready")
        self.assertEqual(notes_of(again.home), ["A note."])


# --- a save of several calls, and a tutor that slips during it (C356) -------------------------------------

class SeveralCalls(MovesTest):
    """A save too large for one call is made of several, each reported by a number that is the same
    for every new document. One write skipped, or one report run twice, must not leave the shared
    record short of what the folder holds."""

    def charts(self, home, when):
        for name in ("growth", "decay", "orbit"):
            D.chart(home, name, "a chart of " + name, when)
        store.write_raw(home, "projects/demo/brief.md", b"# a demo", D.ns(when))
        store.write_raw(home, "lessons/algebra/notes.md", b"# notes", D.ns(when))

    def one_document_a_call(self, home):
        limit = dict(syncstate.read_link(home).get("call_limit") or {})
        limit["documents"] = 1
        syncstate.set_call_limit(home, limit)

    def ben(self, **slips):
        """Ben's folder, linked and never saved: its first save takes several calls."""
        home = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        D.link_new(home, self.fake.slug, "computer", self.at(2))
        self.charts(home, self.at(3))
        self.one_document_a_call(home)
        return Careless(self.fake, self.fake.surface("ben"), home=home, now=self.at(4), **slips)

    def ada(self, **slips):
        """Ada's folder, saved before: a later save of several calls."""
        self.charts(self.home, self.at(3))
        self.one_document_a_call(self.home)
        return Careless(self.fake, self.fake.default, home=self.home, now=self.at(4), **slips)

    def save_then_check(self, tutor, name):
        """The save to "ready", then the check the ready step asks for, as a tutor follows it."""
        last = tutor.next()
        self.assertEqual(last["step"], "ready", tutor.steps[-3:])
        self.assertGreater(tutor.printed, 3)
        self.assertEqual(last.get("next"), "sync verify")
        checked = tutor.verify()
        self.assertEqual(checked["step"], "ready")
        if checked.get("next") == "sync verify":
            # The check repaired a part with a save of several calls, which asks to be checked too.
            again = tutor.verify()
            self.assertEqual(again["say"], "Every part of your shared record passed its check.")
            self.assertNotIn("next", again)
        return checked

    def assertWholeRecord(self, tutor, name):
        reader = self.assertStoreHolds(tutor.home, name=name)
        self.assertNotIn("pass", reader.said_text(), "a fresh chat was told that something did not load")
        self.assertIn("charts/orbit.svg", carried(reader.home))

    def test_an_honest_save_of_several_calls_asks_for_a_check_which_passes(self):
        tutor = self.ada()
        checked = self.save_then_check(tutor, "Ada")
        self.assertEqual(checked["say"], "Every part of your shared record passed its check.")
        self.assertIsNone(checked["verify"]["repair"])
        self.assertNotIn("next", checked)
        self.assertWholeRecord(tutor, "Ada")

    def test_a_save_of_one_call_asks_for_no_check(self):
        last = self.note_and_save(self.computer, "One call.", self.at(5))
        self.assertNotIn("next", last)
        self.assertNotIn("--call", " ".join(step.get("then", "") for step in self.computer.steps))

    def test_a_report_run_twice_on_a_first_save_does_not_pass_over_the_next_call(self):
        tutor = self.ben(repeat=2)
        checked = self.save_then_check(tutor, "Ben")
        self.assertTrue(tutor.slipped)
        self.assertEqual(checked["verify"]["parts"]["failed"], [], "the record was whole before any repair")
        self.assertWholeRecord(tutor, "Ben")

    def test_a_report_run_twice_on_a_later_save_does_not_pass_over_the_next_call(self):
        tutor = self.ada(repeat=1)
        checked = self.save_then_check(tutor, "Ada")
        self.assertTrue(tutor.slipped)
        self.assertEqual(checked["verify"]["parts"]["failed"], [], "the record was whole before any repair")
        self.assertWholeRecord(tutor, "Ada")

    def test_a_write_never_made_on_a_first_save_is_found_and_repaired_by_the_check_asked_for(self):
        tutor = self.ben(skip=2)
        self.save_then_check(tutor, "Ben")
        self.assertTrue(tutor.slipped)
        self.assertTrue([step for step in tutor.steps if (step.get("verify") or {}).get("repair")])
        self.assertWholeRecord(tutor, "Ben")

    def test_a_write_never_made_on_a_later_save_is_found_and_repaired_by_the_check_asked_for(self):
        tutor = self.ada(skip=2)
        self.save_then_check(tutor, "Ada")
        self.assertTrue(tutor.slipped)
        self.assertTrue([step for step in tutor.steps if (step.get("verify") or {}).get("repair")])
        self.assertWholeRecord(tutor, "Ada")

    def checked(self, home):
        base = syncstate.read_base(home)
        return synccmds._record_checked(home, base, syncstate.scan(home, base=base))

    def test_a_directory_entry_never_written_is_found_and_written_by_the_check_asked_for(self):
        # C356: at one document a call a first save writes the learner's directory entry in a call
        # of its own, the first. The head and every slot are there without it, but no new device
        # can find the record, so the check reads the entry too and writes a missing one.
        tutor = self.ben(skip=1)
        last = tutor.next()
        self.assertEqual(last["step"], "ready", tutor.steps[-3:])
        self.assertTrue(tutor.slipped)
        self.assertEqual(last.get("next"), "sync verify")
        rec = syncstate.read_link(tutor.home)["rec"]
        self.assertNotIn(rec, entries_in(self.fake))
        writes = len(self.fake.calls(kind="write"))
        checked = tutor.verify()
        self.assertEqual(checked["step"], "ready")
        found = [step for step in tutor.steps if (step.get("verify") or {}).get("entry")]
        self.assertEqual(found[0]["step"], "write")
        self.assertEqual(found[0]["verify"]["entry"], {"found": False, "repair": True})
        files = found[0]["code_args"]["files"]
        self.assertEqual([item["path"] for item in files], [syncids.entry_path(rec)])
        self.assertNotIn("ifVersion", files[0], "the entry is written only if it does not exist yet")
        self.assertEqual(found[0]["then"], "sync verify")
        self.assertIn("list of learners", found[0]["say"])
        self.assertNotIn("Every part", found[0]["say"])
        self.assertEqual(len(self.fake.calls(kind="write")), writes + 1)
        self.assertEqual(entries_in(self.fake)[rec], "Ben")
        # The write is not taken on trust: the check it names next reads the entry again.
        self.assertEqual(checked["verify"]["entry"], {"found": True, "repair": False})
        self.assertEqual(checked["say"], "Every part of your shared record passed its check.")
        self.assertTrue(self.checked(tutor.home))
        self.assertWholeRecord(tutor, "Ben")

    def test_a_check_that_found_no_directory_entry_does_not_vouch_for_the_record(self):
        # C356 and C366: the write the check prints is never made, and the folder is unlinked.
        tutor = self.ben(skip=1)
        self.assertEqual(tutor.next()["step"], "ready")
        step = synccmds.verify(tutor.home, surface="code", now=self.at(5))
        while step["step"] == "read":
            step = tutor._read(step)
        self.assertEqual(step["step"], "write")
        self.assertFalse(self.checked(tutor.home))
        out = synccmds.unlink(tutor.home, keep=synccmds.KEEP_SHARED, now=self.at(6))
        self.assertTrue(out["unlinked"])
        self.assertEqual(out["say"], synccmds._SAY_SHARED_NOT_CONFIRMED)

    def test_an_entry_the_store_will_not_take_is_tried_once_and_then_said(self):
        # C356: the entry's write is refused every time; the check must not go round for ever.
        tutor = self.ben(skip=1)
        self.assertEqual(tutor.next()["step"], "ready")
        tutor.surface.refuse("quota", times=10)
        checked = tutor.verify()
        self.assertEqual(checked["step"], "ready")
        self.assertEqual(checked["verify"]["entry"], {"found": False, "repair": False})
        self.assertIn("list of learners", checked["say"])
        self.assertIn("keep this folder", checked["say"])
        self.assertNotIn("Every part", checked["say"])
        self.assertFalse(self.checked(tutor.home))

    def test_an_entry_that_names_another_learner_is_written_over_at_the_version_read(self):
        # C356: an entry no device would list is as good as none; no version is assumed.
        tutor = self.ada()
        self.assertEqual(tutor.next()["step"], "ready")
        path = syncids.entry_path(self.rec)
        was = self.fake.document(path)
        self.fake.put_document(path, dict(was["data"], created_at="2001-01-01T00:00:00Z"), version=was["version"] + 4)
        checked = tutor.verify()
        found = [step for step in tutor.steps if (step.get("verify") or {}).get("entry", {}).get("repair")]
        self.assertEqual([item.get("ifVersion") for item in found[0]["code_args"]["files"]], [was["version"] + 4])
        self.assertEqual(self.fake.document(path)["data"], was["data"])
        self.assertEqual(checked["verify"]["entry"], {"found": True, "repair": False})

    def test_a_sound_record_has_its_directory_entry_read_once_a_check(self):
        tutor = self.ada()
        self.assertEqual(tutor.next()["step"], "ready")
        tutor.steps = []
        checked = tutor.verify()
        gets = [step["code_args"]["path"] for step in tutor.steps if step.get("op") == "get"]
        self.assertEqual(gets, [syncids.entry_path(self.rec)])
        self.assertEqual(checked["verify"]["entry"], {"found": True, "repair": False})
        self.assertTrue(self.checked(tutor.home))


# --- sync status and sync page ------------------------------------------------------------------------

class StatusAndPage(MovesTest):

    def test_status_of_a_folder_that_is_not_linked_writes_nothing(self):
        ben = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        out = synccmds.status(ben, now=self.at(3))
        self.assertFalse(out["linked"])
        self.assertIsNone(out["last_whole_export"])
        self.assertFalse(os.path.exists(os.path.join(ben, syncids.SYNC_DIR)))

    def test_status_reports_the_link_the_base_and_unsaved_work(self):
        self.note_and_save(self.computer, "Saved.", self.at(5))
        D.note(self.home, "Not saved.", self.at(6))
        out = synccmds.status(self.home, now=self.at(7))
        self.assertTrue(out["linked"])
        self.assertEqual(out["page"]["title"], "Etta learner record")
        self.assertEqual(out["page"]["slug"], self.fake.slug)
        self.assertEqual(out["record"]["id"], self.rec)
        self.assertEqual(out["record"]["learner"], "Ada")
        head = head_of(self.fake, self.rec)
        self.assertEqual(out["base"]["generation"], head["gen"])
        self.assertTrue(out["unsaved"])
        self.assertIn("the history of the week of", " ".join(item["what"] for item in out["unsaved_parts"]))
        self.assertFalse(out["unknown_outcome"])
        self.assertEqual(out["kept_here"], [])
        self.assertEqual(out["replays"], 0)
        self.assertEqual(out["head_bytes"], syncpack.document_size(head))
        self.assertEqual(out["store_use"]["documents"], self.fake.usage()["documents"])
        self.assertFalse(out["store_use"]["measured"])
        self.assertLess(abs(out["store_use"]["bytes"] - self.fake.usage()["bytes"]), self.fake.usage()["bytes"] // 5)
        self.assertEqual(out["warnings"], [])

    def test_status_names_each_file_kept_on_this_device_only_once(self):
        with open(os.path.join(self.home, "big-photo.raw"), "wb") as handle:
            handle.write(b"x" * (C.OTHER_FILE_MAX_BYTES + 1))
        first = synccmds.status(self.home, now=self.at(2))
        self.assertEqual([item["path"] for item in first["kept_here"]], ["big-photo.raw"])
        self.assertEqual([item["path"] for item in first["kept_here_not_told"]], ["big-photo.raw"])
        again = synccmds.status(self.home, now=self.at(3))
        self.assertEqual([item["path"] for item in again["kept_here"]], ["big-photo.raw"])
        self.assertEqual(again["kept_here_not_told"], [])

    def test_status_warns_near_the_store_limits_and_when_the_head_grows(self):
        with mock.patch.object(C, "STORE_WARN_BYTES", 1), mock.patch.object(C, "STORE_WARN_DOCUMENTS", 1), \
                mock.patch.object(C, "HEAD_WARN_BYTES", 1):
            out = synccmds.status(self.home, now=self.at(2))
        self.assertEqual(len(out["warnings"]), 3)
        self.assertIn("100 MB", out["warnings"][0])
        self.assertIn("25000 documents", out["warnings"][1])
        # It said "Saves still work" to a learner whose saves were already being refused.
        self.assertIn("of the 250 KB it can have", out["warnings"][2])
        self.assertIn("saves stop reaching the record; keep an export of the whole record", out["warnings"][2])

    def test_status_gives_the_date_of_the_newest_whole_export(self):
        transfer.export_zip(self.home, "exports/etta-export-2027-01-04.zip", now=self.at(2))
        out = synccmds.status(self.home, now=self.at(0, days=40))
        self.assertEqual(out["last_whole_export"]["path"], "exports/etta-export-2027-01-04.zip")
        self.assertEqual(out["last_whole_export"]["days_ago"], 40)
        with mock.patch.object(C, "WHOLE_EXPORT_OFFER_DAYS", 30, create=True):
            self.assertTrue(synccmds.status(self.home, now=self.at(0, days=40))["last_whole_export"]["offer_due"])

    def test_the_offer_of_a_whole_copy_comes_once_a_month_from_the_record_itself(self):
        # C066: a past export is known only by the zip in this folder's exports/, which is never
        # carried, so a new chat has none. The offer is worked out from the record instead: it is
        # due when a 30-day mark, counted from the day the record began, has passed since the
        # last study day before today.
        def due(days, minutes=0):
            return synccmds.status(self.home, now=self.at(minutes, days=days))["whole_export_offer_due"]

        def study(days):
            lessons.done(self.home, store.load(self.home), D.CUR, "alg_001", self.at(0, days=days))

        self.assertIsNone(synccmds.status(self.home, now=self.at(2))["last_whole_export"])
        self.assertIs(due(0, 2), False, "the day the record began")
        study(3)
        self.assertIs(due(3, 10), False, "the first study day")
        self.assertIs(due(29), False)
        study(29)
        self.assertIs(due(31), True, "day 30 has passed since the last study day")
        study(31)
        self.assertIs(due(31, 10), True, "it holds for the whole day, whatever was studied since")
        self.assertIs(due(33), False, "and is not asked again until the next 30-day mark")
        self.assertIs(due(59), False)
        self.assertIs(due(60), True)

    def test_a_new_chat_is_not_offered_a_whole_copy_at_every_sitting(self):
        # C066, as it was found: a chat that loads the record has no exports/ folder, so
        # last_whole_export is null there at every sitting, even on the day of a complete export.
        self.note_and_save(self.computer, "Saved.", self.at(5))
        first = self.phone("chat-1", when=self.at(0, days=4))
        self.assertEqual(first.start(slug=self.fake.slug, root=os.path.join(self.tmp, "chat-1"))["step"], "ready")
        D.quiz(first.home, self.at(1, days=4))
        self.assertIs(transfer.export_zip(first.home, "exports/etta-export-2027-01-08.zip",
                                          now=self.at(5, days=4))["complete"], True)
        first.now = self.at(6, days=4)
        self.assertEqual(first.save_recorded()[1]["step"], "ready")
        second = self.phone("chat-2", when=self.at(30, days=4))
        self.assertEqual(second.start(slug=self.fake.slug, root=os.path.join(self.tmp, "chat-2"))["step"], "ready")
        out = synccmds.status(second.home, now=self.at(31, days=4))
        self.assertIsNone(out["last_whole_export"], "the export stayed in the first chat")
        self.assertIs(out["whole_export_offer_due"], False)
        # A month on, a new chat is offered the copy once.
        self.assertIs(synccmds.status(second.home, now=self.at(0, days=31))["whole_export_offer_due"], True)

    def test_an_export_in_this_folder_decides_the_offer_as_before(self):
        transfer.export_zip(self.home, "exports/etta-export-2027-01-04.zip", now=self.at(2))
        self.assertIs(synccmds.status(self.home, now=self.at(0, days=29))["whole_export_offer_due"], False)
        lessons.done(self.home, store.load(self.home), D.CUR, "alg_001", self.at(0, days=29))
        self.assertIs(synccmds.status(self.home, now=self.at(0, days=40))["whole_export_offer_due"], True)
        transfer.export_zip(self.home, "exports/etta-export-2027-02-13.zip", now=self.at(1, days=40))
        self.assertIs(synccmds.status(self.home, now=self.at(2, days=40))["whole_export_offer_due"], False)

    def test_a_folder_that_is_not_linked_is_given_no_offer(self):
        ben = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        self.assertNotIn("whole_export_offer_due", synccmds.status(ben, now=self.at(3)))

    def spoil_first_member(self, rel):
        """Overwrite bytes inside the compressed data of a zip's first member: the zip still
        opens and lists its members, and reading the member fails while it is unpacked."""
        path = os.path.join(self.home, *rel.split("/"))
        with zipfile.ZipFile(path) as archive:
            info = archive.infolist()[0]
        with open(path, "r+b") as handle:
            handle.seek(info.header_offset + 26)
            name_length, extra_length = (int.from_bytes(handle.read(2), "little") for _ in range(2))
            handle.seek(info.header_offset + 30 + name_length + extra_length)
            handle.write(b"\xff" * min(40, info.compress_size))
        with self.assertRaises(Exception) as caught:
            with zipfile.ZipFile(path) as archive:
                archive.read(info.filename)
        return caught.exception

    def test_status_passes_over_an_export_whose_contents_are_damaged(self):
        # C407: bytes damaged inside the zip's list of contents raised an error of the unpacker
        # that this reader did not expect, and `sync status` failed without naming the file.
        transfer.export_zip(self.home, "exports/etta-export-2027-01-04.zip", now=self.at(2))
        error = self.spoil_first_member("exports/etta-export-2027-01-04.zip")
        self.assertNotIsInstance(error, (OSError, zipfile.BadZipFile, KeyError, RuntimeError, EOFError),
                                 "the damage this test makes is the kind that was not expected")
        out = synccmds.status(self.home, now=self.at(0, days=40))
        self.assertIsNone(out["last_whole_export"])
        # A newer good export beside it is still found.
        transfer.export_zip(self.home, "exports/etta-export-2027-01-20.zip", now=self.at(2, days=16))
        out = synccmds.status(self.home, now=self.at(0, days=40))
        self.assertEqual(out["last_whole_export"]["path"], "exports/etta-export-2027-01-20.zip")

    def test_the_readers_of_a_zip_share_one_list_of_what_a_damaged_one_raises(self):
        import zlib
        for kind in (zlib.error, zipfile.BadZipFile, zipfile.LargeZipFile, OSError, EOFError, RuntimeError,
                     NotImplementedError, ValueError):
            self.assertTrue(issubclass(kind, transfer.ZIP_READ_ERRORS), kind)

    def test_status_reports_an_unknown_outcome(self):
        D.note(self.home, "Its reply is lost.", self.at(5))
        sync.reply_field(self.home, recorded=True, now=self.at(5))
        out = synccmds.status(self.home, now=self.at(6))
        self.assertTrue(out["unknown_outcome"])
        self.assertIn("sync next --check", " ".join(out["warnings"]))

    def test_the_page_shows_one_sentence_and_reads_no_data(self):
        name_file = os.path.join(self.tmp, "name.txt")
        with open(name_file, "w") as handle:
            handle.write("Ada Lovelace\n")
        out = synccmds.page(self.home, name_file=name_file)
        self.assertEqual(out["title"], "Etta learner record")
        self.assertEqual(out["serve_as"], "index.html")
        self.assertEqual(out["declare"], {"db": {"rules": [{"path": "etta", "read": "owner", "write": "owner"}]}})
        self.assertIn("Ada Lovelace", out["description"])
        self.assertEqual(out["file"], syncstate.record_page_file(self.home))
        with open(out["file"]) as handle:
            html = handle.read()
        self.assertNotIn("<script", html.lower())
        self.assertNotIn("Ada", html)
        self.assertEqual(html.count("<p>"), 1)
        self.assertIn("<title>Etta learner record</title>", html)
        self.assertIn("nobody else can open", out["say"])
        # The page survives a save, which clears the rest of out/.
        self.note_and_save(self.computer, "After the page.", self.at(5))
        self.assertTrue(os.path.isfile(out["file"]))


# --- wrong command lines, and the words -----------------------------------------------------------------

class CommandLines(MovesTest):

    def test_wrong_command_lines_are_refused_with_nothing_changed(self):
        before = carried(self.home)
        cases = [
            lambda: synccmds.link(self.home, self.fake.slug, new=True, record=self.rec),
            lambda: synccmds.link(self.home, self.fake.slug),
            lambda: synccmds.link(self.home, self.fake.slug, new=True, choose=syncjoin.COMBINE),
            lambda: synccmds.link(self.home, "two words", new=True),
            lambda: synccmds.link(self.home, self.fake.slug, record="not-a-record"),
            lambda: synccmds.unlink(self.home, keep="both"),
            lambda: synccmds.verify(self.home, saved="somefile.jsonl"),
            lambda: synccmds.adopt(self.home, os.path.join(self.tmp, "missing.zip")),
        ]
        for case in cases:
            with self.assertRaises(EttaError) as caught:
                case()
            self.assertIn(caught.exception.code, ("E_USAGE", "E_BAD_FILE"))
            self.assertTrue(caught.exception.fix.endswith("Nothing was changed."), caught.exception.fix)
        self.assertEqual(carried(self.home), before)
        self.assertTrue(syncstate.read_link(self.home))

    def test_commands_that_need_a_link_refuse_a_folder_that_is_not_linked(self):
        ben = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        for case in (lambda: synccmds.adopt(ben, os.path.join(self.tmp, "x.zip")),
                     lambda: synccmds.sitting_file(ben), lambda: synccmds.verify(ben)):
            with self.assertRaises(EttaError) as caught:
                case()
            self.assertEqual(caught.exception.code, syncstate.NOT_LINKED)
        self.assertFalse(os.path.exists(os.path.join(ben, syncids.SYNC_DIR)))

    def test_a_fix_that_names_an_instruction_file_names_the_one_that_holds_what_it_points_to(self):
        # End review: creating a record, the moves and the table of problems left sync.md for
        # sync-moves.md and sync-problems.md (C102), and three fixes still sent the tutor to
        # sync.md for them. Each fix is held to the file it names: that file has the words.
        ben = D.new_learner(os.path.join(self.tmp, "Ben"), "Ben", self.at(2))
        self.fake.remove_document(syncids.head_path(self.rec))
        cases = [
            # a folder that is not linked: creating a record and `sync link`
            (lambda: synccmds.verify(ben), "ETTA sync link --slug <slug> --new"),
            # a working copy that is gone: what to re-enter after a reset
            (lambda: sync.next_step(home=os.path.join(self.tmp, "gone")), "re-enter a quiz recorded after the last save"),
            # a learner the page lists whose record is not in it: starting again from an export
            (lambda: self.phone().start(slug=self.fake.slug, root=os.path.join(self.tmp, "sandbox")),
             "An export file into the shared record"),
            # a wrong command line of a move, and of one of the other sync commands
            (lambda: synccmds.unlink(self.home, keep="both"), "ETTA sync unlink --keep folder"),
            (lambda: synccmds.verify(self.home, cursor="c1"), "| `ETTA sync verify` |"),
            # a wrong `sync next`, and a command given no folder: the loop
            (lambda: sync.next_step(home=self.home, wrote="1", lost=True), "**`write`**"),
            (lambda: synccmds.status(None), "with `--home` set to the reply's `home`"),
        ]
        for case, words in cases:
            with self.assertRaises(EttaError) as caught:
                case()
            fix = caught.exception.fix
            named = re.findall(r"references/([a-z-]+\.md)", fix)
            self.assertTrue(named, fix)
            held = ""
            for name in named:
                with open(os.path.join(_paths.SKILL_DIR, "references", name), encoding="utf-8") as handle:
                    held += handle.read()
            self.assertTrue(words in held, "%s does not hold %r, which this fix sends the tutor there for: %s"
                            % (" and ".join(named), words, fix))

    def test_what_the_learner_is_told_is_plain_english(self):
        texts = [synccmds._MOVE_ONE_SAY, synccmds._NEW_IN_CHAT_SAY, synccmds._MOVE_THREE_SAY,
                 synccmds._SAY_KEEP_FOLDER, synccmds._SAY_KEEP_SHARED, synccmds._SAY_NEUTRAL,
                 synccmds._SAY_SHARED_NOT_CONFIRMED, synccmds._SAY_SHARED_ELSE,
                 synccmds._only_here_words(["a.pdf"]), synccmds._only_here_words(["a.pdf", "b.raw"]),
                 syncload.SAY_REPAIR_ON_A_COMPUTER, syncload.SAY_REPAIR_ON_ANOTHER,
                 synccmds.page(self.home)["say"], synccmds.page(self.home)["description"]]
        for text in texts:
            for word in ("E_", "TODO", "x4", "/wk", "e.g.", "i.e.", "etc."):
                self.assertNotIn(word, text)
            self.assertNotRegex(text, r"\b[a-z]+_[a-z]+\b")


if __name__ == "__main__":
    unittest.main()
