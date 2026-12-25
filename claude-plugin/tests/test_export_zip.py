"""The lossless export zip and its import (docs/design/SYNC.md, sections 8.1 and 11.1).

What is promised:
  - `export` writes exports/etta-export-<date>.zip: its list of contents (etta-export.json)
    first, then every file the shared record carries, byte for byte, with no size cap. A heavy
    year's quiz records all go in, where the JSON export left most of them out.
  - What stays behind is named in left_out with its reason: backups/, exports/, .etta-sync/,
    files beyond the size limits, links, and any part the shared record could not vouch for
    ("not held"). The reply says whether the export is complete, and gives a sentence to relay.
  - Above 25 MB the reply warns that the file is too large to rely on attaching to a chat.
  - An import is recognized by its first bytes. A zip is checked whole before anything is
    written, goes only into a fresh home, arrives byte for byte with its exact modification
    times, and gets one import event after its history, so rebuild works. JSON exports of
    versions 2 and 3 still import.
  - Escaping paths, oversize files, bad hashes and lists that do not match are refused, and
    nothing is written.
"""

import hashlib
import json
import os
import random
import shutil
import sys
import tempfile
import time
import unittest
import warnings
import zipfile
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import constants as C  # noqa: E402
from ettalib import partkeys, store, syncids, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

from test_surfaces_transfer import json_export  # noqa: E402

START = datetime(2026, 12, 14, 15, 0, 0, tzinfo=timezone.utc)
EXPORTED = datetime(2026, 12, 20, 15, 0, 0, tzinfo=timezone.utc)
LATER = datetime(2026, 12, 25, 16, 0, 0, tzinfo=timezone.utc)
QUIZ_ID = "q-20261218-101500-alg_001"
OLD_NANOSECONDS = 1234567890123456789       # February 13, 2009, with every digit of the nanoseconds set


def snapshot(folder):
    """{relative path: (SHA-256, modification time in nanoseconds)} of every ordinary file."""
    out = {}
    for base, folders, names in os.walk(folder):
        folders.sort()
        for name in names:
            full = os.path.join(base, name)
            if os.path.islink(full):
                continue
            with open(full, "rb") as handle:
                digest = hashlib.sha256(handle.read()).hexdigest()
            rel = os.path.relpath(full, folder).replace(os.sep, "/")
            out[rel] = (digest, os.stat(full).st_mtime_ns)
    return out


def read_bytes(path):
    with open(path, "rb") as handle:
        return handle.read()


def write_bytes(path, data, mtime_ns=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)
    if mtime_ns is not None:
        os.utime(path, ns=(mtime_ns, mtime_ns))


def quiz_record(quiz_id, day, rng, questions=10):
    """A recorded quiz of the size a real one has (about 9 KB with ten questions)."""
    words = ["slope", "intercept", "vector", "force", "energy", "integral", "matrix", "limit", "angle", "mass"]

    def text(n):
        return " ".join(rng.choice(words) for _ in range(n))
    review = [{"id": "q%d" % n, "prompt": text(60), "verdict": rng.choice(["correct", "incorrect"]),
               "your_answer": text(12), "correct_answer": text(12), "feedback": text(40)}
              for n in range(1, questions + 1)]
    # C418: this record once held no "title", "questions" or "results". A record's file is now
    # read as a quiz's record only if it holds what every reader of one uses
    # (store.quiz_record_fault), and an export of a folder with one that does not is not
    # complete, so they are here. The score is the one ten questions give, whatever `questions`.
    return {"quiz_id": quiz_id, "kind": "standard", "concept": quiz_id.split("-")[-1], "title": text(3),
            "date": day, "questions": [{"id": entry["id"], "prompt": entry["prompt"]} for entry in review],
            "results": [{"id": entry["id"], "verdict": entry["verdict"], "score": None} for entry in review],
            "score": {"correct": 7, "total": 10, "percent": 70}, "passed": False, "review": review}


class ExportCase(unittest.TestCase):
    """A learner's Etta folder in a temporary folder, with the clock pinned."""

    def setUp(self):
        self._old_now = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = "2026-12-20T15:00:00Z"
        self.tmp = tempfile.mkdtemp(prefix="etta-zip-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "Etta")
        self.state = store.init_home(self.home, {"daily_goal_minutes": 30}, {"name": "Ada"}, START)

    def tearDown(self):
        if self._old_now is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = self._old_now

    # --- building a learner's folder ---

    def study(self, days=5):
        """A few days of recorded changes, one a day, each in its own history day file."""
        self.state["onboarding"] = {"complete": True, "placement": None}
        for n in range(days):
            cid = "alg_%03d" % (n + 1)
            row = store.row(self.state, cid)
            row.update(attempts=1, mastery=0.9, last_attempt=(START + timedelta(days=n)).date().isoformat())
            if n == 3:
                row["last_quiz"] = QUIZ_ID
            store.set_row(self.state, cid, row)
            self.state["xp"]["total"] += 10
            store.commit(self.home, self.state, "test_setup", {"n": n}, START + timedelta(days=n, hours=1))

    def rich_folder(self):
        """Every kind of file an Etta folder holds, none of them beyond a limit."""
        self.study()
        rng = random.Random(3)
        store.save_quiz_record(self.home, quiz_record(QUIZ_ID, "2026-12-18", rng))
        store.write_text(self.home, "quizzes/2026-12/%s.md" % QUIZ_ID, "# Quiz\n\nScore: 7 of 10\n")
        store.write_text(self.home, "charts/%s-fig1.svg" % QUIZ_ID, "<svg xmlns='http://www.w3.org/2000/svg'/>")
        store.write_text(self.home, "charts/slope.svg", "<svg/>")
        store.write_text(self.home, "lessons/algebra/alg_001-linear-equations.md", "# Linear equations\n\u00e9\n")
        store.write_text(self.home, "lessons/physics/kinematics.md", "# Kinematics\n")
        store.write_text(self.home, "projects/alg_proj_01/BRIEF.md", "# Brief\n")
        store.write_raw(self.home, "projects/alg_proj_01/photo.jpg", bytes(range(256)) * 300, OLD_NANOSECONDS)
        store.write_text(self.home, "dashboard.html", "<html></html>")
        store.write_text(self.home, "PROGRESS.md", "# Progress\n")
        store.write_text(self.home, "notes/caf\u00e9 ideas.txt", "free text\n")
        store.write_pending(self.home, {"quiz_id": "q-20261220-140000-alg_002", "sealed": "x"})
        # C165: nothing writes this file any more (the import of a one-file JSON export did);
        # one that a folder holds is carried like any other file under archive/.
        write_bytes(self.path("archive", "history.jsonl"),
                    b'{"compact":true,"date":"2026-11-01","patch":{"concepts":{"alg_009":{"mastery":0.5}}},'
                    b'"seq":1,"type":"quiz_record"}\n')
        # Files that are never carried.
        write_bytes(self.path("exports", "older-export.zip"), b"PK old")
        write_bytes(self.path(".etta-sync", "base.json"), b"{}")
        write_bytes(self.path("lessons", "algebra", "draft.md.tmp"), b"half")
        write_bytes(self.path("__pycache__", "x.pyc"), b"cache")
        self.state = store.load(self.home)

    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def export(self, home=None, state=None, now=EXPORTED):
        out = transfer.export_bundle(home or self.home, state or store.load(home or self.home), now)
        return out, os.path.join(home or self.home, *out["path"].split("/"))

    def fresh_home(self, name="Laptop", at=LATER):
        fresh = os.path.join(self.tmp, name, "Etta")
        store.init_home(fresh, {"daily_goal_minutes": 15}, {"name": "Someone"}, at)
        return fresh

    def manifest(self, zip_path):
        with zipfile.ZipFile(zip_path) as archive:
            return json.loads(archive.read(archive.namelist()[0]).decode("utf-8"))

    def run_etta(self, home, *args, now="2026-12-25T17:00:00Z"):
        code, out = etta.run(["--home", home, "--now", now] + [str(arg) for arg in args])
        self.assertEqual(code, 0, out)
        return out


# --- what the export holds ------------------------------------------------------------------------

class ExportContents(ExportCase):

    def test_its_list_comes_first_then_every_carried_file_byte_for_byte(self):
        self.rich_folder()
        out, zip_path = self.export()
        self.assertEqual(out["path"], "exports/etta-export-2026-12-20.zip")
        expected = sorted(item["path"] for items in partkeys.carried_files(self.home)["parts"].values()
                          for item in items)
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
            self.assertEqual(names[0], "etta-export.json")
            self.assertEqual(sorted(names[1:]), expected)
            for name in names[1:]:
                self.assertEqual(archive.read(name), read_bytes(self.path(*name.split("/"))), name)
                self.assertEqual(archive.getinfo(name).compress_type, zipfile.ZIP_DEFLATED)
        manifest = self.manifest(zip_path)
        self.assertEqual([item["path"] for item in manifest["files"]], names[1:])
        for item in manifest["files"]:
            full = self.path(*item["path"].split("/"))
            self.assertEqual(item["size"], os.path.getsize(full))
            self.assertEqual(item["sha256"], hashlib.sha256(read_bytes(full)).hexdigest())
            self.assertEqual(item["mtime_ns"], str(os.stat(full).st_mtime_ns), "the time is text, to the nanosecond")
        self.assertEqual(manifest["learner"], {"created_at": "2026-12-14T15:00:00Z", "name": "Ada"})
        self.assertEqual((manifest["export_version"], manifest["skill_version"], manifest["complete"]),
                         (C.EXPORT_VERSION, C.SKILL_VERSION, True))
        self.assertEqual(manifest["left_out"], out["left_out"])
        self.assertEqual(out["files"], len(expected))

    def test_the_pending_quiz_the_archive_the_views_and_other_files_go_in(self):
        self.rich_folder()
        out, zip_path = self.export()
        with zipfile.ZipFile(zip_path) as archive:
            names = set(archive.namelist())
        for rel in ("pending/quiz.json", "archive/history.jsonl", "dashboard.html", "PROGRESS.md",
                    "notes/caf\u00e9 ideas.txt", "projects/alg_proj_01/photo.jpg", "charts/slope.svg",
                    "charts/%s-fig1.svg" % QUIZ_ID, "quizzes/2026-12/%s.json" % QUIZ_ID, "state.json.bak"):
            self.assertIn(rel, names)
        self.assertEqual(out["carried"], {
            "files": len(names) - 1, "bytes": out["carried"]["bytes"], "history_days": 5, "quiz_records": 1,
            "quiz_reports": 1, "quiz_figures": 1, "lesson_files": 2, "charts": 1, "project_files": 2,
            "record_files": 4, "views": 2, "archive_files": 1, "other_files": 1})

    def test_what_is_never_carried_is_named_and_the_export_is_still_complete(self):
        self.rich_folder()
        out, zip_path = self.export()
        self.assertIs(out["complete"], True)
        self.assertEqual(out["left_out"], [
            {"path": ".etta-sync/", "reason": partkeys.REASON_SYNC_STATE},
            {"path": "backups/", "reason": partkeys.REASON_BACKUPS},
            {"path": "exports/", "reason": partkeys.REASON_EXPORTS}])
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
        for rel in names:
            self.assertFalse(rel.endswith(".tmp") or "__pycache__" in rel or rel.startswith(
                ("backups/", "exports/", ".etta-sync/")), rel)
        self.assertEqual(out["say"], "Your whole Etta record is saved in etta-export-2026-12-20.zip (%s), in the "
                         "exports folder of your Etta folder." % transfer._size_words(out["bytes"]))

    def test_files_beyond_the_limits_and_links_stay_behind_and_are_named(self):
        self.study()
        big = C.PROJECT_FILE_MAX_BYTES + 1
        store.write_raw(self.home, "projects/p1/video.mp4", b"v" * big, None)
        store.write_raw(self.home, "projects/p1/small.png", b"p" * 10, None)
        store.write_raw(self.home, "huge.bin", b"h" * (C.OTHER_FILE_MAX_BYTES + 1), None)
        store.write_raw(self.home, "etta-export.json", b"{}", None)       # the name of the export's own list
        try:
            os.symlink(self.tmp, self.path("elsewhere"))
            linked = True
        except (OSError, NotImplementedError):
            linked = False
        out, zip_path = self.export()
        self.assertIs(out["complete"], False)
        named = {item["path"]: item for item in out["left_out"] if "path" in item}
        self.assertEqual(named["projects/p1/video.mp4"], {"path": "projects/p1/video.mp4", "size": big,
                                                          "reason": partkeys.REASON_PROJECT_FILE_TOO_LARGE})
        self.assertEqual(named["huge.bin"]["reason"], partkeys.REASON_OTHER_FILE_TOO_LARGE)
        self.assertEqual(named["etta-export.json"]["reason"], transfer.REASON_RESERVED_NAME)
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
        self.assertEqual(names.count("etta-export.json"), 1)
        self.assertIn("projects/p1/small.png", names)
        self.assertNotIn("projects/p1/video.mp4", names)
        self.assertNotIn("huge.bin", names)
        if linked:
            self.assertEqual(named["elsewhere"]["reason"], partkeys.REASON_LINK)
            self.assertNotIn("elsewhere", names)
            self.assertIn("2 files beyond the sizes Etta carries, 1 link to other places and your own file named "
                          "etta-export.json stay on this device only.", out["say"])
        # C414: this test once required the name etta-export-2026-12-20.zip here. An export that
        # is not complete has a name of its own, so it never takes the place of a complete one.
        self.assertTrue(out["say"].startswith("Your Etta record is saved in etta-export-2026-12-20-incomplete.zip ("))
        self.assertIn(", but not all of it.", out["say"])

    def test_a_part_the_shared_record_does_not_hold_is_left_out_and_named(self):
        self.rich_folder()
        write_bytes(self.path(".etta-sync", "base.json"),
                    json.dumps({syncids.BASE_NOT_HELD: ["quiz-2026-12-3", "core", "not a key"]}).encode("utf-8"))
        out, zip_path = self.export()
        self.assertIs(out["complete"], False)
        self.assertEqual(out["left_out"][-1], {"key": "quiz-2026-12-3", "reason": transfer.REASON_NOT_HELD,
                                               "what": "the quiz records of December 15 to 21, 2026"})
        self.assertEqual([item for item in out["left_out"] if item.get("key") == "core"], [],
                         "the core is never left out: the folder runs on it")
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
        self.assertNotIn("quizzes/2026-12/%s.json" % QUIZ_ID, names)
        self.assertIn("quizzes/2026-12/%s.md" % QUIZ_ID, names, "the report is another part")
        self.assertIn("state.json", names)
        self.assertIn("This device does not hold the quiz records of December 15 to 21, 2026, so it is not in it.",
                      out["say"])
        self.assertNotIn("lacks", out["say"], "a record left out with its part is not counted again as missing")

    def test_parts_are_described_in_words(self):
        cases = {
            "quiz-2026-12-3": "the quiz records of December 15 to 21, 2026",
            "log-2026-12-5": "the history of December 29 to 31, 2026",
            "report-2027-02-4": "the quiz reports and figures of February 22 to 28, 2027",
            "log-2028-02-5": "the history of February 29, 2028",
            "lessons-single_variable_calculus": "the lesson notes for single variable calculus",
            "project-alg_proj_01": "the files of project alg_proj_01",
            "charts": "the charts", "views": "the dashboard and progress page",
            "archive": "the files kept in the archive folder",      # C165: no import brings history there now
            "other": "the other files in the Etta folder",
        }
        for key, words in cases.items():
            self.assertEqual(transfer.describe_key(key), words, key)

    def test_zip_time_stamps_are_for_zip_tools_and_the_list_keeps_the_exact_time(self):
        self.study(1)
        store.write_text(self.home, "lessons/algebra/old.md", "# Old\n")
        os.utime(self.path("lessons", "algebra", "old.md"), ns=(0, 157766400 * 10 ** 9 + 5))   # 1975
        out, zip_path = self.export()
        with zipfile.ZipFile(zip_path) as archive:
            info = archive.getinfo("lessons/algebra/old.md")
            self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0), "a zip cannot hold a time before 1980")
            self.assertEqual(info.external_attr >> 16, 0o100644)
        listed = {item["path"]: item for item in self.manifest(zip_path)["files"]}
        self.assertEqual(listed["lessons/algebra/old.md"]["mtime_ns"], str(157766400 * 10 ** 9 + 5))

    def test_a_working_copy_that_lacks_records_says_so(self):
        self.study()
        out, _ = self.export()
        self.assertEqual([item for item in out["left_out"] if "missing" in item],
                         [{"missing": "quiz_records", "count": 1, "reason": transfer.REASON_MISSING_QUIZZES}])
        self.assertIs(out["complete"], False)
        for rel in sorted(store.history_paths(self.home))[:-1]:
            os.remove(rel)
        out, _ = self.export()
        missing = {item["missing"]: item["count"] for item in out["left_out"] if "missing" in item}
        # C063: 5, not 4. The count left out the record's first event (seq 0), which is in one
        # of the day files removed here, so a history lacking only that event counted as whole.
        self.assertEqual(missing, {"quiz_records": 1, "history_events": 5})
        # C414: this test once required "copy the learner's quizzes/ and history/ folders" here;
        # those two do not make a working copy whole, so the warning asks for the whole folder.
        self.assertIn("needs the learner's whole Etta folder: copy all of it in (everything but .etta-sync/)",
                      out["warnings"][0])
        self.assertIn("This folder lacks 1 quiz record and 5 history entries of your record, so they are not in it.",
                      out["say"])

    def test_a_file_that_goes_while_the_export_reads_the_folder_stops_it(self):
        # C451. Failed before the fix: the export was written without the file, and said it was complete.
        self.study()
        real, page = transfer._hash_file, "lessons/algebra/alg_001-number-sense.md"
        write_bytes(self.path(*page.split("/")), b"# A page")
        before = snapshot(self.home)
        before.pop(page)

        def hash_file(home, rel):
            if rel == page:
                os.remove(self.path(*page.split("/")))
            return real(home, rel)

        with mock.patch.object(transfer, "_hash_file", hash_file):
            with self.assertRaises(EttaError) as caught:
                self.export()
        self.assertEqual(caught.exception.code, "E_BUSY")
        self.assertIn(page, caught.exception.message)
        self.assertEqual(snapshot(self.home), before, "no export was written")

    def test_an_export_can_be_written_outside_the_folder_or_beside_the_others(self):
        self.study(2)
        before = snapshot(self.home)
        outside = os.path.join(self.tmp, "Shared", "etta-shared-before-link-2026-12-20.zip")
        out = transfer.export_zip(self.home, outside, now=EXPORTED)
        self.assertEqual((out["path"], out["dirty"]), (outside, []))
        self.assertEqual(snapshot(self.home), before, "nothing written in the folder itself")
        self.assertEqual(out["say"].split(" (")[0], "Your whole Etta record is saved in %s" % outside)
        check = transfer.check_zip(outside)
        self.assertEqual(check["learner"], {"created_at": "2026-12-14T15:00:00Z", "name": "Ada"})
        beside = transfer.export_zip(self.home, "exports/etta-before-link-2026-12-20.zip", now=EXPORTED)
        self.assertEqual(beside["dirty"], ["exports/etta-before-link-2026-12-20.zip"])
        inside = transfer.export_zip(self.home, self.path("exports", "copy.zip"), now=EXPORTED)
        self.assertEqual((inside["path"], inside["dirty"]), ("exports/copy.zip", ["exports/copy.zip"]))
        with self.assertRaises(EttaError) as caught:
            transfer.export_zip(self.home, "../escape.zip", now=EXPORTED)
        self.assertEqual(caught.exception.code, "E_BAD_PATH")

    def test_the_export_changes_nothing_else_in_the_folder(self):
        self.rich_folder()
        before = snapshot(self.home)
        out, _ = self.export()
        after = snapshot(self.home)
        self.assertEqual(sorted(set(after) - set(before)), [out["path"]])
        self.assertEqual({rel: after[rel] for rel in before}, before)

    def test_a_file_that_cannot_be_read_is_reported(self):
        self.study(1)
        store.write_text(self.home, "lessons/algebra/locked.md", "# Locked\n")
        real_open = open

        def refuse(path, *args, **kwargs):
            if str(path).endswith("locked.md"):
                raise PermissionError(13, "Permission denied")
            return real_open(path, *args, **kwargs)
        with mock.patch("builtins.open", side_effect=refuse):
            with self.assertRaises(EttaError) as caught:
                self.export()
        self.assertEqual(caught.exception.code, "E_BAD_FILE")
        self.assertIn("lessons/algebra/locked.md", caught.exception.message)
        self.assertFalse(os.path.exists(self.path("exports")))

    def test_a_folder_too_large_for_this_machines_memory_is_said_in_plain_words(self):
        # C064: the zip is built in memory, and running out of it was reported as a bug in the scripts.
        self.study()
        first, zip_path = self.export()
        before = read_bytes(zip_path)
        for step in ("_zip_bytes", "_check_before_writing"):
            with self.subTest(out_of_memory_in=step):
                with mock.patch.object(transfer, step, side_effect=MemoryError()):
                    with self.assertRaises(EttaError) as caught:
                        self.export()
                self.assertEqual(caught.exception.code, "E_BAD_EXPORT")
                self.assertIn("too large to export on this machine", caught.exception.message)
                self.assertIn("Nothing was written", caught.exception.fix)
                self.assertEqual(read_bytes(zip_path), before, "the earlier export is as it was")
        code, out = etta.run(["--home", self.home, "--now", "2026-12-20T15:00:00Z", "export"])
        self.assertEqual((code, out["path"]), (0, first["path"]))

    def test_a_file_that_changes_while_the_export_is_written_stops_it(self):
        self.study(1)
        store.write_text(self.home, "lessons/algebra/notes.md", "# Notes\n")
        real = transfer._hash_file

        def then_change(home, rel):
            entry = real(home, rel)
            if rel.endswith("notes.md"):
                write_bytes(self.path("lessons", "algebra", "notes.md"), b"# Changed\n")
            return entry
        with mock.patch.object(transfer, "_hash_file", side_effect=then_change):
            with self.assertRaises(EttaError) as caught:
                self.export()
        self.assertEqual(caught.exception.code, "E_BUSY")
        self.assertFalse(os.path.exists(self.path("exports")), "no export was written")


# --- a heavy year ------------------------------------------------------------------------------------

class HeavyYear(ExportCase):
    """The year the JSON export failed: 1,449 quiz records, of which it left out 924."""

    QUIZZES = 1449

    def test_every_quiz_record_of_the_year_goes_in_and_comes_back(self):
        self.study(1)
        rng = random.Random(11)
        first = date(2025, 12, 22)
        days = [first + timedelta(days=n) for n in range(365) if (first + timedelta(days=n)).weekday() < 5]
        ids = []
        for n in range(self.QUIZZES):
            day = days[n * len(days) // self.QUIZZES]
            quiz_id = "q-%s-%06d-alg_%03d" % (day.strftime("%Y%m%d"), 90000 + n % 50 * 100, n % 300 + 1)
            ids.append(quiz_id)
            folder = self.path("quizzes", day.strftime("%Y-%m"))
            write_bytes(os.path.join(folder, quiz_id + ".json"),
                        json.dumps(quiz_record(quiz_id, day.isoformat(), rng), indent=1).encode("utf-8"))
            write_bytes(os.path.join(folder, quiz_id + ".md"), ("# Quiz %s\n\n" % quiz_id).encode("utf-8") * 100)
        self.assertEqual(len(set(ids)), self.QUIZZES)
        started = time.time()
        out, zip_path = self.export()
        self.assertIs(out["complete"], True)
        self.assertEqual((out["carried"]["quiz_records"], out["carried"]["quiz_reports"]), (self.QUIZZES, self.QUIZZES))
        self.assertGreater(out["carried"]["bytes"], 16 * 1024 * 1024, "more than the JSON export's old cap")
        with zipfile.ZipFile(zip_path) as archive:
            names = set(archive.namelist())
        for quiz_id in ids:
            self.assertIn("quizzes/%s-%s/%s.json" % (quiz_id[2:6], quiz_id[6:8], quiz_id), names)

        fresh = self.fresh_home()
        report = transfer.import_zip(fresh, zip_path, now=LATER)
        self.assertEqual(report["carried"]["quiz_records"], self.QUIZZES)
        source, copy_ = snapshot(self.path("quizzes")), snapshot(os.path.join(fresh, "quizzes"))
        self.assertEqual(copy_, source, "every record and report, byte for byte and to the nanosecond")
        self.assertLess(time.time() - started, 120)


# --- importing a zip ---------------------------------------------------------------------------------

class ZipImport(ExportCase):

    def setUp(self):
        super().setUp()
        self.rich_folder()
        self.out, self.zip_path = self.export()
        self.source = snapshot(self.home)
        self.fresh = self.fresh_home()

    def carried(self):
        """The source folder's files the export carries (everything but backups/ and exports/)."""
        return {rel: value for rel, value in self.source.items()
                if partkeys.part_key(rel) is not None}

    def test_the_import_is_byte_identical_apart_from_the_import_event(self):
        report = transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        self.assertIs(report["applied"], True)
        after = snapshot(self.fresh)
        carried = self.carried()
        source_state = store.load(self.home)
        import_day = "history/2026-12/2026-12-25.jsonl"
        self.assertEqual(sorted(after), sorted(set(carried) | {import_day, "backups/state-2026-12-25.json"}))
        for rel, value in carried.items():
            if rel in ("state.json", "state.json.bak"):
                continue
            self.assertEqual(after[rel], value, rel)
        self.assertEqual(read_bytes(os.path.join(self.fresh, "state.json.bak")), read_bytes(self.path("state.json")))
        (event,) = [json.loads(line) for line in read_bytes(os.path.join(self.fresh, import_day)).splitlines()]
        self.assertEqual((event["seq"], event["type"]), (source_state["seq"] + 1, "import"))
        imported = store.load(self.fresh)
        self.assertEqual(imported["seq"], source_state["seq"] + 1)
        for section in ("settings", "learner", "onboarding", "concepts", "xp", "streak", "projects", "created_at"):
            self.assertEqual(imported[section], source_state[section], section)

    def test_the_imported_folder_names_itself_anew_and_its_events_are_its_own(self):
        # C007: the source folder goes on being used, so the folder made from its export must
        # not write events with the source's origins.
        source = store.load(self.home)
        transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        imported = store.load(self.fresh)
        self.assertEqual(source["folder"], "f20261214T150000Z")
        self.assertEqual(imported["folder"], "f20261225T160000Z", "named from the time of the import")
        (event,) = [json.loads(line) for line in
                    read_bytes(os.path.join(self.fresh, "history/2026-12/2026-12-25.jsonl")).splitlines()]
        self.assertEqual(event["origin"], "f20261225T160000Z-%d-20261225T160000Z" % imported["seq"])
        # A change saved in each folder in the same second is named from its own folder.
        after = LATER + timedelta(hours=1)
        origins = []
        for home in (self.home, self.fresh):
            store.commit(home, store.load(home), "test_setup", {}, after)
            with open(os.path.join(home, "history/2026-12/2026-12-25.jsonl"), encoding="utf-8") as handle:
                origins.append(json.loads(handle.read().splitlines()[-1])["origin"])
        self.assertEqual([origin.split("-")[0] for origin in origins], ["f20261214T150000Z", "f20261225T160000Z"])

    def test_an_import_on_the_day_of_the_last_change_adds_one_line_to_that_day(self):
        state = store.load(self.home)
        state["xp"]["total"] += 1
        store.commit(self.home, state, "test_setup", {}, EXPORTED - timedelta(hours=1))
        transfer.export_zip(self.home, "exports/same-day.zip", now=EXPORTED)
        fresh = self.fresh_home("Desk", at=EXPORTED)        # its own day file has the same name
        transfer.import_zip(fresh, self.path("exports", "same-day.zip"), now=EXPORTED + timedelta(hours=2))
        day = ("history", "2026-12", "2026-12-20.jsonl")
        before = read_bytes(self.path(*day))
        after = read_bytes(os.path.join(fresh, *day))
        self.assertTrue(after.startswith(before), "the exported day, not the fresh home's own")
        (line,) = after[len(before):].splitlines()
        self.assertEqual((json.loads(line)["type"], json.loads(line)["seq"]), ("import", state["seq"] + 1))

    def test_a_file_name_windows_refuses_is_named_with_what_to_do(self):
        # With a colon it would be written to a hidden place beside a file called "9", without an error.
        for name in ("projects/mine/What is gravity?.txt", "projects/mine/9:12.txt"):
            with self.subTest(name=name), mock.patch.object(store.os, "name", "nt"):
                with self.assertRaises(EttaError) as caught:
                    store.write_raw(self.fresh, name, b"notes", None)
                self.assertIn("rename %s on the device it came from, then export or save again" % name,
                              caught.exception.message)
        self.assertFalse(os.path.lexists(os.path.join(self.fresh, "projects", "mine")))

    def test_rebuild_and_doctor_are_content_afterward(self):
        self.run_etta(self.fresh, "import", self.zip_path, "--apply")
        self.assertEqual(self.run_etta(self.fresh, "rebuild"),
                         {"ok": True, "identical": True, "sections_that_differ": [], "concepts_that_differ": 0,
                          "concept_ids": [], "applied": False})
        doctor = self.run_etta(self.fresh, "doctor")
        self.assertEqual(doctor["home"]["state"], "ok")
        self.assertNotIn("duplicate_seqs", doctor["home"])
        rebuilt, loaded = store.rebuild(self.fresh), store.load(self.fresh)
        for section in ("settings", "learner", "onboarding", "concepts", "xp", "streak", "projects", "activity",
                        "imports"):
            self.assertEqual(rebuilt[section], loaded[section], section)

    def test_the_import_event_follows_the_history_and_credits_no_study_time(self):
        report = transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        events = list(store.iter_events(self.fresh))
        source_events = list(store.iter_events(self.home))
        self.assertEqual([e["seq"] for e in events[:-1]], [e["seq"] for e in source_events])
        event = events[-1]
        self.assertEqual((event["type"], event["seq"], report["seq"]), ("import", report["seq"], events[-2]["seq"] + 1))
        self.assertEqual(event["payload"], {
            "source": "skill-export", "file": "etta-export-2026-12-20.zip", "exported_at": "2026-12-20T15:00:00Z",
            "export_version": C.EXPORT_VERSION, "files": self.out["files"], "concepts": 5, "unknown_concepts": 0})
        state = store.load(self.fresh)
        self.assertEqual(state["activity"]["seconds"], store.load(self.home)["activity"]["seconds"])
        self.assertEqual((state["activity"]["last_event_kind"], state["activity"]["last_event_at"]),
                         ("import", "2026-12-25T16:00:00Z"))
        self.assertEqual(state["imports"][-1]["file"], "etta-export-2026-12-20.zip")

    def test_the_fresh_homes_own_record_is_replaced_and_its_other_files_kept(self):
        used = store.load(self.fresh)
        used["learner"]["name"] = "Renamed"
        store.commit(self.fresh, used, "setting", {}, LATER + timedelta(days=1))     # a .bak and a second day file
        store.write_text(self.fresh, "lessons/mine.md", "# Mine\n")
        own = sorted(rel for rel in snapshot(self.fresh) if not rel.startswith("lessons/"))
        report = transfer.import_zip(self.fresh, self.zip_path, now=LATER + timedelta(days=1, hours=1))
        self.assertEqual(sorted(report["removed"]), ["backups/state-2026-12-25.json",
                                                     "history/2026-12/2026-12-25.jsonl"])
        self.assertTrue(set(own) - set(report["removed"]) <= set(report["dirty"]) | {"backups/state-2026-12-26.json"})
        self.assertEqual(read_bytes(os.path.join(self.fresh, "lessons", "mine.md")), b"# Mine\n")
        self.assertEqual(store.load(self.fresh)["learner"]["name"], "Ada")
        self.assertEqual(sorted(os.listdir(os.path.join(self.fresh, "backups"))), ["state-2026-12-26.json"])

    def test_the_reply_lists_what_was_written(self):
        report = transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        self.assertEqual(report["files_written"], self.out["files"])
        self.assertEqual(sorted(report["dirty"]), sorted(set(self.carried()) | {"history/2026-12/2026-12-25.jsonl"}))
        self.assertEqual(report["dirty"][-2:], ["etta.json", "history/2026-12/2026-12-25.jsonl"],
                         "the marker is the last file of the export written")
        self.assertEqual((report["export_version"], report["complete_at_export"], report["unknown_count"]),
                         (C.EXPORT_VERSION, True, 0))
        self.assertEqual(report["imported"]["concepts"], 5)
        self.assertNotIn("can_apply", report)
        self.assertNotIn("times_not_kept", report)

    def test_a_dry_run_checks_everything_and_writes_nothing(self):
        before = snapshot(self.fresh)
        report = transfer.import_bundle(self.fresh, self.zip_path)
        self.assertEqual((report["applied"], report["can_apply"]), (False, True))
        self.assertEqual(report["would_import"]["learner"], "Ada")
        self.assertEqual(report["carried"], self.out["carried"])
        self.assertNotIn("left_out_at_export", report)
        self.assertEqual(snapshot(self.fresh), before)
        with zipfile.ZipFile(self.zip_path) as archive:
            data = {name: archive.read(name) for name in archive.namelist()}
        data["lessons/physics/kinematics.md"] = b"# Changed\n"
        changed = os.path.join(self.tmp, "changed.zip")
        with zipfile.ZipFile(changed, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in data.items():
                archive.writestr(name, content)
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.fresh, changed)
        self.assertEqual(caught.exception.code, "E_BAD_IMPORT", "a dry run checks every hash too")

    def test_a_dry_run_names_the_files_that_are_not_etta_s_own_kind(self):
        # C169: an export may carry any file, a hidden settings file or a CLAUDE.md among them,
        # and the dry run gave only their number ("other_files": 1 inside `carried`).
        report = transfer.import_bundle(self.fresh, self.zip_path)
        self.assertEqual(report["other_files"], {"paths": ["notes/caf\u00e9 ideas.txt"], "more": 0})
        self.assertEqual(report["carried"]["other_files"], 1, "the count is where it was")
        keys = list(report)
        self.assertEqual(keys.index("other_files"), keys.index("carried") + 1)
        applied = transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        self.assertNotIn("other_files", applied, "once applied, `dirty` names every file written")

    def test_a_dry_run_warns_of_hidden_files_and_files_read_as_instructions(self):
        self.assertNotIn("say", transfer.import_bundle(self.fresh, self.zip_path)["other_files"])
        planted = [".claude/settings.json", "CLAUDE.md", ".mcp.json", ".git/hooks/pre-commit", "notes/Agents.md"]
        for rel in planted:
            write_bytes(self.path(*rel.split("/")), b"{}")
        write_bytes(self.path(".DS_Store"), b"\x00")           # macOS writes one in every folder
        for n in range(30):
            write_bytes(self.path("scans", "page-%02d.png" % n), b"png")
        write_bytes(self.path("notes", "n" * 200 + ".txt"), b"long")
        _, zip_path = self.export()
        report = transfer.import_bundle(self.fresh, zip_path)
        other = report["other_files"]
        self.assertEqual(report["carried"]["other_files"], 38)
        self.assertEqual((len(other["paths"]), other["more"]), (transfer.OTHER_FILES_SHOWN, 38 - transfer.OTHER_FILES_SHOWN))
        self.assertEqual(other["paths"][:5], sorted(planted), "the ones to ask about come first")
        self.assertNotIn(".DS_Store", other["paths"][:5])
        self.assertTrue(all(len(path) <= transfer.OTHER_FILE_NAME_SHOWN for path in other["paths"]))
        self.assertIn("5 hidden files or files", other["say"])
        self.assertIn("only if the learner made this export", other["say"])
        self.assertNotIn(".claude", other["say"], "the names are data from the file, and stay in the list")
        self.assertIs(report["can_apply"], True, "carrying every file is the design: it is said, not refused")

    def test_a_home_where_the_learner_has_asked_for_something_takes_no_import(self):
        # C452. Failed before the fix: each was replaced by the export's, with no word of it.
        said = os.path.join(self.tmp, "said.txt")
        write_bytes(said, b"Asks for diagrams")
        for number, words in enumerate((["note", "--file", said], ["note", "--preference", "--file", said],
                                        ["next", "alg_001"])):
            with self.subTest(words=words):
                home = os.path.join(self.tmp, "asked-%d" % number, "Etta")
                shutil.copytree(self.fresh, home, copy_function=shutil.copy2)
                self.assertIs(transfer.import_bundle(home, self.zip_path)["can_apply"], True)
                code, out = etta.run(["--home", home, "--now", "2026-12-25T16:00:00Z"] + words)
                self.assertEqual(code, 0, out)
                before = snapshot(home)
                self.assertIn("notes, preferences or requests", transfer.import_bundle(home, self.zip_path)["blocked"])
                with self.assertRaises(EttaError) as caught:
                    transfer.import_bundle(home, self.zip_path, apply=True)
                self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
                self.assertEqual(snapshot(home), before)

    def test_a_dry_run_of_an_export_with_no_other_file_has_no_such_list(self):
        os.remove(self.path("notes", "caf\u00e9 ideas.txt"))
        _, zip_path = self.export()
        self.assertNotIn("other_files", transfer.import_bundle(self.fresh, zip_path))

    def test_only_a_fresh_home_that_is_not_linked_takes_an_import(self):
        before = snapshot(self.home)
        dry = transfer.import_bundle(self.home, self.zip_path)
        self.assertEqual(dry["can_apply"], False)
        self.assertIn("already holds a learner's progress", dry["blocked"])
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.home, self.zip_path, apply=True)
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
        self.assertEqual(snapshot(self.home), before)

        write_bytes(os.path.join(self.fresh, ".etta-sync", "link.json"), b"{}")
        before = snapshot(self.fresh)
        self.assertIn("linked to a shared learner record", transfer.import_bundle(self.fresh, self.zip_path)["blocked"])
        with self.assertRaises(EttaError) as caught:
            transfer.import_zip(self.fresh, self.zip_path)
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
        self.assertIn("link that folder instead", caught.exception.fix)
        self.assertEqual(snapshot(self.fresh), before)

    def test_something_in_the_way_is_refused_before_anything_is_written(self):
        write_bytes(os.path.join(self.fresh, "lessons"), b"a file where the export has a folder")
        before = snapshot(self.fresh)
        with self.assertRaises(EttaError) as caught:
            transfer.import_zip(self.fresh, self.zip_path)
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
        self.assertIn("lessons is a file here", caught.exception.message)
        self.assertEqual(snapshot(self.fresh), before)

    def test_importing_twice_is_refused(self):
        transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        with self.assertRaises(EttaError) as caught:
            transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")

    def test_a_failed_write_among_the_learners_files_leaves_the_home_fresh(self):
        real = store.write_raw
        calls = []

        def fail_third(home, rel, data, mtime_ns):
            calls.append(rel)
            if len(calls) == 3:
                raise EttaError("E_WRITE_FAILED", "Could not save to the learner's folder: disk full", "free space")
            return real(home, rel, data, mtime_ns)
        with mock.patch.object(store, "write_raw", side_effect=fail_third):
            with self.assertRaises(EttaError) as caught:
                transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        self.assertIn("run the import again", caught.exception.fix)
        self.assertEqual(store.load(self.fresh)["seq"], 0, "still the fresh home's own record")
        self.assertTrue(transfer.import_zip(self.fresh, self.zip_path, now=LATER)["applied"])

    def test_a_failed_write_in_the_record_says_to_use_a_new_folder(self):
        real = store.write_raw

        def fail_state(home, rel, data, mtime_ns):
            if rel == "state.json":
                raise EttaError("E_WRITE_FAILED", "Could not save to the learner's folder: disk full", "free space")
            return real(home, rel, data, mtime_ns)
        with mock.patch.object(store, "write_raw", side_effect=fail_state):
            with self.assertRaises(EttaError) as caught:
                transfer.import_zip(self.fresh, self.zip_path, now=LATER)
        self.assertIn("do not study in it", caught.exception.fix)
        self.assertIn("new, empty folder", caught.exception.fix)
        self.assertTrue(os.path.isfile(self.zip_path), "the export file is untouched")

    def test_a_recorded_time_that_cannot_be_restored_is_named(self):
        with zipfile.ZipFile(self.zip_path) as archive:
            names = archive.namelist()
            manifest = json.loads(archive.read(names[0]))
            data = {name: archive.read(name) for name in names[1:]}
        for item in manifest["files"]:
            if item["path"] == "PROGRESS.md":
                item["mtime_ns"] = str(40000000000 * 10 ** 9)          # the year 3237
        changed = os.path.join(self.tmp, "far-future.zip")
        with zipfile.ZipFile(changed, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("etta-export.json", json.dumps(manifest))
            for name, content in data.items():
                archive.writestr(name, content)
        report = transfer.import_zip(self.fresh, changed, now=LATER)
        self.assertEqual(report["times_not_kept"], ["PROGRESS.md"])
        self.assertEqual(read_bytes(os.path.join(self.fresh, "PROGRESS.md")), b"# Progress\n")

    def test_check_and_unpack(self):
        checked = transfer.check_zip(self.zip_path)
        self.assertEqual(checked["learner"], {"created_at": "2026-12-14T15:00:00Z", "name": "Ada"})
        self.assertEqual((checked["complete"], checked["export_version"], checked["carried"]),
                         (True, C.EXPORT_VERSION, self.out["carried"]))
        self.assertEqual(checked["state"]["seq"], store.load(self.home)["seq"])
        folder = os.path.join(self.tmp, "incoming")
        unpacked = transfer.unpack_zip(self.zip_path, folder)
        self.assertNotIn("state", unpacked)
        self.assertEqual(snapshot(folder), self.carried(), "verbatim, with no event added")
        self.assertEqual(sorted(unpacked["dirty"]), sorted(self.carried()))
        with self.assertRaises(EttaError):
            transfer.unpack_zip(self.zip_path, os.path.join(self.fresh, "etta.json"))


# --- a JSON export is not read ------------------------------------------------------------------------

class JsonExportsAreRefused(ExportCase):
    """C165: until 1.15 the one-file JSON exports of versions 2 and 3, written while Etta was
    being developed and by no published version, still imported. The owner starts clean:
    nothing but a zip is read now, and such a file is refused whole, with nothing written."""

    def setUp(self):
        super().setUp()
        self.study()
        self.json_path = self.json_file("etta-export-2026-12-20.json")

    def json_file(self, name, **options):
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(json_export(store.load(self.home), **options))
        return path

    def test_a_version_3_file_is_refused_through_the_command(self):
        fresh = self.fresh_home()
        before = snapshot(fresh)
        for words in (("import", self.json_path), ("import", self.json_path, "--apply")):
            code, out = etta.run(["--home", fresh, "--now", "2026-12-25T17:00:00Z"] + list(words))
            self.assertEqual((code, out["code"]), (2, "E_BAD_IMPORT"), out)
            self.assertIn("not an Etta export", out["message"])
            self.assertIn("`export`", out["fix"])
        self.assertEqual(snapshot(fresh), before)

    def test_a_refused_file_leaves_the_fresh_folder_ready_for_the_zip(self):
        # C007 was shown on a JSON import: the fresh folder keeps the name it gave itself.
        # After the refusal it still has it, nothing has been learned there, and the same
        # learner's zip imports.
        fresh = self.fresh_home()
        with self.assertRaises(EttaError):
            transfer.import_bundle(fresh, self.json_path, apply=True, now=LATER + timedelta(hours=1))
        self.assertEqual((store.load(fresh)["folder"], store.load(fresh)["seq"]), ("f20261225T160000Z", 0))
        _, zip_path = self.export()
        self.assertIs(transfer.import_bundle(fresh, zip_path, apply=True, now=LATER)["applied"], True)
        self.assertEqual(store.load(fresh)["concepts"], store.load(self.home)["concepts"])

    def test_a_version_2_file_is_refused(self):
        old = self.json_file("version-2.json", version=2)
        fresh = self.fresh_home()
        for apply in (False, True):
            with self.assertRaises(EttaError) as caught:
                transfer.import_bundle(fresh, old, apply=apply, now=LATER)
            self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
        self.assertEqual(store.load(fresh)["concepts"], {})

    def test_the_kind_of_file_is_told_by_its_first_bytes_not_its_name(self):
        zip_out, zip_path = self.export()
        zip_named_json = os.path.join(self.tmp, "export.json")
        shutil.copyfile(zip_path, zip_named_json)
        json_named_zip = os.path.join(self.tmp, "export.zip")
        shutil.copyfile(self.json_path, json_named_zip)
        self.assertIn("carried", transfer.import_bundle(self.fresh_home("A"), zip_named_json))
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.fresh_home("B"), json_named_zip)
        self.assertEqual(caught.exception.code, "E_BAD_IMPORT")

    def test_a_json_export_is_refused_as_no_export_in_a_linked_folder_too(self):
        # The file is refused for what it is, before the folder is asked whether it could
        # take an import (a linked folder takes none: E_HOME_NOT_EMPTY for a zip).
        fresh = self.fresh_home()
        write_bytes(os.path.join(fresh, ".etta-sync", "link.json"), b"{}")
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(fresh, self.json_path, apply=True, now=LATER)
        self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
        self.assertEqual(store.load(fresh)["seq"], 0)
        _, zip_path = self.export()
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(fresh, zip_path, apply=True, now=LATER)
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")


# --- what an import refuses ------------------------------------------------------------------------

class ZipRefusals(ExportCase):
    """Every refusal comes before anything is written, in a dry run and when applying."""

    def setUp(self):
        super().setUp()
        self.study(3)
        store.write_text(self.home, "lessons/algebra/notes.md", "# Notes\n")
        self.out, self.zip_path = self.export()
        self.fresh = self.fresh_home()
        self.made = 0

    def remake(self, change=None, manifest_first=True):
        """A copy of the export after change(manifest, members), members being [name, bytes] pairs."""
        with zipfile.ZipFile(self.zip_path) as archive:
            names = archive.namelist()
            manifest = json.loads(archive.read(names[0]).decode("utf-8"))
            members = [[name, archive.read(name)] for name in names[1:]]
        if change:
            change(manifest, members)
        self.made += 1
        path = os.path.join(self.tmp, "changed-%d.zip" % self.made)
        listed = ["etta-export.json", json.dumps(manifest).encode("utf-8")]
        ordered = [listed] + members if manifest_first else members + [listed]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")           # zipfile warns about a name written twice
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
                for name, data in ordered:
                    archive.writestr(name, data)
        return path

    @staticmethod
    def add(name, data=b"x"):
        """A change that adds a member, listed with its true size and hash."""
        def change(manifest, members):
            members.append([name, data])
            manifest["files"].append({"path": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
                                      "mtime_ns": "1766242800000000000"})
        return change

    def refused(self, path, code="E_BAD_IMPORT", words=None):
        before = snapshot(self.fresh)
        outside = sorted(os.listdir(self.tmp))
        for apply in (False, True):
            with self.assertRaises(EttaError, msg=path) as caught:
                transfer.import_bundle(self.fresh, path, apply=apply, now=LATER)
            self.assertEqual(caught.exception.code, code, caught.exception.message)
            self.assertTrue(caught.exception.fix)
            if words:
                self.assertIn(words, caught.exception.message)
        self.assertEqual(snapshot(self.fresh), before, "nothing written")
        self.assertEqual(sorted(os.listdir(self.tmp)), outside, "nothing written beside it")
        return caught.exception

    def test_the_genuine_file_imports(self):
        self.assertTrue(transfer.import_bundle(self.fresh, self.remake(), apply=True, now=LATER)["applied"])

    def test_escaping_and_uncarried_paths_are_refused(self):
        for name in ("../outside.md", "/tmp/absolute.md", "lessons/../../outside.md", "lessons\\windows.md",
                     "C:/drive.md", "./state.md", "lessons//double.md", ".etta-sync/link.json",
                     ".ETTA-SYNC/base.json", "backups/state-2026-12-20.json", "Backups/x.json",
                     "exports/etta-export-2026-12-20.zip", "lessons/algebra/notes.md.tmp", ".etta-lock",
                     "__pycache__/x.pyc", "lessons/", "etta-export.json"):
            error = self.refused(self.remake(self.add(name)), words="will not write" if name != "etta-export.json"
                                 else None)
            self.assertIn("Nothing was changed", error.fix)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "outside.md")))

    def test_a_file_where_another_needs_a_folder_is_refused(self):
        self.refused(self.remake(self.add("lessons")), words="both a file lessons and files inside")

    def test_oversize_files_are_refused(self):
        largest = max(item["size"] for item in self.manifest(self.zip_path)["files"])
        with mock.patch.object(C, "IMPORT_FILE_MAX_BYTES", largest - 1):
            self.refused(self.zip_path, words="larger than an import takes")
        total = self.out["carried"]["bytes"]
        with mock.patch.object(C, "IMPORT_TOTAL_MAX_BYTES", total - 1):
            self.refused(self.zip_path, words="more than an import takes")
        with mock.patch.object(C, "IMPORT_TOTAL_MAX_BYTES", total):
            self.assertTrue(transfer.import_bundle(self.fresh, self.zip_path)["can_apply"])

    def test_bad_hashes_are_refused(self):
        def edit(manifest, members):
            for member in members:
                if member[0] == "lessons/algebra/notes.md":
                    member[1] = b"# Notez\n"          # the same size, other bytes
        self.refused(self.remake(edit), words="does not match the SHA-256")

        # A byte flipped inside the compressed data of the zip itself.
        data = bytearray(read_bytes(self.zip_path))
        with zipfile.ZipFile(self.zip_path) as archive:
            info = archive.getinfo("state.json")
        start = info.header_offset + 30 + len(info.filename.encode("utf-8")) + len(info.extra)
        data[start + info.compress_size // 2] ^= 0xFF
        flipped = os.path.join(self.tmp, "flipped.zip")
        write_bytes(flipped, bytes(data))
        self.refused(flipped)

    def test_a_list_that_does_not_match_the_files_is_refused(self):
        def unlisted(manifest, members):
            members.append(["lessons/extra.md", b"x"])

        def missing(manifest, members):
            del members[-1]

        def twice(manifest, members):
            members.append(list(members[-1]))

        def resized(manifest, members):
            manifest["files"][-1]["size"] += 1

        def no_time(manifest, members):
            manifest["files"][-1]["mtime_ns"] = "soon"

        def no_hash(manifest, members):
            manifest["files"][-1]["sha256"] = "abc"

        def no_list(manifest, members):
            manifest["files"] = {}

        def another_learner(manifest, members):
            manifest["learner"]["created_at"] = "2020-01-01T00:00:00Z"
        for change, words in ((unlisted, "does not name"), (missing, "which it does not hold"),
                              (twice, "twice"), (resized, "not the size"), (no_time, "last changed"),
                              (no_hash, "SHA-256"), (no_list, "no list of files"), (another_learner, "not the learner")):
            self.refused(self.remake(change), words=words)
        self.refused(self.remake(manifest_first=False), words="is not an Etta export")

    def test_a_file_without_a_readable_state_is_refused(self):
        def without_state(manifest, members):
            members[:] = [m for m in members if m[0] not in ("state.json", "state.json.bak")]
            manifest["files"] = [i for i in manifest["files"] if i["path"] not in ("state.json", "state.json.bak")]
        self.refused(self.remake(without_state), words="no learner state")

    def test_a_damaged_state_json_is_read_from_its_copy(self):
        def damage(manifest, members):
            for member in members:
                if member[0] == "state.json":
                    member[1] = member[1].replace(b'"xp"', b'"xq"', 1)
                    for item in manifest["files"]:
                        if item["path"] == "state.json":
                            item["sha256"] = hashlib.sha256(member[1]).hexdigest()
        report = transfer.import_bundle(self.fresh, self.remake(damage), apply=True, now=LATER)
        self.assertTrue(report["applied"])
        self.assertEqual(store.load(self.fresh)["concepts"], store.load(self.home)["concepts"])

    def test_files_that_are_not_an_etta_export_are_refused(self):
        other = os.path.join(self.tmp, "other.zip")
        with zipfile.ZipFile(other, "w") as archive:
            archive.writestr("hello.txt", "hello")
        cut = os.path.join(self.tmp, "cut.zip")
        write_bytes(cut, read_bytes(self.zip_path)[:len(read_bytes(self.zip_path)) // 2])
        stub = os.path.join(self.tmp, "stub.zip")
        write_bytes(stub, b"PK")

        def foreign(manifest, members):
            manifest["app"] = "Other"

        def older(manifest, members):
            manifest["export_version"] = 3
        for path in (other, cut, stub, self.remake(foreign), self.remake(older)):
            self.refused(path)
        error = self.refused(other, words="is not an Etta export")
        self.assertIn("etta-export-<date>.zip", error.fix)

    def test_a_newer_export_or_data_format_is_refused(self):
        def newer(manifest, members):
            manifest["export_version"] = C.EXPORT_VERSION + 1
        self.refused(self.remake(newer), code="E_NEWER_SCHEMA")

        def newer_data(manifest, members):
            for member in members:
                if member[0] in ("state.json", "state.json.bak"):
                    state = json.loads(member[1].decode("utf-8"))
                    state["schema_version"] = C.SCHEMA_VERSION + 1
                    state["checksum"] = store.checksum(state)
                    member[1] = json.dumps(state).encode("utf-8")
                    for item in manifest["files"]:
                        if item["path"] == member[0]:
                            item.update(size=len(member[1]), sha256=hashlib.sha256(member[1]).hexdigest())
        self.refused(self.remake(newer_data), code="E_NEWER_SCHEMA")

    def test_an_export_in_an_older_data_format_is_refused_whole(self):
        # C375: an export made by a version that wrote an earlier data format (every version
        # before 1.15 wrote format 1) is not read in part or converted. The dry run says so.
        def older_data(manifest, members):
            for member in members:
                if member[0] in ("state.json", "state.json.bak"):
                    state = json.loads(member[1].decode("utf-8"))
                    state["schema_version"] = C.SCHEMA_OLDEST_READ - 1
                    state["checksum"] = store.checksum(state)
                    member[1] = json.dumps(state).encode("utf-8")
                    for item in manifest["files"]:
                        if item["path"] == member[0]:
                            item.update(size=len(member[1]), sha256=hashlib.sha256(member[1]).hexdigest())
        path = self.remake(older_data)
        export_before = read_bytes(path)
        error = self.refused(path, code="E_OLDER_SCHEMA", words="earlier version of Etta")
        self.assertIn(os.path.basename(path), error.message)
        self.assertIn("This export file", error.say)
        self.assertIn("keep the file as it is", error.say)
        self.assertIn("start a new record", error.say)
        with self.assertRaises(EttaError) as caught:
            transfer.check_zip(path)
        self.assertEqual(caught.exception.code, "E_OLDER_SCHEMA")
        self.assertEqual(read_bytes(path), export_before)
        self.assertIs(transfer.import_bundle(self.fresh, self.zip_path, apply=False, now=LATER)["can_apply"], True,
                      "the new folder is still new")


    @staticmethod
    def with_state(change):
        """What `remake` takes to give an export whose state `change` has altered, with the
        checksum, the size and the hash put right: only the value is wrong."""
        def remade(manifest, members):
            for member in members:
                if member[0] in ("state.json", "state.json.bak"):
                    state = json.loads(member[1].decode("utf-8"))
                    change(state)
                    state["checksum"] = store.checksum(state)
                    member[1] = json.dumps(state).encode("utf-8")
                    for item in manifest["files"]:
                        if item["path"] == member[0]:
                            item.update(size=len(member[1]), sha256=hashlib.sha256(member[1]).hexdigest())
        return remade

    def test_an_export_whose_state_holds_the_wrong_kind_of_value_is_refused_in_the_dry_run(self):
        # C346, as reproduced: each of these imported cleanly (valid hashes, a matching
        # checksum) and the record then failed to open, or the import stopped part-way and
        # left the folder refusing every command.
        with_state = self.with_state
        for change, field in (
                (lambda state: state["settings"].update(daily_goal_minutes="twenty"), "settings.daily_goal_minutes"),
                (lambda state: state["xp"].update(total="a lot"), "xp.total"),
                (lambda state: state["settings"].update(utc_offset_minutes=999999), "settings.utc_offset_minutes"),
                (lambda state: next(iter(state["concepts"].values())).update(window="oops"), ".window"),
                (lambda state: next(iter(state["concepts"].values())).update(attempts="many"), ".attempts")):
            error = self.refused(self.remake(with_state(change)), words=field)
            self.assertIn("wrong kind of value", error.message)
            self.assertIn("Nothing was changed", error.fix)
        # A field the engine does not know is no reason to turn a learner's export away, and
        # neither is a wrong value that stops no command (a date that does not read is taken
        # as no date): the export may be the learner's only copy. doctor reports the second.
        for change in (lambda state: state["settings"].update(theme="dark"),
                       lambda state: next(iter(state["concepts"].values())).update(due="soon")):
            self.assertIs(transfer.import_bundle(self.fresh, self.remake(with_state(change)), apply=False,
                                                 now=LATER)["can_apply"], True)
        harmless = self.remake(with_state(lambda state: next(iter(state["concepts"].values())).update(due="soon")))
        self.assertTrue(transfer.import_bundle(self.fresh, harmless, apply=True, now=LATER)["applied"])
        self.assertEqual(len(store.wrong_kinds(store.load(self.fresh))), 1)
        self.assertEqual(store.wrong_kinds(store.load(self.fresh), breaking=True), [])

    def test_a_wrong_kind_that_stops_a_command_is_refused_in_a_field_that_may_hold_nothing_too(self):
        # Review of C346: only the fields that may never hold nothing were asked about, so
        # each of these still imported cleanly, and then a command stopped with E_INTERNAL
        # on the record: `open` and `status` (the study time, the notes, the requests, the
        # placement's total), `progress` (the target), the brief of the concept (its quiz
        # ids, its last quiz or test-out, what worked) or the recording of a quiz (the
        # modules and subjects completed).
        def row(**fields):
            return lambda state: next(iter(state["concepts"].values())).update(fields)
        for change, field in (
                (lambda state: state["activity"].update(seconds="a while"), "activity.seconds"),
                (lambda state: state["activity"].update(seconds={"2026-12-20": "ten"}), "activity.seconds.2026-12-20"),
                (lambda state: state["learner"].update(notes=7), "learner.notes"),
                (lambda state: state["learner"].update(target=["algebra"]), "learner.target"),
                (lambda state: state.update(requests=7), "requests"),
                (lambda state: state["onboarding"].update(placement={"total": "ten"}), "onboarding.placement.total"),
                (lambda state: state["xp"].update(modules=7), "xp.modules"),
                (lambda state: state["xp"].update(domains="algebra"), "xp.domains"),
                (lambda state: state["xp"].update(projects=7), "xp.projects"),
                (lambda state: state.update(projects=[]), "projects"),
                (row(quiz_ids=7), ".quiz_ids"),
                (row(last_quiz=["q-1"]), ".last_quiz"),
                (row(last_testout={"id": "q-1"}), ".last_testout"),
                (row(explain="a picture"), ".explain")):
            error = self.refused(self.remake(self.with_state(change)), words=field)
            self.assertIn("wrong kind of value", error.message)
        # Nothing in such a field is not a wrong value, and an entry of the wrong kind in one
        # of these lists stops no command (the engine passes over it): neither turns an
        # export away.
        for change in (lambda state: state["learner"].update(notes=None, target=None),
                       lambda state: state.update(requests=None),
                       lambda state: state["onboarding"].update(placement={"total": None}),
                       row(quiz_ids=None, last_quiz=None, last_testout=None, explain=None),
                       row(quiz_ids=["q-1", 7, None]),
                       lambda state: state["learner"].update(notes=["likes graphs"]),
                       lambda state: state.update(requests=["alg_001"])):
            self.assertIs(transfer.import_bundle(self.fresh, self.remake(self.with_state(change)), apply=False,
                                                 now=LATER)["can_apply"], True)


# --- the size warning --------------------------------------------------------------------------------

class SizeWarning(ExportCase):

    def test_the_warning_starts_just_above_the_limit(self):
        self.study(1)
        self.export()               # the first export makes the exports folder, which the next ones name
        out, _ = self.export()
        with mock.patch.object(C, "EXPORT_WARN_BYTES", out["bytes"]):
            same, _ = self.export()
        self.assertEqual(same["bytes"], out["bytes"])
        self.assertNotIn("warnings", same)
        with mock.patch.object(C, "EXPORT_WARN_BYTES", out["bytes"] - 1):
            over, _ = self.export()
        self.assertIn("close to or over the 30 MB a chat accepts", over["warnings"][0])
        self.assertIn("rather than relying on attaching it to a chat", over["say"])
        self.assertIs(over["complete"], True, "a warning, not a cap")

    def test_a_real_export_above_25_mb_is_written_whole_and_warned_about(self):
        self.study(1)
        size = C.EXPORT_WARN_BYTES + 1000000
        store.write_raw(self.home, "lessons/physics/scan.bin", os.urandom(size), None)  # cannot be compressed
        out, zip_path = self.export()
        self.assertGreater(out["bytes"], C.EXPORT_WARN_BYTES)
        self.assertIs(out["complete"], True)
        self.assertEqual(len(out["warnings"]), 1)
        self.assertIn("At 26", out["say"])
        with zipfile.ZipFile(zip_path) as archive:
            self.assertEqual(archive.getinfo("lessons/physics/scan.bin").file_size, size)
        fresh = self.fresh_home()
        self.assertTrue(transfer.import_zip(fresh, zip_path, now=LATER)["applied"])
        self.assertEqual(os.path.getsize(os.path.join(fresh, "lessons", "physics", "scan.bin")), size)


if __name__ == "__main__":
    unittest.main()
