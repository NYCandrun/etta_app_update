"""Faults an outside audit found in the export and the import, each with the test that pins its fix.

What is promised:
  - A folder whose state had to be recovered still gives an export that imports: the export
    carries the recovered state as state.json and says so. Nothing in the folder is changed.
  - Every export is checked the way an import checks it before it is written. One that would
    be refused is not written, and an earlier export of the same name is left as it was.
  - The applied import report counts the record as it loads, not the exported state.json.
  - An import never overwrites a file of the learner's own that differs, and the dry run says
    when a quiz in progress would be discarded.
  - The export counts a missing quiz record whichever field of a concept row names it, and a
    missing placement quiz record, which no row names.
  - What an import would refuse is left out of the export, named, and makes it incomplete: a
    file or folder whose name holds a backslash or is not valid UTF-8 text, a file larger than
    an import takes, and files beyond what an import takes in all.
"""

import hashlib
import io
import json
import os
import sys
import unittest
import zipfile
from datetime import timedelta
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import constants as C  # noqa: E402
from ettalib import partkeys, store, syncjoin, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

from test_cli import CliCase, at  # noqa: E402
from test_export_zip import EXPORTED, LATER, QUIZ_ID, START, ExportCase, read_bytes, snapshot, write_bytes  # noqa: E402
from test_quizflow_support import answers_for, mc  # noqa: E402
from test_surfaces_transfer import json_export  # noqa: E402

POSIX = os.sep == "/"       # a backslash or a colon can be part of a file name only where "/" separates names


def whole_record(quiz_id, kind="standard"):
    """The least a quiz record's file may hold and still be read as that quiz's record
    (store.quiz_record_fault), for a test that only needs a record to be there.

    C418: the tests that use this once stored a record of two fields ("quiz_id" and
    "kind"). Such a file is damage now, and an export of its folder is not complete."""
    return {"quiz_id": quiz_id, "kind": kind, "title": "A quiz", "date": "2026-12-16", "questions": [],
            "results": [], "score": {"correct": 0, "total": 0, "percent": 0}, "passed": False, "review": []}


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def empty(path):
    """Leave a file with nothing in it, as a cut-short write or a failed download does."""
    with open(path, "wb"):
        pass


def rewritten(zip_path, out_path, replace):
    """A copy of an export zip with some members' bytes replaced ({name: bytes}) and its list of
    contents brought in line, so that it still passes the import's check."""
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read(names[0]).decode("utf-8"))
        data = {name: replace.get(name, archive.read(name)) for name in names[1:]}
    for item in manifest["files"]:
        item["size"], item["sha256"] = len(data[item["path"]]), sha256(data[item["path"]])
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("etta-export.json", json.dumps(manifest))
        for name in names[1:]:
            archive.writestr(name, data[name])
    return out_path


# --- a recovered folder, and the check before an export is written (S1, S7) ---------------------------

class ThroughTheCommandLine(CliCase):
    """The export and the import run as the tutor runs them."""

    def placement(self):
        """A recorded placement quiz, the first two probes right. Returns the record reply."""
        probes = self.etta("placement", "probes")["probes"]
        quiz = [dict(mc("Probe: " + probe["title"]), concept_id=probe["id"]) for probe in probes]
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  "--kind", "placement", "--file", self.write("placement.json", quiz), now=at(1))
        answers = answers_for(quiz, wrong=("q3", "q4", "q5", "q6"))
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers), now=at(5))
        return self.etta("quiz", "record", now=at(7))

    def test_a_folder_recovered_from_its_backup_exports_a_file_that_imports(self):
        self.init()
        placed = self.placement()
        self.etta("set", "days_per_week", "3", now=at(8))
        first = self.etta("export", now=at(9))
        self.assertIs(first["complete"], True)
        self.assertNotIn("recovered_from", first, "a healthy folder is copied file for file")
        rows = len(self.state()["concepts"])
        self.assertEqual(rows, placed["seeded"])

        for name in ("state.json", "state.json.bak"):
            empty(os.path.join(self.home, name))
        self.assertTrue(self.etta("status", now=at(10))["recovered_from"].startswith("backups/"))
        second = self.etta("export", now=at(11))
        self.assertEqual(second["path"], first["path"], "the same day's export is replaced")
        self.assertTrue(second["recovered_from"].startswith("backups/"))
        self.assertIs(second["complete"], True)
        for name in ("state.json", "state.json.bak"):
            self.assertEqual(os.path.getsize(os.path.join(self.home, name)), 0, "the export changes nothing here")

        zip_path = os.path.join(self.home, second["path"])
        with zipfile.ZipFile(zip_path) as archive:
            carried = json.loads(archive.read("state.json").decode("utf-8"))
        self.assertEqual(len(carried["concepts"]), rows)
        self.assertEqual(carried["checksum"], store.checksum(carried))
        self.assertEqual(carried["settings"]["days_per_week"], 3, "the changes after the backup are in it")

        other = os.path.join(self.root, "Etta-new")
        self.init(home=other)
        dry = self.etta("import", zip_path, home=other, now=at(12))
        self.assertEqual((dry["can_apply"], dry["would_import"]["concepts"]), (True, rows))
        applied = self.etta("import", zip_path, "--apply", home=other, now=at(13))
        self.assertEqual(applied["imported"]["concepts"], rows)
        status = self.etta("status", home=other, now=at(14))
        self.assertNotIn("recovered_from", status)
        self.assertIs(self.etta("rebuild", home=other, now=at(15))["identical"], True)
        self.assertEqual(self.etta("doctor", home=other, now=at(16))["home"]["state"], "ok")

    def test_a_missing_placement_record_makes_the_export_incomplete(self):
        self.init()
        placed = self.placement()
        whole = self.etta("export", now=at(9))
        self.assertEqual((whole["complete"], whole["carried"]["quiz_records"]), (True, 1))
        month = os.path.join(self.home, "quizzes", "2026-12")
        for name in os.listdir(month):
            if name.startswith(placed["quiz_id"]):
                os.remove(os.path.join(month, name))
        lacking = self.etta("export", now=at(10))
        self.assertIs(lacking["complete"], False)
        self.assertEqual([item for item in lacking["left_out"] if "missing" in item],
                         [{"missing": "quiz_records", "count": 1, "reason": transfer.REASON_MISSING_QUIZZES}])
        self.assertIn("This folder lacks 1 quiz record of your record", lacking["say"])

    def test_a_placement_quiz_that_was_discarded_is_not_expected(self):
        self.init()
        probes = self.etta("placement", "probes")["probes"]
        quiz = [dict(mc("Probe: " + probe["title"]), concept_id=probe["id"]) for probe in probes]
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  "--kind", "placement", "--file", self.write("placement.json", quiz), now=at(1))
        self.etta("quiz", "discard", now=at(2))
        self.etta("placement", "skip", now=at(3))
        out = self.etta("export", now=at(4))
        self.assertIs(out["complete"], True, "a quiz that was never recorded has no record to carry")

    def test_a_name_that_is_not_valid_text_does_not_stop_the_export(self):
        self.init()
        try:
            with open(os.path.join(os.fsencode(self.home), b"notes-\xff.txt"), "wb") as handle:
                handle.write(b"mine\n")
        except OSError:
            self.skipTest("this file system refuses a name that is not valid UTF-8")
        out = self.etta("export")
        self.assertIs(out["complete"], False)
        self.assertIn({"path": "notes-\ufffd.txt", "reason": partkeys.REASON_NAME_NOT_CARRIED}, out["left_out"])
        self.assertIn("1 file or folder whose name Etta cannot carry stays on this device only.", out["say"])
        checked = transfer.check_zip(os.path.join(self.home, out["path"]))
        self.assertNotIn("notes", " ".join(entry["path"] for entry in checked["files"]))


class CheckedBeforeWritten(ExportCase):

    def test_a_state_recovered_from_the_copy_is_exported_whole(self):
        self.study()
        whole = store.load(self.home)
        empty(self.path("state.json"))                  # state.json.bak is one change behind
        state = store.load(self.home)
        self.assertEqual(state["_recovered_from"], "state.json.bak")
        before = snapshot(self.home)
        out, zip_path = self.export(state=state)
        self.assertEqual(out["recovered_from"], "state.json.bak")
        self.assertEqual({rel: value for rel, value in snapshot(self.home).items() if rel in before}, before)
        checked = transfer.check_zip(zip_path)
        self.assertEqual((checked["state"]["seq"], len(checked["state"]["concepts"])), (whole["seq"], 5))
        with zipfile.ZipFile(zip_path) as archive:
            self.assertEqual(archive.read("state.json"), store.snapshot_bytes(state))
            self.assertEqual(archive.read("state.json.bak"), read_bytes(self.path("state.json.bak")))
        dry = transfer.import_bundle(self.fresh_home(), zip_path)
        self.assertEqual(dry["would_import"]["concepts"], 5, "the dry run counts the recovered state")

    def test_a_missing_state_json_is_carried_in_the_usual_order(self):
        self.study()
        os.remove(self.path("state.json"))
        out, zip_path = self.export()
        self.assertEqual(out["recovered_from"], "state.json.bak")
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()[1:]
        self.assertIn("state.json", names)
        self.assertEqual(names, sorted(names, key=lambda rel: (partkeys.part_key(rel), rel)))
        self.assertTrue(transfer.import_zip(self.fresh_home(), zip_path, now=LATER)["applied"])

    def test_a_state_that_a_save_has_healed_is_copied_as_it_is(self):
        self.study()
        empty(self.path("state.json"))
        state = store.load(self.home)
        state["xp"]["total"] += 1
        store.commit(self.home, state, "test_setup", {}, EXPORTED - timedelta(hours=1))
        self.assertEqual(state["_recovered_from"], "state.json.bak", "the loaded state still says so")
        out, zip_path = self.export(state=state)
        self.assertNotIn("recovered_from", out)
        listed = {item["path"]: item for item in self.manifest(zip_path)["files"]}
        self.assertEqual(listed["state.json"]["mtime_ns"], str(os.stat(self.path("state.json")).st_mtime_ns))
        with zipfile.ZipFile(zip_path) as archive:
            self.assertEqual(archive.read("state.json"), read_bytes(self.path("state.json")))

    def test_a_hole_in_the_history_of_a_recovered_folder_is_named(self):
        self.study()
        empty(self.path("state.json"))
        os.remove(self.path("state.json.bak"))
        for name in os.listdir(self.path("backups")):
            os.remove(self.path("backups", name))
        os.remove(sorted(store.history_paths(self.home))[2])          # one day's change is gone
        state = store.load(self.home)
        self.assertEqual((state["_recovered_from"], state["_log_missing"]), ("history", 1))
        out, zip_path = self.export(state=state)
        self.assertEqual((out["recovered_from"], out["complete"]), ("history", False))
        self.assertIn({"missing": "history_events", "count": 1, "reason": transfer.REASON_MISSING_HISTORY},
                      out["left_out"])
        self.assertIs(transfer.check_zip(zip_path)["complete"], False)

    def test_an_export_an_import_would_refuse_is_not_written_and_the_earlier_one_stays(self):
        self.study()
        good, zip_path = self.export()
        kept = read_bytes(zip_path)
        for name in ("state.json", "state.json.bak"):
            empty(self.path(name))
        before = snapshot(self.home)
        with self.assertRaises(EttaError) as caught:
            # Every file as it is on disk: the zip would hold no state an import can read.
            transfer.export_zip(self.home, good["path"], now=EXPORTED, verbatim=True)
        self.assertEqual(caught.exception.code, "E_BAD_EXPORT")
        self.assertIn("state.json is missing or damaged", caught.exception.message)
        self.assertIn("any earlier export is as it was", caught.exception.message)
        self.assertTrue(caught.exception.fix)
        self.assertEqual(read_bytes(zip_path), kept, "the earlier export is untouched")
        self.assertEqual(snapshot(self.home), before, "a refused command leaves every file as it was")
        self.assertEqual(sorted(os.listdir(self.path("exports"))), [os.path.basename(zip_path)])

    def test_whatever_the_check_refuses_nothing_is_written(self):
        self.study()
        refusal = EttaError("E_BAD_IMPORT", "this export holds something an import refuses.", "fix")
        with mock.patch.object(transfer, "_check", side_effect=refusal):
            with self.assertRaises(EttaError) as caught:
                self.export()
        self.assertEqual(caught.exception.code, "E_BAD_EXPORT")
        self.assertFalse(os.path.exists(self.path("exports")))

    def test_the_check_is_the_one_an_import_makes(self):
        self.rich_folder()
        seen = []
        real = transfer._check

        def watch(path, data):
            seen.append(data)
            return real(path, data)
        with mock.patch.object(transfer, "_check", side_effect=watch):
            out, zip_path = self.export()
            checked = transfer.check_zip(zip_path)
        self.assertEqual(seen, [read_bytes(zip_path), None], "the bytes checked are the bytes written")
        self.assertEqual(checked["carried"], out["carried"])

    def test_the_copy_made_before_a_join_holds_the_files_as_they_are_on_disk(self):
        self.study()
        empty(self.path("state.json"))
        rel = syncjoin._write_copy(self.home, self.home, syncjoin.BEFORE_LINK_NAME % "2026-12-20", EXPORTED)
        hashes = syncjoin._zip_hashes(self.home, rel)
        self.assertEqual(hashes["state.json"], sha256(b""), "the join compares this copy with the folder")
        self.assertEqual(hashes["state.json.bak"], sha256(read_bytes(self.path("state.json.bak"))))
        empty(self.path("state.json.bak"))
        before = snapshot(self.home)
        with self.assertRaises(EttaError) as caught:
            syncjoin._write_copy(self.home, self.home, syncjoin.BEFORE_LINK_NAME % "2026-12-20", EXPORTED)
        self.assertEqual(caught.exception.code, "E_BAD_EXPORT")
        self.assertEqual(snapshot(self.home), before, "no copy that cannot be read back is left behind")

    def test_the_copy_made_before_a_new_link_carries_the_recovered_state(self):
        self.study()
        for name in ("state.json", "state.json.bak"):
            empty(self.path(name))
        state = store.load(self.home)
        out = transfer.export_zip(self.home, "exports/etta-before-link-2026-12-20.zip", now=EXPORTED, state=state)
        self.assertTrue(out["recovered_from"].startswith("backups/"))
        checked = transfer.check_zip(self.path("exports", "etta-before-link-2026-12-20.zip"))
        self.assertEqual(len(checked["state"]["concepts"]), 5)


# --- what the import reports and what it leaves alone (S1, S2) ---------------------------------------

class ImportReport(ExportCase):

    def test_the_applied_report_counts_the_record_as_it_loads(self):
        self.study()
        _, zip_path = self.export()
        behind = json.loads(read_bytes(self.path("state.json.bak")).decode("utf-8"))
        self.assertEqual(len(behind["concepts"]), 4, "the copy is one change behind")
        # An export as an earlier version wrote it from a folder whose last save was cut short:
        # its state.json lacks the last change, which its history holds.
        stale = rewritten(zip_path, os.path.join(self.tmp, "stale.zip"),
                          {"state.json": read_bytes(self.path("state.json.bak"))})
        fresh = self.fresh_home()
        self.assertEqual(transfer.import_bundle(fresh, stale)["would_import"]["concepts"], 4)
        report = transfer.import_zip(fresh, stale, now=LATER)
        self.assertEqual(len(store.load(fresh)["concepts"]), 5)
        self.assertEqual((report["imported"]["concepts"], report["imported"]["attempted"]), (5, 5))
        self.assertEqual(report["imported"]["xp"], 50)
        self.assertNotIn("would_import", report)
        (event,) = [e for e in store.iter_events(fresh) if e["type"] == "import"]
        self.assertEqual(event["payload"]["concepts"], 5)
        self.assertEqual(store.load(fresh)["imports"][-1]["concepts"], 5)


class NothingOfTheLearnersIsOverwritten(ExportCase):

    def setUp(self):
        super().setUp()
        self.rich_folder()
        self.out, self.zip_path = self.export()
        self.fresh = self.fresh_home()

    def test_a_file_of_the_learners_own_that_differs_blocks_the_import(self):
        store.write_text(self.fresh, "lessons/physics/kinematics.md", "# My own notes\n")
        before = snapshot(self.fresh)
        dry = transfer.import_bundle(self.fresh, self.zip_path)
        self.assertIs(dry["can_apply"], False)
        self.assertIn("lessons/physics/kinematics.md", dry["blocked"])
        self.assertIn("never overwrites it", dry["blocked"])
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.fresh, self.zip_path, apply=True, now=LATER)
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
        self.assertIn("new, empty folder", caught.exception.fix)
        self.assertEqual(snapshot(self.fresh), before, "nothing was written")
        self.assertEqual(read_bytes(os.path.join(self.fresh, "lessons", "physics", "kinematics.md")),
                         b"# My own notes\n")

    def test_every_file_in_the_way_is_counted(self):
        store.write_text(self.fresh, "lessons/physics/kinematics.md", "# Mine\n")
        store.write_text(self.fresh, "charts/slope.svg", "<svg>mine</svg>")
        dry = transfer.import_bundle(self.fresh, self.zip_path)
        self.assertIn("charts/slope.svg (and 1 more)", dry["blocked"])

    def test_the_same_file_and_the_views_are_no_obstacle(self):
        # A file that is already the export's (an import that stopped part-way and is run again),
        # and the two views, which the engine draws again, do not block.
        store.write_text(self.fresh, "lessons/physics/kinematics.md", "# Kinematics\n")
        store.write_text(self.fresh, "dashboard.html", "<html>the new folder's own</html>")
        store.write_text(self.fresh, "PROGRESS.md", "# Nothing yet\n")
        store.write_text(self.fresh, "lessons/mine.md", "# Only here\n")
        self.assertIs(transfer.import_bundle(self.fresh, self.zip_path)["can_apply"], True)
        report = transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        self.assertIs(report["applied"], True)
        self.assertEqual(read_bytes(os.path.join(self.fresh, "dashboard.html")), b"<html></html>")
        self.assertEqual(read_bytes(os.path.join(self.fresh, "lessons", "mine.md")), b"# Only here\n")

    def test_a_json_export_overwrites_nothing_because_it_is_not_read(self):
        # C165: until 1.15 a one-file JSON export was imported, and held to the same rule (a
        # differing file of the learner's blocks it). It is no longer read at all: whatever
        # files it names, the folder is left as it was, with or without a file in the way.
        json_path = os.path.join(self.tmp, "etta-export-2026-12-20.json")
        with open(json_path, "w", encoding="utf-8") as handle:
            handle.write(json_export(store.load(self.home),
                                     files={"lessons/algebra/notes.md": "# The exported notes\n"}))
        for own in ("# My own notes\n", "# The exported notes\n"):
            store.write_text(self.fresh, "lessons/algebra/notes.md", own)
            before = snapshot(self.fresh)
            for apply in (False, True):
                with self.assertRaises(EttaError) as caught:
                    transfer.import_bundle(self.fresh, json_path, apply=apply, now=LATER)
                self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
            self.assertEqual(snapshot(self.fresh), before)
        self.assertEqual(store.load(self.fresh)["seq"], 0)

    def test_the_dry_run_says_a_quiz_in_progress_will_be_discarded(self):
        self.assertNotIn("would_discard_quiz", transfer.import_bundle(self.fresh, self.zip_path))
        store.write_pending(self.fresh, {"quiz_id": "q-20261225-160500-placement", "kind": "placement",
                                         "sealed": "x", "answers": {"q1": "2"}})
        before = snapshot(self.fresh)
        dry = transfer.import_bundle(self.fresh, self.zip_path)
        self.assertIs(dry["can_apply"], True, "the quiz does not block: the learner is told first")
        self.assertEqual((dry["would_discard_quiz"]["quiz_id"], dry["would_discard_quiz"]["kind"]),
                         ("q-20261225-160500-placement", "placement"))
        self.assertIn("discards it and any answers given so far", dry["would_discard_quiz"]["say"])
        self.assertIn("Tell the learner before you apply", dry["would_discard_quiz"]["say"])
        self.assertEqual(snapshot(self.fresh), before)
        report = transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        self.assertEqual(report["discarded_quiz"], {"quiz_id": "q-20261225-160500-placement", "kind": "placement"})
        self.assertNotIn("would_discard_quiz", report)
        self.assertEqual(store.read_pending(self.fresh)["quiz_id"], "q-20261220-140000-alg_002",
                         "the exported record's own quiz in progress took its place")

    def test_the_learners_own_files_under_archive_and_pending_are_kept(self):
        # C059: only the engine's own two files there (archive/history.jsonl and pending/quiz.json)
        # are the record's. Anything else under those names is the learner's, at any depth.
        own = {"Archive/2019/taxes.txt": b"2019\n", "archive/deep/a/b/c.txt": b"deep\n",
               "Pending/invoice.txt": b"invoice\n", "pending/todo.txt": b"to do\n"}
        for rel, data in own.items():
            write_bytes(os.path.join(self.fresh, *rel.split("/")), data)
        store.write_pending(self.fresh, {"quiz_id": "q-20261225-160500-placement", "kind": "placement",
                                         "sealed": "x"})
        self.assertIs(transfer.import_bundle(self.fresh, self.zip_path)["can_apply"], True)
        report = transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        self.assertIs(report["applied"], True)
        for rel, data in own.items():
            self.assertEqual(read_bytes(os.path.join(self.fresh, *rel.split("/"))), data, rel)
            self.assertNotIn(rel, report["removed"])
        self.assertEqual(store.read_pending(self.fresh)["quiz_id"], "q-20261220-140000-alg_002",
                         "the engine's own two files there are still replaced")
        self.assertEqual(read_bytes(os.path.join(self.fresh, "archive", "history.jsonl")),
                         read_bytes(self.path("archive", "history.jsonl")))

    def test_a_file_of_the_learners_own_under_archive_that_differs_blocks_the_import(self):
        # C059: such a file is one of the learner's, so it is never overwritten either.
        write_bytes(self.path("archive", "old-notes.txt"), b"from the other computer\n")
        _, zip_path = self.export()
        write_bytes(os.path.join(self.fresh, "archive", "old-notes.txt"), b"my own\n")
        dry = transfer.import_bundle(self.fresh, zip_path)
        self.assertIs(dry["can_apply"], False)
        self.assertIn("archive/old-notes.txt", dry["blocked"])
        self.assertEqual(read_bytes(os.path.join(self.fresh, "archive", "old-notes.txt")), b"my own\n")

    def test_a_quiz_that_will_not_be_discarded_is_not_announced(self):
        store.write_pending(self.home, {"quiz_id": "q-20261220-150000-alg_003", "kind": "standard", "sealed": "x"})
        dry = transfer.import_bundle(self.home, self.zip_path)      # blocked: this folder holds progress
        self.assertIs(dry["can_apply"], False)
        self.assertNotIn("would_discard_quiz", dry)
        write_bytes(os.path.join(self.fresh, "pending", "quiz.json"), b"{ torn")
        damaged = transfer.import_bundle(self.fresh, self.zip_path)["would_discard_quiz"]
        self.assertEqual((damaged["quiz_id"], damaged["kind"]), (None, None))
        self.assertIn("its file is damaged", damaged["say"])


# --- which quiz records the folder should hold (S6) ------------------------------------------------------

class MissingQuizRecords(ExportCase):

    def missing(self, out):
        return {item["missing"]: item["count"] for item in out["left_out"] if "missing" in item}

    def test_every_field_of_a_row_that_names_a_quiz_is_checked(self):
        self.study()
        earlier, newer, testout = ("q-20261216-090000-alg_002", "q-20261217-090000-alg_002",
                                   "q-20261215-090000-alg_001")
        state = store.load(self.home)
        store.set_row(state, "alg_002", dict(store.row(state, "alg_002"), last_quiz=newer,
                                             quiz_ids=[newer, earlier]))
        store.set_row(state, "alg_001", dict(store.row(state, "alg_001"), last_testout=testout,
                                             quiz_ids=[testout]))
        store.commit(self.home, state, "test_setup", {}, EXPORTED - timedelta(hours=1))
        # C346: the two entries that are not quiz ids were once saved with the rest. A save
        # now refuses them, so they are written into the file by hand, as damage would be.
        path = os.path.join(self.home, "state.json")
        with open(path, encoding="utf-8") as handle:
            held = json.load(handle)
        held["concepts"]["alg_002"]["quiz_ids"] += [7, None]
        held["checksum"] = store.checksum(held)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(held, handle)
        for quiz_id in (QUIZ_ID, newer):
            store.save_quiz_record(self.home, whole_record(quiz_id))
        out, _ = self.export()
        self.assertEqual(self.missing(out), {"quiz_records": 2}, "the earlier attempt and the test-out")
        self.assertIs(out["complete"], False)
        for quiz_id in (earlier, testout):
            store.save_quiz_record(self.home, whole_record(quiz_id))
        out, _ = self.export()
        self.assertEqual(self.missing(out), {})
        self.assertIs(out["complete"], True)

    def test_the_placement_quiz_is_the_one_handed_in_last_before_the_placement(self):
        state = store.load(self.home)
        day = START + timedelta(hours=1)
        for seq, (kind, payload) in enumerate((
                ("quiz_new", {"quiz_id": "q-20261214-160000-placement", "kind": "placement"}),
                ("quiz_submit", {"quiz_id": "q-20261214-160000-placement"}),
                ("quiz_expired", {"quiz_id": "q-20261214-160000-placement", "kind": "placement"}),
                ("quiz_new", {"quiz_id": "q-20261214-170000-placement-2", "kind": "placement"}),
                ("quiz_submit", {"quiz_id": "q-20261214-170000-placement-2"}),
                ("placement", {"skipped": False}))):
            state["xp"]["total"] += 1                     # any change, so that each event is saved
            store.commit(self.home, state, kind, payload, day + timedelta(minutes=seq))
        # C165: asked of the two functions the export itself uses. (transfer._own_history, which
        # gave both answers at once, served only the writer of the one-file JSON export.)
        self.assertEqual(transfer.record_check(self.home, store.load(self.home))["history"]["missing"], 0)
        self.assertEqual(transfer._recorded_quizzes(self.home), {"q-20261214-170000-placement-2"})
        out, _ = self.export()
        self.assertEqual(self.missing(out), {"quiz_records": 1})
        store.save_quiz_record(self.home, whole_record("q-20261214-170000-placement-2", "placement"))
        self.assertEqual(self.missing(self.export()[0]), {})


# --- what an import would refuse stays out of the export, and is named (S7) -----------------------

class WhatAnImportWouldRefuse(ExportCase):

    @unittest.skipUnless(POSIX, "a backslash is part of a file name only where \"/\" separates names")
    def test_a_name_with_a_backslash_is_left_out_and_named(self):
        self.study(1)
        write_bytes(self.path("notes\\math.txt"), b"a single file whose name holds a backslash\n")
        write_bytes(self.path("win\\dir", "inside.txt"), b"in a folder of that kind\n")
        write_bytes(self.path("notes", "plain.txt"), b"carried\n")
        found = partkeys.carried_files(self.home)
        carried = [item["path"] for items in found["parts"].values() for item in items]
        self.assertIn("notes/plain.txt", carried)
        self.assertEqual([path for path in carried if "\\" in path], [])
        self.assertIn({"path": "notes\\math.txt", "reason": partkeys.REASON_NAME_NOT_CARRIED}, found["not_carried"])
        self.assertIn({"path": "win\\dir/", "reason": partkeys.REASON_NAME_NOT_CARRIED}, found["not_carried"],
                      "a folder of that kind is listed once and not looked inside")

        out, zip_path = self.export()
        self.assertIs(out["complete"], False)
        named = {item["path"]: item["reason"] for item in out["left_out"] if "path" in item}
        self.assertEqual(named["notes\\math.txt"], partkeys.REASON_NAME_NOT_CARRIED)
        self.assertEqual(named["win\\dir/"], partkeys.REASON_NAME_NOT_CARRIED)
        self.assertIn("2 files or folders whose names Etta cannot carry stay on this device only.", out["say"])
        report = transfer.import_zip(self.fresh_home(), zip_path, now=LATER)
        self.assertIs(report["applied"], True, "one such file no longer makes the whole export unusable")
        self.assertIs(report["complete_at_export"], False)

    @unittest.skipUnless(POSIX, "a colon is part of a file name only where \"/\" separates names")
    def test_a_name_that_reads_as_a_drive_is_named_too(self):
        self.study(1)
        write_bytes(self.path("c:notes.txt"), b"not a plain path on every device\n")
        out, zip_path = self.export()
        self.assertIn({"path": "c:notes.txt", "reason": partkeys.REASON_NOT_A_PATH}, out["left_out"])
        self.assertIs(out["complete"], False, "it used to be left out without a word")
        self.assertIn("1 file or folder whose name Etta cannot carry stays on this device only.", out["say"])
        with zipfile.ZipFile(zip_path) as archive:
            self.assertNotIn("c:notes.txt", archive.namelist())

    def test_a_file_larger_than_an_import_takes_is_left_out_and_named(self):
        self.study(1)
        limit = 200000
        store.write_raw(self.home, "lessons/algebra/recording.dat", b"r" * (limit + 1), None)
        store.write_raw(self.home, "lessons/algebra/notes.md", b"n" * limit, None)
        with mock.patch.object(C, "IMPORT_FILE_MAX_BYTES", limit):
            out, zip_path = self.export()
            checked = transfer.check_zip(zip_path)
        self.assertIs(out["complete"], False)
        self.assertIn({"path": "lessons/algebra/recording.dat", "size": limit + 1,
                       "reason": transfer.REASON_IMPORT_FILE_TOO_LARGE}, out["left_out"])
        paths = [entry["path"] for entry in checked["files"]]
        self.assertIn("lessons/algebra/notes.md", paths, "a file of exactly the limit is carried")
        self.assertNotIn("lessons/algebra/recording.dat", paths)
        self.assertIn("1 file beyond the sizes Etta carries stays on this device only.", out["say"])
        self.assertIn("64 MB", transfer.REASON_IMPORT_FILE_TOO_LARGE)

    def test_files_beyond_what_an_import_takes_in_all_are_left_out_and_named(self):
        self.study(1)
        store.write_raw(self.home, "lessons/algebra/a.md", b"a" * 25000, None)
        store.write_raw(self.home, "lessons/algebra/b.md", b"b" * 25000, None)
        store.write_raw(self.home, "lessons/algebra/c.md", b"c" * 4000, None)
        record = sum(item["size"] for items in partkeys.carried_files(self.home)["parts"].values()
                     for item in items if transfer._is_record_file(item["path"]))
        with mock.patch.object(C, "IMPORT_TOTAL_MAX_BYTES", record + 30000):
            out, zip_path = self.export()
            checked = transfer.check_zip(zip_path)
        self.assertEqual([item for item in out["left_out"] if item.get("reason") == transfer.REASON_IMPORT_FULL],
                         [{"path": "lessons/algebra/b.md", "size": 25000, "reason": transfer.REASON_IMPORT_FULL}])
        self.assertIs(out["complete"], False)
        paths = [entry["path"] for entry in checked["files"]]
        for rel in ("state.json", "etta.json", "lessons/algebra/a.md", "lessons/algebra/c.md"):
            self.assertIn(rel, paths, "the record's own files first, then what still fits")
        self.assertLessEqual(checked["bytes"], record + 30000)
        self.assertIn("2 GB", transfer.REASON_IMPORT_FULL)

    def test_the_in_memory_check_reads_the_same_zip_a_file_holds(self):
        self.rich_folder()
        _, zip_path = self.export()
        from_file = transfer.check_zip(zip_path)
        in_memory = transfer._check("this export", read_bytes(zip_path))
        self.assertEqual(dict(in_memory, path=None), dict(from_file, path=None))
        with self.assertRaises(EttaError) as caught:
            transfer._check("this export", io.BytesIO(b"not a zip").getvalue())
        self.assertEqual(caught.exception.code, "E_BAD_IMPORT")


class WhichEngine(unittest.TestCase):

    def test_these_tests_run_the_engine_beside_them(self):
        engine = os.path.dirname(os.path.abspath(transfer.__file__))
        self.assertEqual(os.path.dirname(engine), os.path.abspath(_paths.SCRIPTS_DIR))
        self.assertEqual(os.path.dirname(os.path.abspath(etta.__file__)), os.path.abspath(_paths.SCRIPTS_DIR))


if __name__ == "__main__":
    unittest.main()
