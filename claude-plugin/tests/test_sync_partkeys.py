"""Tests for the groundwork of the shared learner record (docs/design/SYNC.md):

  - ettalib.partkeys: which part each file of an Etta folder belongs to (section 2.2), every
    rule that leaves a file out, and the walk that both the store and the export use;
  - ettalib.syncids: the record id, slot ids, part ids, the head's tip and checksum, the
    store's paths and the names inside .etta-sync/ (sections 2.1, 2.3, 2.4 and 4);
  - the numbers the design fixes, in ettalib.constants.
"""

import base64
import datetime
import hashlib
import json
import os
import random
import re
import shutil
import sys
import tempfile
import unicodedata
import unittest
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants as C  # noqa: E402
from ettalib import dashboard, partkeys, projects, store, syncids  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

QUIZ_ID = "q-20261220-153000-alg_026"     # a quiz id as the engine makes it (December 20: week 3)


def key(path):
    return partkeys.part_key(path)


class EveryRowOfTheTable(unittest.TestCase):
    """Section 2.2: each kind of file gets the key of its row."""

    def assertKeys(self, expected, paths):
        for path in paths:
            self.assertEqual(key(path), expected, path)
            self.assertIsNone(partkeys.why_not_carried(path), path)

    def test_core_holds_the_marker_the_state_its_copy_and_the_pending_quiz(self):
        self.assertKeys("core", ["etta.json", "state.json", "state.json.bak", "pending/quiz.json",
                                 "pending/older/quiz.json"])

    def test_history_day_files_are_numbered_by_week_of_the_month(self):
        weeks = {1: 1, 7: 1, 8: 2, 14: 2, 15: 3, 21: 3, 22: 4, 28: 4, 29: 5, 30: 5, 31: 5}
        for day, week in weeks.items():
            path = "history/2026-12/2026-12-%02d.jsonl" % day
            self.assertEqual(key(path), "log-2026-12-%d" % week, path)

    def test_a_day_file_goes_by_its_own_date_not_its_folder(self):
        self.assertEqual(key("history/2026-11/2026-12-03.jsonl"), "log-2026-12-1")

    def test_february_of_a_common_year_has_four_weeks(self):
        keys = set(key("history/2026-02/2026-02-%02d.jsonl" % day) for day in range(1, 29))
        self.assertEqual(keys, {"log-2026-02-1", "log-2026-02-2", "log-2026-02-3", "log-2026-02-4"})
        self.assertEqual(key("history/2028-02/2028-02-29.jsonl"), "log-2028-02-5")   # a leap year

    def test_quiz_records_go_by_the_date_in_the_quiz_id(self):
        self.assertEqual(key("quizzes/2026-12/%s.json" % QUIZ_ID), "quiz-2026-12-3")
        self.assertEqual(key("quizzes/2026-12/q-20261231-235959-alg_026-2.json"), "quiz-2026-12-5")
        self.assertEqual(key("quizzes/2026-12/q-20261201-080000-trig_003.json"), "quiz-2026-12-1")
        # The month folder is not what decides: the id's date is.
        self.assertEqual(key("quizzes/2026-11/q-20261208-080000-trig_003.json"), "quiz-2026-12-2")

    def test_quiz_reports_and_quiz_figures_share_the_report_week(self):
        self.assertKeys("report-2026-12-3", ["quizzes/2026-12/%s.md" % QUIZ_ID,
                                             "charts/%s-q3.svg" % QUIZ_ID])
        self.assertEqual(key("charts/q-20261229-101500-calc_101-q1.svg"), "report-2026-12-5")

    def test_lesson_notes_go_by_subject(self):
        self.assertKeys("lessons-algebra", ["lessons/algebra/alg_013-linear-word-problems.md",
                                            "lessons/algebra/pictures/sketch.png"])
        self.assertEqual(key("lessons/single_variable_calculus/calc_001-limits.md"),
                         "lessons-single_variable_calculus")

    def test_named_charts_are_the_other_svg_files_in_charts(self):
        self.assertKeys("charts", ["charts/lesson-1.svg", "charts/chart-1a2b3c4d.svg", "charts/slope.svg",
                                   "charts/q-20261399-x.svg"])     # no December 99: not a quiz figure

    def test_project_files_go_by_project_at_any_depth(self):
        self.assertKeys("project-alg_proj_01", ["projects/alg_proj_01/BRIEF.md",
                                                "projects/alg_proj_01/feedback-2026-12-20.md",
                                                "projects/alg_proj_01/work/photo.jpg"])

    def test_views_are_the_dashboard_and_its_text_twin(self):
        self.assertKeys("views", ["dashboard.html", "PROGRESS.md"])

    def test_archive_holds_everything_in_archive(self):
        self.assertKeys("archive", ["archive/history.jsonl", "archive/older/notes.txt"])

    def test_any_other_file_is_other(self):
        self.assertKeys("other", [
            "notes.txt", ".DS_Store", "my-folder/paper.pdf", "loose/x.md", "state.json.old",
            "lessons/overview.md",                        # not inside a subject
            "projects/readme.md",                         # not inside a project
            "charts/photo.png", "charts/sub/figure.svg",  # not an .svg directly in charts/
            "history/README.md", "history/2026-12/notes.txt",
            "history/2026-12/2026-02-30.jsonl",           # no February 30
            "history/december/2026-12-01.jsonl",          # not a month folder
            "history/2026-13/2026-12-01.jsonl",           # no thirteenth month
            "history/2026-12/extra/2026-12-01.jsonl",     # one level too deep
            "quizzes/q-20261220-153000-alg_026.json",     # not in a month folder
            "quizzes/2026-12/sub/%s.json" % QUIZ_ID,
            "quizzes/2026-12/Q-20261220-153000-alg_026.json",
            "quizzes/2026-12/q-2026122-153000-alg_026.json",
            "quizzes/2026-12/%s.json.bak" % QUIZ_ID,
            "quizzes/2026-12/q-20261220-153000-\u0661.txt",
        ])

    def test_digits_must_be_plain_digits(self):
        # Arabic-Indic digits are digits to Python's \\d; a quiz id never holds them.
        self.assertEqual(key("history/2026-12/\u0662\u0660\u0662\u0666-12-01.jsonl"), "other")

    def test_the_engine_names_match_whatever_their_letter_case(self):
        self.assertEqual(key("History/2026-12/2026-12-20.jsonl"), "log-2026-12-3")
        self.assertEqual(key("QUIZZES/2026-12/%s.json" % QUIZ_ID), "quiz-2026-12-3")
        self.assertEqual(key("STATE.JSON"), "core")
        self.assertEqual(key("Pending/quiz.json"), "core")
        self.assertEqual(key("progress.md"), "views")
        self.assertEqual(key("Archive/history.jsonl"), "archive")
        # Subject and project names are kept as they are on disk.
        self.assertEqual(key("Lessons/Algebra/x.md"), "lessons-Algebra")
        self.assertEqual(key("Projects/alg_proj_01/BRIEF.md"), "project-alg_proj_01")

    def test_backslashes_dots_and_doubled_slashes_read_as_plain_paths(self):
        self.assertEqual(key("history\\2026-12\\2026-12-20.jsonl"), "log-2026-12-3")
        self.assertEqual(key("./state.json"), "core")
        self.assertEqual(key("lessons//algebra/./x.md"), "lessons-algebra")
        self.assertEqual(partkeys.clean_path("lessons\\\\algebra/./x.md"), "lessons/algebra/x.md")

    def test_a_subject_named_in_either_unicode_spelling_is_one_part(self):
        composed = unicodedata.normalize("NFC", "alg\u00e8bre")
        decomposed = unicodedata.normalize("NFD", composed)
        self.assertNotEqual(composed, decomposed)
        self.assertEqual(key("lessons/%s/x.md" % decomposed), "lessons-" + composed)
        self.assertEqual(key("lessons/%s/x.md" % composed), "lessons-" + composed)

    def test_loose_is_reserved_and_never_given(self):
        self.assertEqual(key("loose"), "other")
        self.assertEqual(key("loose/state.json"), "other")


class FilesLeftOutByRule(unittest.TestCase):
    """Section 2.2, "left out of the store, by rule": part_key gives None, with a reason."""

    def assertLeftOut(self, reason, paths):
        for path in paths:
            self.assertIsNone(key(path), path)
            self.assertEqual(partkeys.why_not_carried(path), reason, path)

    def test_backups(self):
        self.assertLeftOut(partkeys.REASON_BACKUPS, ["backups/state-2026-12-20.json", "Backups/x.json",
                                                     "backups", "backups/x.tmp"])

    def test_exports(self):
        self.assertLeftOut(partkeys.REASON_EXPORTS, ["exports/etta-export-2026-12-20.zip",
                                                     "exports/etta-before-link-2026-12-21.zip", "EXPORTS/a"])

    def test_the_sync_state(self):
        self.assertLeftOut(partkeys.REASON_SYNC_STATE, [
            ".etta-sync/link.json", ".etta-sync/base.json", ".etta-sync/out/plan.json",
            ".etta-sync/incoming/state.json", ".etta-sync/aside/20261221-101500/replay.json",
            ".Etta-Sync/link.json"])

    def test_temporary_files(self):
        self.assertLeftOut(partkeys.REASON_TEMPORARY, [
            "state.json.tmp", "pending/quiz.json.tmp", "quizzes/2026-12/%s.json.tmp" % QUIZ_ID,
            "history/2026-12/2026-12-20.jsonl.tmp", "lessons/algebra/notes.md.TMP",
            ".etta-probe", ".etta-probe.tmp", "lessons/algebra/.etta-scratch", "lessons/.etta-work/x.md"])

    def test_python_caches(self):
        self.assertLeftOut(partkeys.REASON_PYCACHE, [
            "__pycache__/x.cpython-38.pyc", "projects/alg_proj_01/__pycache__/model.cpython-311.pyc",
            "projects/alg_proj_01/__PYCACHE__/a.pyc"])

    def test_only_the_top_level_backups_and_exports_are_left_out(self):
        self.assertEqual(key("projects/alg_proj_01/backups/draft.md"), "project-alg_proj_01")
        self.assertEqual(key("lessons/algebra/exports/x.md"), "lessons-algebra")
        self.assertEqual(key("my-folder/etta-sync.txt"), "other")
        self.assertEqual(partkeys.why_not_carried("my-folder/.etta-sync"), partkeys.REASON_TEMPORARY)

    def test_anything_that_is_not_a_plain_path_inside_the_folder(self):
        self.assertLeftOut(partkeys.REASON_NOT_A_PATH, [
            "", "/state.json", "\\state.json", "C:/Etta/state.json", "c:state.json", "../state.json",
            "history/../../state.json", "lessons/algebra/", "state\x00.json", ".", "./", None, 5, b"state.json"])
        self.assertIsNone(partkeys.clean_path("../x"))


class Keys(unittest.TestCase):
    def test_every_key_given_is_a_key(self):
        for path in ["state.json", "history/2026-12/2026-12-20.jsonl", "quizzes/2026-12/%s.json" % QUIZ_ID,
                     "quizzes/2026-12/%s.md" % QUIZ_ID, "lessons/algebra/x.md", "charts/x.svg",
                     "projects/alg_proj_01/BRIEF.md", "dashboard.html", "archive/history.jsonl", "notes.txt",
                     "lessons/My Notes/x.md", "projects/a_b-c.d/x"]:
            self.assertTrue(partkeys.is_key(key(path)), path)
        self.assertTrue(partkeys.is_key("loose"))

    def test_text_that_no_file_could_have_as_its_key_is_not_a_key(self):
        for text in ["", "Core", "log", "log-2026-12", "log-2026-12-6", "log-2026-13-1", "quiz-2026-02-5",
                     "report-26-12-1", "lessons-", "lessons-a/b", "lessons-..", "project-.etta-x",
                     "project-__pycache__", "lessons-alge\u0300bre", "backups", "lessons-a\x00", None, 3]:
            self.assertFalse(partkeys.is_key(text), repr(text))
        self.assertTrue(partkeys.is_key("quiz-2028-02-5"))           # February 29, 2028 exists

    def test_belongs_to_checks_a_path_against_its_part(self):
        self.assertTrue(partkeys.belongs_to("state.json", "core"))
        self.assertFalse(partkeys.belongs_to("state.json", "other"))
        self.assertFalse(partkeys.belongs_to(".etta-sync/link.json", "core"))
        self.assertFalse(partkeys.belongs_to("../outside.txt", "other"))
        self.assertTrue(partkeys.belongs_to("lessons/algebra/x.md", "loose"))   # reserved: any carried path
        self.assertFalse(partkeys.belongs_to(".etta-sync/link.json", "loose"))
        self.assertFalse(partkeys.belongs_to("state.json", "not a key"))

    def test_dated_keys_and_week_numbers(self):
        self.assertEqual(partkeys.dated_key("quiz", datetime.date(2026, 12, 20)), "quiz-2026-12-3")
        self.assertEqual(partkeys.dated_key("log", datetime.date(2027, 1, 29)), "log-2027-01-5")
        self.assertEqual([partkeys.week_of_month(d) for d in (1, 7, 8, 14, 15, 21, 22, 28, 29, 31)],
                         [1, 1, 2, 2, 3, 3, 4, 4, 5, 5])
        for bad in (0, 32):
            with self.assertRaises(ValueError):
                partkeys.week_of_month(bad)
        with self.assertRaises(ValueError):
            partkeys.dated_key("lessons", datetime.date(2026, 12, 20))


class TheWalk(unittest.TestCase):
    """carried_files: what the store and the export carry from a real folder."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-partkeys-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "Etta")
        os.makedirs(self.home)

    def put(self, rel, size=10, data=None):
        path = os.path.join(self.home, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            if data is not None:
                handle.write(data)
            else:
                handle.truncate(size)       # a sparse file: the size is what counts
        return path

    def test_a_folder_with_every_kind_of_file(self):
        carried = {
            "etta.json": "core", "state.json": "core", "state.json.bak": "core", "pending/quiz.json": "core",
            "history/2026-12/2026-12-20.jsonl": "log-2026-12-3", "history/2026-12/2026-12-29.jsonl": "log-2026-12-5",
            "quizzes/2026-12/%s.json" % QUIZ_ID: "quiz-2026-12-3", "quizzes/2026-12/%s.md" % QUIZ_ID: "report-2026-12-3",
            "charts/%s-q1.svg" % QUIZ_ID: "report-2026-12-3", "charts/slope.svg": "charts",
            "lessons/algebra/alg_001-x.md": "lessons-algebra", "projects/alg_proj_01/BRIEF.md": "project-alg_proj_01",
            "dashboard.html": "views", "PROGRESS.md": "views", "archive/history.jsonl": "archive",
            "notes.txt": "other",
        }
        for rel in carried:
            self.put(rel, data=rel.encode("utf-8"))
        for rel in ["backups/state-2026-12-20.json", "exports/etta-export-2026-12-20.zip", ".etta-sync/link.json",
                    ".etta-sync/out/plan.json", "state.json.tmp", ".etta-probe", "projects/alg_proj_01/__pycache__/m.pyc"]:
            self.put(rel)
        found = partkeys.carried_files(self.home)
        by_path = {}
        for part, entries in found["parts"].items():
            self.assertEqual([e["path"] for e in entries], sorted(e["path"] for e in entries), "path order")
            for entry in entries:
                by_path[entry["path"]] = part
                info = os.stat(os.path.join(self.home, *entry["path"].split("/")))
                self.assertEqual((entry["size"], entry["mtime_ns"]), (info.st_size, info.st_mtime_ns))
        self.assertEqual(by_path, carried)
        self.assertEqual(list(found["parts"]), sorted(found["parts"]))
        self.assertEqual(found["left_out"], [])
        self.assertEqual(found["not_carried"], [
            {"path": ".etta-probe", "reason": partkeys.REASON_TEMPORARY},
            {"path": ".etta-sync/", "reason": partkeys.REASON_SYNC_STATE},
            {"path": "backups/", "reason": partkeys.REASON_BACKUPS},
            {"path": "exports/", "reason": partkeys.REASON_EXPORTS},
            {"path": "projects/alg_proj_01/__pycache__/", "reason": partkeys.REASON_PYCACHE},
            {"path": "state.json.tmp", "reason": partkeys.REASON_TEMPORARY},
        ])

    def test_a_project_file_over_the_limit_stays_on_this_device(self):
        limit = C.PROJECT_FILE_MAX_BYTES
        self.put("projects/p1/at-the-limit.jpg", limit)
        self.put("projects/p1/over-the-limit.mov", limit + 1)
        self.put("projects/p1/small.md", 100)
        found = partkeys.carried_files(self.home)
        self.assertEqual([e["path"] for e in found["parts"]["project-p1"]],
                         ["projects/p1/at-the-limit.jpg", "projects/p1/small.md"])
        self.assertEqual(found["left_out"], [{"path": "projects/p1/over-the-limit.mov", "key": "project-p1",
                                              "size": limit + 1, "reason": partkeys.REASON_PROJECT_FILE_TOO_LARGE}])

    def test_no_other_limit_applies_to_etta_s_own_files(self):
        self.put("state.json", 3 * C.OTHER_TOTAL_MAX_BYTES)
        self.put("lessons/algebra/big.md", 2 * C.OTHER_FILE_MAX_BYTES)
        found = partkeys.carried_files(self.home)
        self.assertEqual(found["left_out"], [])
        self.assertEqual(sorted(found["parts"]), ["core", "lessons-algebra"])

    def test_other_files_up_to_their_limits_in_path_order(self):
        each, total = C.OTHER_FILE_MAX_BYTES, C.OTHER_TOTAL_MAX_BYTES
        sizes = [("mine/1", each), ("mine/2", each), ("mine/3", each),
                 ("mine/4", total - 3 * each - 64000),     # 64,000 bytes left
                 ("mine/5", 100000),                       # does not fit
                 ("mine/6", each + 1),                     # too large on its own
                 ("mine/7", 64000)]                        # fits exactly
        for rel, size in sizes:
            self.put(rel, size)
        found = partkeys.carried_files(self.home)
        carried = found["parts"]["other"]
        self.assertEqual([e["path"] for e in carried], ["mine/1", "mine/2", "mine/3", "mine/4", "mine/7"])
        self.assertEqual(sum(e["size"] for e in carried), total)
        self.assertEqual([(e["path"], e["reason"]) for e in found["left_out"]],
                         [("mine/5", partkeys.REASON_OTHER_FILES_FULL),
                          ("mine/6", partkeys.REASON_OTHER_FILE_TOO_LARGE)])

    def test_choose_gives_the_same_answer_without_a_folder_and_in_any_order(self):
        files = [{"path": "mine/%d" % n, "size": 400000, "mtime_ns": n} for n in range(8)]
        files.append({"path": "projects/p/huge.bin", "size": C.PROJECT_FILE_MAX_BYTES + 5, "mtime_ns": 0})
        files.append({"path": "backups/state-2026-12-20.json", "size": 5, "mtime_ns": 0})
        first = partkeys.choose(files)
        shuffled = list(files)
        random.Random(7).shuffle(shuffled)
        self.assertEqual(partkeys.choose(shuffled), first)
        self.assertEqual(len(first["parts"]["other"]), 5)             # 5 x 400,000 = 2 MB
        self.assertEqual(first["parts"]["other"][0], {"path": "mine/0", "size": 400000, "mtime_ns": 0})
        self.assertEqual([e["path"] for e in first["left_out"]], ["mine/5", "mine/6", "mine/7", "projects/p/huge.bin"])
        self.assertEqual(first["not_carried"], [{"path": "backups/state-2026-12-20.json",
                                                 "reason": partkeys.REASON_BACKUPS}])

    def test_the_reasons_name_the_limits_in_plain_words(self):
        self.assertIn("512 KB", partkeys.REASON_PROJECT_FILE_TOO_LARGE)
        self.assertIn("512 KB", partkeys.REASON_OTHER_FILE_TOO_LARGE)
        self.assertIn("2 MB", partkeys.REASON_OTHER_FILES_FULL)

    @unittest.skipUnless(hasattr(os, "symlink"), "this system cannot make links")
    def test_links_are_never_followed_or_carried(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "secret.txt"), "w") as handle:
            handle.write("not the learner's")
        try:
            os.symlink(outside, os.path.join(self.home, "linked-folder"))
            os.symlink(os.path.join(outside, "secret.txt"), os.path.join(self.home, "linked-file.txt"))
        except (OSError, NotImplementedError):
            self.skipTest("this system refuses links")
        self.put("state.json")
        found = partkeys.carried_files(self.home)
        self.assertEqual(found["parts"], {"core": [found["parts"]["core"][0]]})
        self.assertEqual(found["not_carried"], [{"path": "linked-file.txt", "reason": partkeys.REASON_LINK},
                                                {"path": "linked-folder", "reason": partkeys.REASON_LINK}])

    def test_a_folder_that_cannot_be_read_stops_the_walk(self):
        self.put("state.json")
        self.put("lessons/algebra/x.md")
        real_scandir = os.scandir
        refused = os.path.join(self.home, "lessons")

        def scandir(path):
            if os.path.abspath(path) == refused:
                raise PermissionError(13, "Permission denied")
            return real_scandir(path)

        with mock.patch.object(partkeys.os, "scandir", scandir):
            with self.assertRaises(EttaError) as caught:
                partkeys.carried_files(self.home)
        self.assertEqual(caught.exception.code, "E_BAD_FILE")
        self.assertIn("lessons", caught.exception.message)
        self.assertTrue(caught.exception.fix)

    def test_a_missing_folder_is_refused(self):
        with self.assertRaises(EttaError) as caught:
            partkeys.carried_files(os.path.join(self.tmp, "nowhere"))
        self.assertEqual(caught.exception.code, "E_BAD_FILE")

    def test_a_file_removed_during_the_walk_is_simply_not_there(self):
        self.put("state.json")
        doomed = self.put("notes.txt")
        real_scandir = os.scandir

        class Listing(object):
            """A folder listing taken just before notes.txt is deleted."""

            def __init__(self, path):
                self.entries = list(real_scandir(path))
                if os.path.abspath(path) == self_home and os.path.exists(doomed):
                    os.remove(doomed)

            def __enter__(self):
                return iter(self.entries)

            def __exit__(self, *exc):
                return False

        self_home = os.path.abspath(self.home)
        with mock.patch.object(partkeys.os, "scandir", Listing):
            found = partkeys.carried_files(self.home)
        self.assertEqual(sorted(found["parts"]), ["core"])
        self.assertEqual(found["not_carried"], [])

    def test_a_real_home_made_by_init(self):
        now = datetime.datetime(2026, 12, 20, 15, 0, tzinfo=datetime.timezone.utc)
        store.init_home(self.home, {"utc_offset_minutes": 0}, {"name": "Ada"}, now)
        found = partkeys.carried_files(self.home)
        self.assertEqual(sorted(found["parts"]), ["core", "log-2026-12-3"])
        self.assertEqual([e["path"] for e in found["parts"]["core"]], ["etta.json", "state.json"])

    def test_every_walked_path_has_the_key_part_key_gives(self):
        for rel in ["a/b/c.txt", "history/2026-01/2026-01-31.jsonl", "charts/q-20260105-1-a-q1.svg",
                    "quizzes/2026-01/q-20260115-x.json", "projects/p/q/r.txt", "Lessons/Physics/n.md"]:
            self.put(rel)
        found = partkeys.carried_files(self.home)
        for part, entries in found["parts"].items():
            for entry in entries:
                self.assertEqual(key(entry["path"]), part)
                self.assertTrue(partkeys.belongs_to(entry["path"], part))


class RecordAndSlotIds(unittest.TestCase):
    def test_the_record_id_is_the_start_of_the_hash_of_created_at_in_lowercase_base32(self):
        created_at = "2025-12-22T16:31:28Z"
        digest = hashlib.sha256(created_at.encode("utf-8")).digest()
        expected = base64.b32encode(digest).decode("ascii").lower()[:10]
        self.assertEqual(syncids.record_id(created_at), expected)
        self.assertRegex(expected, r"^[a-z2-7]{10}$")
        self.assertTrue(syncids.is_record_id(expected))

    def test_the_same_learner_always_gets_the_same_record_and_another_learner_another(self):
        self.assertEqual(syncids.record_id("2026-12-20T15:00:00Z"), syncids.record_id("2026-12-20T15:00:00Z"))
        self.assertNotEqual(syncids.record_id("2026-12-20T15:00:00Z"), syncids.record_id("2026-12-20T15:00:01Z"))

    def test_a_record_id_needs_created_at_text(self):
        for bad in (None, "", 5, b"2026"):
            with self.assertRaises(ValueError):
                syncids.record_id(bad)

    def test_record_ids_from_the_store_are_checked(self):
        for bad in ("ABCDEFGHIJ", "abcdefghi", "abcdefghijk", "abcdefgh01", None, 7):
            self.assertFalse(syncids.is_record_id(bad), repr(bad))

    def test_slot_ids_are_s_and_nine_random_letters_and_digits(self):
        ids = set(syncids.new_slot_id() for _ in range(2000))
        self.assertEqual(len(ids), 2000)
        for slot in ids:
            self.assertRegex(slot, r"^s[a-z0-9]{9}$")
            self.assertTrue(syncids.is_slot_id(slot))
        self.assertEqual(syncids.new_slot_id(random.Random(3)), syncids.new_slot_id(random.Random(3)))
        for bad in ("head", "s12345678", "s1234567890", "S123456789", "s12345678_", None):
            self.assertFalse(syncids.is_slot_id(bad), repr(bad))


class PartIds(unittest.TestCase):
    SHA = hashlib.sha256(b"a packed stream").hexdigest()

    def test_a_part_id_is_the_key_six_characters_of_the_hash_and_four_random_ones(self):
        pid = syncids.new_part_id("quiz-2026-12-3", self.SHA)
        self.assertRegex(pid, r"^quiz-2026-12-3_%s[a-z0-9]{4}$" % self.SHA[:6])
        self.assertEqual(syncids.part_id_key(pid), "quiz-2026-12-3")
        self.assertTrue(syncids.is_part_id(pid))

    def test_a_key_with_underscores_is_recovered_whole(self):
        pid = syncids.new_part_id("lessons-single_variable_calculus", self.SHA.upper())
        self.assertEqual(syncids.part_id_key(pid), "lessons-single_variable_calculus")
        self.assertIn("_" + self.SHA[:6], pid)                  # the hash is written in lower case

    def test_every_plan_gets_a_fresh_part_id_for_the_same_content(self):
        ids = set(syncids.new_part_id("core", self.SHA) for _ in range(500))
        self.assertGreater(len(ids), 450)       # 36 to the fourth power: repeats are rare, never relied on
        self.assertEqual(syncids.new_part_id("core", self.SHA, random.Random(1)),
                         syncids.new_part_id("core", self.SHA, random.Random(1)))

    def test_a_part_id_needs_a_part_key_and_a_hexadecimal_hash(self):
        for bad_key in ("backups", "", "log-2026-12-6", None):
            with self.assertRaises(ValueError):
                syncids.new_part_id(bad_key, self.SHA)
        for bad_hash in ("abc", "zzzzzzzz", None, 12345678):
            with self.assertRaises(ValueError):
                syncids.new_part_id("core", bad_hash)

    def test_text_that_is_not_a_part_id(self):
        for bad in ("core", "core_", "core_abcdef", "core_abcdef12345", "core_ABCDEF1234", "core_ghijkl1234",
                    "nokey_abcdef1234", "_abcdef1234", "lessons-_abcdef1234", None, 3):
            self.assertIsNone(syncids.part_id_key(bad), repr(bad))
            self.assertFalse(syncids.is_part_id(bad), repr(bad))


class TipAndChecksum(unittest.TestCase):
    def test_the_tip_is_the_hash_of_the_line_without_its_ending(self):
        line = json.dumps({"seq": 7, "type": "note", "payload": {"text": "Fourier \u00e9t\u00e9"}},
                          ensure_ascii=False, separators=(",", ":"))
        expected = hashlib.sha256(line.encode("utf-8")).hexdigest()
        for given in (line, line + "\n", line + "\r\n", line.encode("utf-8"), (line + "\n").encode("utf-8"),
                      bytearray((line + "\r\n").encode("utf-8"))):
            self.assertEqual(syncids.tip_hash(given), expected, repr(given)[:40])

    def test_only_one_line_ending_is_taken_off(self):
        self.assertNotEqual(syncids.tip_hash("x\n\n"), syncids.tip_hash("x"))
        self.assertNotEqual(syncids.tip_hash(" x"), syncids.tip_hash("x"))
        with self.assertRaises(ValueError):
            syncids.tip_hash(None)

    def test_the_tip_of_a_line_the_engine_wrote(self):
        tmp = tempfile.mkdtemp(prefix="etta-tip-")
        self.addCleanup(shutil.rmtree, tmp, True)
        home = os.path.join(tmp, "Etta")
        now = datetime.datetime(2026, 12, 20, 15, 0, tzinfo=datetime.timezone.utc)
        store.init_home(home, {"utc_offset_minutes": 0}, {"name": "Z\u00f6e"}, now)
        path = store.history_paths(home)[-1]
        with open(path, "rb") as handle:
            raw = handle.read().split(b"\n")[0]
        with open(path, encoding="utf-8") as handle:
            text = handle.readline()
        self.assertEqual(syncids.tip_hash(text), hashlib.sha256(raw).hexdigest())

    def test_canonical_json_is_sorted_compact_and_plain_ascii(self):
        self.assertEqual(syncids.canonical_json({"b": [2, "\u00e9"], "a": {"d": None, "c": True}}),
                         '{"a":{"c":true,"d":null},"b":[2,"\\u00e9"]}')
        self.assertEqual(syncids.canonical_json((1, 2)), "[1,2]")

    def test_whole_numbers_read_back_as_doubles_are_written_as_integers(self):
        self.assertEqual(syncids.canonical_json({"gen": 3.0, "seq": -0.0}), '{"gen":3,"seq":0}')
        self.assertEqual(syncids.canonical_json(2 ** 53), str(2 ** 53))

    def test_what_a_head_never_holds_is_refused(self):
        for bad in (0.5, float("nan"), float("inf"), 2 ** 53 + 1, -(2 ** 53) - 1, {1: "x"}, {"a": {1, 2}},
                    object(), b"bytes"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                syncids.canonical_json(bad)

    def test_the_head_checksum_covers_every_other_field_and_survives_doubles(self):
        head = {"etta": 1, "rec": "abcdefghij", "gen": 12, "seq": 4031, "tip": "ab" * 32,
                "learner": {"created_at": "2025-12-22T16:31:28Z", "name": "Ad\u00e0"},
                "chain": [{"gen": 12, "plan": "p1", "seq": 4031, "tip": "ab" * 32}],
                "parts": {"core": {"pid": "core_abcdef1234", "bytes": 198044, "slots": [["s123456789", 3]]}},
                "free": [["s987654321", 2, 11]], "open": [{"device": "d1", "closed": False}]}
        head["checksum"] = syncids.head_checksum(head)
        self.assertEqual(head["checksum"], hashlib.sha256(syncids.canonical_json(
            dict((k, v) for k, v in head.items() if k != "checksum")).encode("ascii")).hexdigest())
        # The store keeps numbers as doubles: every integer may come back as a float.
        returned = json.loads(json.dumps(head), parse_int=float)
        self.assertIsInstance(returned["gen"], float)
        self.assertEqual(syncids.head_checksum(returned), head["checksum"])
        # Any change to any other field changes the checksum; the checksum field itself does not count.
        changed = json.loads(json.dumps(head))
        changed["parts"]["core"]["slots"][0][1] = 4
        self.assertNotEqual(syncids.head_checksum(changed), head["checksum"])
        changed = dict(head, checksum="anything")
        self.assertEqual(syncids.head_checksum(changed), head["checksum"])
        with self.assertRaises(ValueError):
            syncids.head_checksum([head])


class StorePathsAndSyncNames(unittest.TestCase):
    REC = "abcdefgh23"

    def test_the_store_paths_of_one_record(self):
        self.assertEqual(syncids.entry_path(self.REC), "etta/abcdefgh23")
        self.assertEqual(syncids.parts_collection(self.REC), "etta/abcdefgh23/p")
        self.assertEqual(syncids.head_path(self.REC), "etta/abcdefgh23/p/head")
        self.assertEqual(syncids.slot_path(self.REC, "s0a1b2c3d4"), "etta/abcdefgh23/p/s0a1b2c3d4")
        for bad in ("../other", "ABCDEFGH23", ""):
            with self.assertRaises(ValueError):
                syncids.head_path(bad)
        with self.assertRaises(ValueError):
            syncids.slot_path(self.REC, "head")

    def test_the_names_inside_the_sync_folder(self):
        self.assertEqual(syncids.SYNC_DIR, ".etta-sync")
        self.assertEqual(syncids.SYNC_DIR, partkeys.SYNC_DIR)
        self.assertEqual(
            [syncids.LINK_PATH, syncids.BASE_PATH, syncids.INDEX_PATH, syncids.STEP_PATH, syncids.OUT_PATH,
             syncids.PLAN_PATH, syncids.RECORD_PAGE_PATH, syncids.INCOMING_PATH, syncids.ASIDE_PATH],
            [".etta-sync/link.json", ".etta-sync/base.json", ".etta-sync/index.json", ".etta-sync/step.json",
             ".etta-sync/out", ".etta-sync/out/plan.json", ".etta-sync/out/record-page.html",
             ".etta-sync/incoming", ".etta-sync/aside"])
        self.assertEqual(syncids.REPLAY_FILE, "replay.json")
        self.assertEqual(syncids.BASE_NOT_HELD, "not_held")
        self.assertEqual(syncids.sync_path("/h", "aside", "t1", syncids.REPLAY_FILE),
                         os.path.join("/h", ".etta-sync", "aside", "t1", "replay.json"))

    def test_nothing_in_the_sync_folder_is_ever_carried(self):
        for rel in (syncids.LINK_PATH, syncids.BASE_PATH, syncids.INDEX_PATH, syncids.STEP_PATH,
                    syncids.PLAN_PATH, syncids.RECORD_PAGE_PATH, syncids.INCOMING_PATH + "/state.json",
                    syncids.ASIDE_PATH + "/t1/" + syncids.REPLAY_FILE):
            self.assertIsNone(partkeys.part_key(rel), rel)


class LinkedFolders(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="etta-linked-")
        self.addCleanup(shutil.rmtree, self.home, True)

    def write(self, name, data):
        os.makedirs(syncids.sync_path(self.home), exist_ok=True)
        with open(syncids.sync_path(self.home, name), "wb") as handle:
            handle.write(data)

    def test_a_folder_is_linked_only_when_it_holds_link_json(self):
        self.assertFalse(syncids.is_linked(self.home))
        os.makedirs(syncids.sync_path(self.home, syncids.OUT_DIR))       # `sync page` before linking
        self.assertFalse(syncids.is_linked(self.home))
        self.write(syncids.LINK_FILE, b"{}")
        self.assertTrue(syncids.is_linked(self.home))

    def test_the_keys_not_held_are_read_from_base_json(self):
        self.assertEqual(syncids.read_not_held(self.home), [])
        self.write(syncids.BASE_FILE, json.dumps({"not_held": ["quiz-2026-12-3", "core", "../x", 5,
                                                               "quiz-2026-12-3", "lessons-algebra"]}).encode())
        self.assertEqual(syncids.read_not_held(self.home), ["core", "lessons-algebra", "quiz-2026-12-3"])

    def test_a_damaged_base_json_marks_nothing(self):
        for data in (b"{not json", b"\xff\xfe", b"[1, 2]", b'{"not_held": "core"}', b'{"other": 1}'):
            self.write(syncids.BASE_FILE, data)
            self.assertEqual(syncids.read_not_held(self.home), [], data)


class TheNumbersTheDesignFixes(unittest.TestCase):
    EXPECTED = {
        "SYNC_FORMAT": 1,
        "PACKED_HEAD_FORMAT": 2,
        "SLICE_MAX_BYTES": 250000,
        "STORE_DOCUMENT_MAX_BYTES": 262144,
        "STORE_CALL_MAX_DOCUMENTS": 50,
        "STORE_CALL_MAX_BYTES": 960 * 1024,
        "STORE_MAX_BYTES": 100000000,
        "STORE_MAX_DOCUMENTS": 25000,
        "CALL_BUDGET_DOCUMENTS": 49,
        "CALL_BUDGET_BYTES": 900 * 1024,
        "STORE_IN_FILTER_MAX_VALUES": 30,
        "HEAD_CHAIN_LENGTH": 30,
        "KEPT_CORES": 7,
        "HEAD_WARN_BYTES": 160000,
        "STORE_WARN_BYTES": 80000000,
        "STORE_WARN_DOCUMENTS": 20000,
        "PRESENCE_WINDOW_MINUTES": 30,
        "LOAD_ROUNDS": 3,
        "RATE_WAIT_SECONDS": 30,
        "LOST_REPLY_RESENDS": 1,
        "STORE_LIST_LIMIT": 1000,
        "REPLAY_GAP_SECONDS": 60,
        "PROJECT_FILE_MAX_BYTES": 512000,
        "OTHER_FILE_MAX_BYTES": 512000,
        "OTHER_TOTAL_MAX_BYTES": 2000000,
        "EXPORT_VERSION": 4,
        "EXPORT_WARN_BYTES": 25000000,
        "CHAT_ATTACHMENT_MAX_BYTES": 30000000,
        "IMPORT_FILE_MAX_BYTES": 64000000,
        "IMPORT_TOTAL_MAX_BYTES": 2000000000,
    }

    def test_each_value(self):
        for name, value in self.EXPECTED.items():
            self.assertEqual(getattr(C, name), value, name)

    def test_each_has_a_comment_in_words(self):
        path = os.path.join(_paths.SCRIPTS_DIR, "ettalib", "constants.py")
        with open(path, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        for name in self.EXPECTED:
            line = next(text for text in lines if re.match(r"^%s\s*=" % name, text))
            comment = line.split("#", 1)[1] if "#" in line else ""
            self.assertRegex(comment, r"[a-z]{3,} [a-z]{2,}", "%s has no comment in words" % name)

    def test_the_engine_stays_inside_the_store_s_limits(self):
        self.assertLess(C.SLICE_MAX_BYTES, C.STORE_DOCUMENT_MAX_BYTES)
        self.assertLess(C.CALL_BUDGET_DOCUMENTS, C.STORE_CALL_MAX_DOCUMENTS)
        self.assertLess(C.CALL_BUDGET_BYTES, C.STORE_CALL_MAX_BYTES)
        self.assertLess(C.STORE_WARN_BYTES, C.STORE_MAX_BYTES)
        self.assertLess(C.STORE_WARN_DOCUMENTS, C.STORE_MAX_DOCUMENTS)
        self.assertLess(C.EXPORT_WARN_BYTES, C.CHAT_ATTACHMENT_MAX_BYTES)
        self.assertLessEqual(C.OTHER_FILE_MAX_BYTES, C.OTHER_TOTAL_MAX_BYTES)
        self.assertLessEqual(C.IMPORT_FILE_MAX_BYTES, C.IMPORT_TOTAL_MAX_BYTES)
        self.assertLessEqual(C.SLICE_MAX_BYTES, C.CALL_BUDGET_BYTES)    # a slice always fits in one call

    def test_kept_cores_stand_in_for_the_daily_backups(self):
        self.assertEqual(C.KEPT_CORES, C.BACKUPS_KEPT)


class AgreesWithTheEngine(unittest.TestCase):
    """partkeys spells the engine's own names itself, so that it imports nothing heavy; they must agree."""

    def test_the_folder_and_file_names(self):
        self.assertEqual(sorted(partkeys._CORE_FILES),
                         sorted(name.lower() for name in (C.MARKER_FILE, store.STATE_FILE, store.BAK_FILE)))
        self.assertEqual(sorted(partkeys._VIEW_FILES),
                         sorted(name.lower() for name in (dashboard.HTML_FILE, dashboard.MARKDOWN_FILE)))
        self.assertEqual(partkeys.PENDING_DIR, store.PENDING_FILE.split("/")[0])
        self.assertEqual(partkeys.HISTORY_DIR, store.HISTORY_DIR)
        self.assertEqual(partkeys.QUIZZES_DIR, store.QUIZZES_DIR)
        self.assertEqual(partkeys.ARCHIVE_DIR, store.ARCHIVE_DIR)
        self.assertEqual(partkeys.BACKUPS_DIR, store.BACKUPS_DIR)
        self.assertEqual(partkeys.PROJECTS_DIR, projects.PROJECTS_DIR)

    def test_a_quiz_id_and_a_dated_key_have_one_pattern_each(self):
        # C374: the pattern of a quiz id was written in four modules and that of a dated key in
        # three, and the copies read a trailing line break and non-ASCII digits differently.
        from ettalib import replay, replayaside, syncpack, transfer
        for module in (store, transfer, replay, replayaside):
            self.assertIs(module._QUIZ_ID, partkeys.QUIZ_ID, module.__name__)
        self.assertIs(transfer._DATED_KEY, partkeys.DATED_KEY)
        self.assertIs(syncpack._DATED, partkeys.DATED_KEY)
        self.assertEqual(partkeys.QUIZ_ID.match(QUIZ_ID).group(1, 2, 3), ("2026", "12", "20"))
        for not_an_id in (QUIZ_ID + "\n", QUIZ_ID + "/x", "x" + QUIZ_ID,
                          QUIZ_ID.replace("2026", "202\u0666"), QUIZ_ID.replace("2026", "\uff12026")):
            # .match and .fullmatch agree: the pattern ends at the end of the text
            self.assertIsNone(partkeys.QUIZ_ID.match(not_an_id), repr(not_an_id))
            self.assertIsNone(partkeys.QUIZ_ID.fullmatch(not_an_id), repr(not_an_id))
            with self.assertRaises(EttaError) as raised:
                store.quiz_record_path(not_an_id)
            self.assertEqual(raised.exception.code, "E_UNKNOWN_QUIZ")
            self.assertFalse(replay._is_quiz_id(not_an_id), repr(not_an_id))
        self.assertTrue(partkeys.is_key("log-2026-01-1"))
        for not_a_key in ("log-\uff12\uff10\uff12\uff16-01-1", "log-2026-01-1\n", "log-2026-01-6"):
            self.assertIsNone(partkeys.DATED_KEY.fullmatch(not_a_key), repr(not_a_key))
            self.assertFalse(partkeys.is_key(not_a_key), repr(not_a_key))

    def test_the_folder_names_are_defined_once(self):
        # C374: store and projects take the names from partkeys instead of spelling them again.
        for module, names in ((store, ("HISTORY_DIR", "QUIZZES_DIR", "ARCHIVE_DIR", "BACKUPS_DIR", "SYNC_DIR")),
                              (projects, ("PROJECTS_DIR",))):
            with open(module.__file__, encoding="utf-8") as handle:
                source = handle.read()
            for name in names:
                self.assertIn("\n%s = partkeys.%s" % (name, name), source, name)

    def test_the_files_the_engine_writes_get_their_rows(self):
        self.assertEqual(key(store.PENDING_FILE), "core")
        self.assertEqual(key(store.ARCHIVE_FILE), "archive")
        self.assertEqual(key(store._quiz_record_path(QUIZ_ID)), "quiz-2026-12-3")
        self.assertEqual(key(store._quiz_record_path(QUIZ_ID)[:-len(".json")] + ".md"), "report-2026-12-3")
        self.assertEqual(key("charts/%s-%s.svg" % (QUIZ_ID, "q2")), "report-2026-12-3")
        self.assertEqual(key("lessons/algebra/alg_026-%s.md" % store.slug("Slope & Intercept")), "lessons-algebra")
        self.assertEqual(key("projects/alg_proj_01/feedback-2026-12-20-2.md"), "project-alg_proj_01")


if __name__ == "__main__":
    unittest.main()
