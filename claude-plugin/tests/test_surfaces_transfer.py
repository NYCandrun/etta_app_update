"""transfer.py: the export zip, and the `import` command's way into a fresh home.

The export zip itself is tested in depth in test_export_zip.py. Here: the export file the
`export` command writes, what `import` does with it in a new folder, and the refusal of any
file that is not a zip. C165: until 1.15 this file tested the import of the one-file JSON
exports (versions 2 and 3) that Etta wrote while it was being developed. No published
version ever wrote one, the owner starts clean, and the reader is gone; each of those tests
now holds the zip import to the same thing, or shows that such a file is refused whole.
"""

import hashlib
import json
import os
import shutil
import sys
import unittest
import zipfile
from datetime import datetime, timezone
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from test_surfaces_support import HomeCase, NOW, TODAY, day  # noqa: E402

from ettalib import constants as C  # noqa: E402
from ettalib import partkeys, quizflow, session, store, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

LATER = datetime(2026, 12, 20, 18, 30, 0, tzinfo=timezone.utc)
QUIZ_ID = "q-20261219-101500-alg_001"
OLD_QUIZ_ID = "q-20261201-090000-alg_001"


# --- the tests -------------------------------------------------------------------------------

def file_hash(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def quiz_record(quiz_id, date, chart=None):
    """A recorded quiz as quizflow keeps it (the fields review reads)."""
    review = [{"id": "q1", "prompt": "Solve 2x = 6.", "verdict": "correct", "your_answer": "x = 3"},
              {"id": "q2", "prompt": "Solve x + 4 = 1.", "verdict": "incorrect", "your_answer": "x = 5",
               "correct_answer": "x = -3", "feedback": "Subtract 4 from both sides.", "pattern": "sign_error"}]
    if chart:
        review[0]["figure"] = chart
    # C418: this record once held no "questions" and no "results". A record's file is now read
    # as a quiz's record only if it holds what every reader of one uses
    # (store.quiz_record_fault), so they are here, with what quizflow.review reads of them.
    return {"quiz_id": quiz_id, "kind": "standard", "concept": "alg_001", "title": "Linear equations",
            "date": date, "score": {"correct": 1, "total": 2, "percent": 50}, "passed": False,
            "questions": [{"id": "q1", "prompt": "Solve 2x = 6."}, {"id": "q2", "prompt": "Solve x + 4 = 1."}],
            "results": [{"id": "q1", "verdict": "correct", "score": 1.0, "learner_answer": "x = 3",
                         "correct_answer": "x = 3", "feedback": "", "pattern": None},
                        {"id": "q2", "verdict": "incorrect", "score": 0.0, "learner_answer": "x = 5",
                         "correct_answer": "x = -3", "feedback": "Subtract 4 from both sides.",
                         "pattern": "sign_error"}],
            "review": review}


def json_export(state, version=3, **records):
    """The text of a one-file JSON export as Etta wrote them while it was being developed
    (export versions 2 and 3): the state with its checksum, and from version 3 the records.
    This version reads no such file; the tests need one to show that it is refused."""
    body = {key: value for key, value in state.items() if not key.startswith("_") and key != "checksum"}
    bundle = {"app": "Etta", "kind": "skill-export", "export_version": version,
              "exported_at": "2026-12-20T15:00:00Z", "state": body, "state_checksum": store.checksum(body)}
    if version >= 3:
        bundle["records"] = {"quizzes": [], "files": {}, "history": []}
        bundle["records"].update(records)
    return json.dumps(bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"


def tree(folder):
    """{relative path: SHA-256} of every file under `folder`."""
    found = {}
    for where, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(where, name)
            found[os.path.relpath(path, folder).replace(os.sep, "/")] = file_hash(path)
    return found


def rewritten(zip_path, out_path, change):
    """A copy of an export zip after change(members), members being {name: bytes} of every
    file but the list of contents, which is then brought in line: sizes and hashes match."""
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.namelist()
        manifest = json.loads(archive.read(names[0]).decode("utf-8"))
        members = {name: archive.read(name) for name in names[1:]}
    change(members)
    for item in manifest["files"]:
        data = members[item["path"]]
        item["size"], item["sha256"] = len(data), hashlib.sha256(data).hexdigest()
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("etta-export.json", json.dumps(manifest))
        for name in names[1:]:
            archive.writestr(name, members[name])
    return out_path


def with_state(change):
    """What `rewritten` takes to alter the exported state, in state.json and its copy, with
    the checksum put right: only the value is changed."""
    def changed(members):
        for name in ("state.json", "state.json.bak"):
            state = json.loads(members[name].decode("utf-8"))
            change(state)
            state["checksum"] = store.checksum(state)
            members[name] = json.dumps(state).encode("utf-8")
    return changed


class ExportTest(HomeCase):
    """The `export` command's file: exports/etta-export-<the learner's local date>.zip."""

    def setUp(self):
        super().setUp()
        self.finish_onboarding()
        self.complete("alg_001")
        self.place("alg_002")
        self.state["xp"]["total"] = 130
        self.save()

    def test_export_file(self):
        out = transfer.export_bundle(self.home, self.state, NOW)
        name = "exports/etta-export-%s.zip" % day(0)
        self.assertEqual((out["path"], out["dirty"]), (name, [name]))
        self.assertEqual(out["bytes"], os.path.getsize(self.path(*name.split("/"))))
        self.assertIs(out["complete"], True)
        self.assertEqual(out["left_out"], [{"path": "backups/", "reason": partkeys.REASON_BACKUPS}])
        self.assertEqual((out["files"], out["carried"]["files"], out["carried"]["history_days"],
                          out["carried"]["record_files"]), (4, 4, 1, 3))
        # C414: this test once required this sentence alone and no warning. Its record holds a
        # finished lesson as a version before 1.16 saved one (no word of a page) and no page, so
        # the export cannot tell whether a page is missing; it stays complete, and the tutor
        # is told by the count and the warning below. In the second round the test required
        # the learner's `say` to end "Etta cannot tell whether a page of 1 lesson is missing
        # from it: ..."; that sentence is now said only where the export is not complete, so
        # this is the one sentence again.
        self.assertEqual(out["say"], "Your whole Etta record is saved in etta-export-%s.zip (%d KB), in the "
                         "exports folder of your Etta folder." % (day(0), (out["bytes"] + 999) // 1000))
        self.assertEqual(out["lesson_pages_not_recorded"], 1)
        self.assertEqual(len(out["warnings"]), 1)
        self.assertIn("cannot tell whether a page is missing from it", out["warnings"][0])
        with zipfile.ZipFile(self.path(*name.split("/"))) as archive:
            names = archive.namelist()
            manifest = json.loads(archive.read(names[0]).decode("utf-8"))
            self.assertEqual(names, ["etta-export.json", "etta.json", "state.json", "state.json.bak",
                                     "history/2026-12/%s.jsonl" % day(0)])
            self.assertEqual(hashlib.sha256(archive.read("state.json")).hexdigest(), file_hash(self.path("state.json")))
        self.assertEqual((manifest["app"], manifest["kind"], manifest["export_version"], manifest["exported_at"]),
                         ("Etta", "skill-export", C.EXPORT_VERSION, "2026-12-20T15:00:00Z"))
        self.assertEqual(manifest["learner"], {"created_at": self.saved_state()["created_at"], "name": "Ada"})
        self.assertEqual([item["path"] for item in manifest["files"]], names[1:])
        self.assertEqual(manifest["counts"], out["carried"])

    def test_working_keys_are_left_out(self):
        self.state["_scratch"] = {"x": 1}
        out = transfer.export_bundle(self.home, self.state, NOW)
        with zipfile.ZipFile(self.path(*out["path"].split("/"))) as archive:
            text = b"".join(archive.read(name) for name in archive.namelist())
        self.assertNotIn(b"_scratch", text)
        self.assertNotIn(b"_base", text)

    def test_export_is_named_for_the_local_date_and_changes_no_state(self):
        self.state["settings"]["utc_offset_minutes"] = -600   # 15:00 UTC is still the 20th; 05:00 UTC is the 19th
        early = datetime(2026, 12, 20, 5, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(transfer.export_bundle(self.home, self.state, early)["path"],
                         "exports/etta-export-%s.zip" % day(-1))
        self.assertEqual(self.saved_state()["seq"], self.state["seq"])
        self.assertEqual(len(self.events()), 2)   # init and the set-up commit only


class ImportBundleTest(HomeCase):
    """Export from one home, import into another."""

    created = datetime(2026, 11, 1, 9, 0, 0, tzinfo=timezone.utc)

    def setUp(self):
        super().setUp()
        self.finish_onboarding()
        self.state["settings"].update(daily_goal_minutes=45, days_per_week=5, tz=None, utc_offset_minutes=60)
        self.state["learner"]["interests"] = ["rockets"]
        self.state["learner"]["notes"] = [{"date": day(-1), "text": "likes worked examples"}]
        self.complete("alg_001", mistakes=[{"date": day(-3), "q": "q", "a": "a", "correct": "c",
                                            "pattern": "sign_error", "note": None}], awards="lqm")
        self.complete("alg_002", on=-10, due=-2)
        self.place("alg_003")
        self.state["xp"] = {"total": 190, "modules": ["alg_m01"], "domains": [], "projects": ["alg_proj_01"]}
        self.state["streak"] = {"current": 3, "longest": 5, "last_active": day(0), "previous_active": None}
        self.state["activity"]["seconds"] = {day(-1): 1500, day(0): 600}
        self.state["projects"] = {"alg_proj_01": {"status": "passed", "score": 82, "date": day(-1), "attempts": 1}}
        self.save()
        self.export_path = self.path(*transfer.export_bundle(self.home, self.state, NOW)["path"].split("/"))
        self.new_home = os.path.join(self.tmp, "NewEtta")
        store.init_home(self.new_home, {"daily_goal_minutes": 15}, {"name": "Someone"}, NOW)

    def changed(self, change):
        """A copy of the export after change(members) (see `rewritten`)."""
        self.changed_files = getattr(self, "changed_files", 0) + 1
        return rewritten(self.export_path, os.path.join(self.tmp, "changed-%d.zip" % self.changed_files), change)

    def old_json(self, name="etta-export-2026-12-20.json", **options):
        """The path of a one-file JSON export of this learner, as no version reads any more."""
        path = os.path.join(self.tmp, name)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(json_export(self.saved_state(), **options))
        return path

    def test_round_trip_into_a_fresh_home(self):
        original = self.saved_state()
        out = transfer.import_bundle(self.new_home, self.export_path, apply=True, now=LATER)
        self.assertTrue(out["applied"])
        self.assertEqual(out["seq"], original["seq"] + 1)
        self.assertEqual(out["imported"]["concepts"], 3)
        self.assertIn("state.json", out["dirty"])
        self.assertIn("history/2026-12/%s.jsonl" % day(0), out["dirty"])

        restored = self.saved_state(self.new_home)
        for section in ("settings", "learner", "onboarding", "concepts", "xp", "streak", "projects"):
            self.assertEqual(restored[section], original[section], section)
        self.assertEqual(restored["activity"]["seconds"], original["activity"]["seconds"])
        self.assertEqual(restored["created_at"], original["created_at"])
        self.assertEqual(restored["schema_version"], C.SCHEMA_VERSION)
        self.assertEqual(restored["imports"], [{"source": "skill-export", "date": day(0),
                                                "file": os.path.basename(self.export_path),
                                                "concepts": 3, "xp": 0}])
        # The restored learner behaves the same: same statuses, same plan.
        loaded = store.load(self.new_home)
        self.assertEqual(session.build(loaded, self.cur, TODAY), session.build(self.state, self.cur, TODAY))

    def test_the_history_alone_can_rebuild_the_imported_state(self):
        transfer.import_bundle(self.new_home, self.export_path, apply=True, now=LATER)
        rebuilt = store.rebuild(self.new_home)
        restored = self.saved_state(self.new_home)
        for section in ("settings", "learner", "onboarding", "concepts", "xp", "streak", "projects", "activity"):
            self.assertEqual(rebuilt[section], restored[section], section)
        event = self.events(self.new_home)[-1]
        self.assertEqual(event["type"], "import")
        self.assertEqual(event["payload"]["source"], "skill-export")
        self.assertEqual(event["payload"]["concepts"], 3)
        self.assertEqual(event["payload"]["file"], os.path.basename(self.export_path))

    def test_the_carried_history_reads_before_the_new_homes_own(self):
        # C165: the history arrives whole, line for line, and the import's own event follows
        # it. (A JSON export brought a summary instead, kept apart in archive/history.jsonl.)
        carried = list(store.iter_events(self.home))
        transfer.import_bundle(self.new_home, self.export_path, apply=True, now=LATER)
        events = list(store.iter_events(self.new_home))
        self.assertEqual([event["type"] for event in events], ["init", "test_setup", "import"])
        self.assertEqual(events[:-1], carried)
        self.assertFalse(os.path.exists(os.path.join(self.new_home, "archive")))

    def test_dry_run_reports_and_writes_nothing(self):
        before = tree(self.new_home)
        out = transfer.import_bundle(self.new_home, self.export_path)
        self.assertEqual(out["applied"], False)
        self.assertEqual(out["can_apply"], True)
        self.assertEqual(out["exported_at"], "2026-12-20T15:00:00Z")
        self.assertEqual(out["would_import"], {
            "learner": "Ada", "concepts": 3, "attempted": 2, "placed": 1, "xp": 190,
            "streak_days": 3, "projects": 1, "study_days": 2, "onboarding_complete": True})
        self.assertEqual(out["carried"]["history_days"], 2)
        self.assertEqual((out["unknown_ids"], out["unknown_count"]), ([], 0))
        self.assertNotIn("dirty", out)
        self.assertEqual(tree(self.new_home), before)
        self.assertEqual(len(self.events(self.new_home)), 1)

    def test_a_home_with_progress_is_never_overwritten(self):
        before = self.saved_state()
        dry = transfer.import_bundle(self.home, self.export_path)
        self.assertEqual(dry["can_apply"], False)
        self.assertIn("already holds", dry["blocked"])
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.home, self.export_path, apply=True)
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
        self.assertTrue(caught.exception.fix)
        self.assertEqual(self.saved_state(), before)

    def test_a_home_where_only_settings_changed_is_still_fresh(self):
        used = store.load(self.new_home)
        used["learner"]["name"] = "Renamed"
        store.commit(self.new_home, used, "setting", {}, NOW)          # seq 1, nothing learned
        out = transfer.import_bundle(self.new_home, self.export_path, apply=True, now=LATER)
        self.assertEqual(out["seq"], self.saved_state()["seq"] + 1)
        self.assertEqual(self.saved_state(self.new_home)["learner"]["name"], "Ada")

    def test_any_learning_makes_a_home_not_fresh(self):
        changes = {
            "a concept row": lambda state: state["concepts"].update(alg_009={"attempts": 1, "mastery": 0.5}),
            "XP": lambda state: state["xp"].update(total=10),
            "a project": lambda state: state["projects"].update(alg_proj_01={"status": "revise"}),
            "a badge": lambda state: state.update(badges=[{"id": "first_quiz", "date": day(0)}]),
            "onboarding": lambda state: state.update(onboarding={"complete": True, "placement": None}),
        }
        for what, change in changes.items():
            used = store.load(self.new_home)
            change(used)
            with mock.patch.object(store, "load", return_value=used):
                self.assertFalse(transfer.import_bundle(self.new_home, self.export_path)["can_apply"], what)
                with self.assertRaises(EttaError) as caught:
                    transfer.import_bundle(self.new_home, self.export_path, apply=True)
            self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY", what)
        self.assertEqual(self.saved_state(self.new_home)["seq"], 0)

    def test_importing_twice_is_refused(self):
        transfer.import_bundle(self.new_home, self.export_path, apply=True, now=LATER)
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, self.export_path, apply=True, now=LATER)
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")

    def test_no_study_time_is_credited_for_the_gap_before_the_import(self):
        transfer.import_bundle(self.new_home, self.export_path, apply=True, now=LATER)
        restored = self.saved_state(self.new_home)
        self.assertEqual(restored["activity"]["seconds"][day(0)], 600)
        self.assertEqual(restored["activity"]["last_event_kind"], "import")
        self.assertEqual(restored["activity"]["last_event_at"], "2026-12-20T18:30:00Z")

    def test_now_defaults_to_the_clock(self):
        transfer.import_bundle(self.new_home, self.export_path, apply=True)   # ETTA_NOW is pinned
        self.assertEqual(self.saved_state(self.new_home)["updated_at"], "2026-12-20T15:00:00Z")

    def test_rows_for_concepts_this_curriculum_lacks_are_kept_and_reported(self):
        def add_unknown(state):
            state["concepts"]["gone_001"] = {"attempts": 2, "mastery": 0.75}
        path = self.changed(with_state(add_unknown))
        dry = transfer.import_bundle(self.new_home, path)
        self.assertEqual((dry["unknown_ids"], dry["unknown_count"]), (["gone_001"], 1))
        self.assertTrue(dry["unknown_note"])
        out = transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertEqual((out["unknown_ids"], out["unknown_count"]), (["gone_001"], 1))
        self.assertTrue(out["unknown_note"])
        concepts = self.saved_state(self.new_home)["concepts"]
        self.assertEqual(sorted(concepts), ["alg_001", "alg_002", "alg_003", "gone_001"])
        self.assertEqual(concepts["gone_001"], {"attempts": 2, "mastery": 0.75})

    def test_a_json_export_is_refused_and_nothing_is_written(self):
        # C165: this file imported until 1.15. Now nothing but a zip is read: the refusal comes
        # before the home is looked at, in a dry run and when applying, and says what an
        # export is.
        path = self.old_json()
        before = tree(self.new_home)
        for apply in (False, True):
            with self.assertRaises(EttaError) as caught:
                transfer.import_bundle(self.new_home, path, apply=apply, now=LATER)
            self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
            self.assertEqual(caught.exception.message, "%s is not an Etta export: an export is the zip file "
                             "that Etta's `export` command writes." % path)
            self.assertIn("Nothing was changed", caught.exception.fix)
        self.assertEqual(tree(self.new_home), before)
        self.assertEqual(store.load(self.new_home)["seq"], 0)

    def test_a_json_export_of_the_state_alone_is_refused_too(self):
        # C165: export version 2 carried the state and no records. It is no more read than
        # version 3, whatever the home it is offered to: one that already holds progress gets
        # the same answer, not E_HOME_NOT_EMPTY.
        path = self.old_json("version-2.json", version=2)
        for home in (self.new_home, self.home):
            with self.assertRaises(EttaError) as caught:
                transfer.import_bundle(home, path, apply=True, now=LATER)
            self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
        self.assertFalse(os.path.exists(os.path.join(self.new_home, "archive")))
        self.assertEqual([e["type"] for e in store.iter_events(self.new_home)], ["init"])

    def test_files_that_are_not_an_etta_skill_export(self):
        def put(name, data):
            path = os.path.join(self.tmp, name)
            with open(path, "wb") as handle:
                handle.write(data)
            return path

        newer = json.loads(json_export(self.saved_state()))
        newer["export_version"] = 9
        cases = [
            os.path.join(self.tmp, "missing.json"),
            os.path.join(self.tmp, "missing.zip"),
            self.tmp,                                                  # a folder
            put("empty.zip", b""),
            put("one-byte.zip", b"P"),
            put("broken.json", b'{"app": "Etta", "state": {'),
            put("words.txt", b"this is my export\n"),
            put("newer.json", json.dumps(newer).encode("utf-8")),      # C165: no longer E_NEWER_SCHEMA
            put("start-only.zip", b"PK\x03\x04 and then nothing a zip holds"),
        ]
        before = tree(self.new_home)
        for path in cases:
            for apply in (False, True):
                with self.assertRaises(EttaError, msg=path) as caught:
                    transfer.import_bundle(self.new_home, path, apply=apply)
                self.assertEqual(caught.exception.code, "E_BAD_IMPORT", path)
                self.assertTrue(caught.exception.fix)
        self.assertEqual(tree(self.new_home), before)

    def test_any_other_file_is_pointed_at_the_export_command(self):
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, self.old_json())
        self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
        self.assertIn("not an Etta export", caught.exception.message)
        self.assertIn("`export`", caught.exception.fix)
        self.assertNotIn(".json", caught.exception.fix)

    def test_a_newer_data_format_is_refused(self):
        def newer(state):
            state["schema_version"] = C.SCHEMA_VERSION + 1
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, self.changed(with_state(newer)), apply=True)
        self.assertEqual(caught.exception.code, "E_NEWER_SCHEMA")

    def test_an_older_data_format_is_refused_whole(self):
        # C375: an export in a data format this engine no longer reads is refused in the dry
        # run and when applied, and nothing is changed. (C165: shown on a zip; a JSON export
        # is not read far enough to learn its data format.)
        def older(state):
            state["schema_version"] = C.SCHEMA_OLDEST_READ - 1
        path = self.changed(with_state(older))
        before = tree(self.new_home)
        for apply in (False, True):
            with self.assertRaises(EttaError) as caught:
                transfer.import_bundle(self.new_home, path, apply=apply)
            self.assertEqual(caught.exception.code, "E_OLDER_SCHEMA")
            self.assertIn("earlier version of Etta", caught.exception.message)
            self.assertIn("This export file", caught.exception.say)
        self.assertEqual(tree(self.new_home), before)

    def test_a_state_that_holds_the_wrong_kind_of_value_is_refused(self):
        # C346: with a matching checksum these imported, and the record then failed to open.
        before = tree(self.new_home)
        for section, key, value in (("settings", "daily_goal_minutes", "twenty"), ("xp", "total", "a lot"),
                                    ("settings", "utc_offset_minutes", 999999)):
            path = self.changed(with_state(lambda state: state[section].update({key: value})))
            for apply in (False, True):
                with self.assertRaises(EttaError) as caught:
                    transfer.import_bundle(self.new_home, path, apply=apply)
                self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
                self.assertIn("%s.%s" % (section, key), caught.exception.message)
        self.assertEqual(tree(self.new_home), before)

    def test_an_edited_or_damaged_export_is_refused(self):
        def edit_state(members):
            members["state.json"] = members["state.json"].replace(b'"total": 190', b'"total": 999')

        def edit_history(members):
            name = "history/2026-12/%s.jsonl" % day(0)
            members[name] = members[name].replace(b"0.9", b"1.0")

        for change in (edit_state, edit_history):
            # The file is changed and its list of contents is not: the hash gives it away.
            changed = os.path.join(self.tmp, "edited.zip")
            with zipfile.ZipFile(self.export_path) as archive:
                names = archive.namelist()
                members = {name: archive.read(name) for name in names}
            edited = dict(members)
            change(edited)
            self.assertNotEqual(edited, members)
            with zipfile.ZipFile(changed, "w", zipfile.ZIP_DEFLATED) as archive:
                for name in names:
                    archive.writestr(name, edited[name])
            with self.assertRaises(EttaError) as caught:
                transfer.import_bundle(self.new_home, changed, apply=True)
            self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
            self.assertIn("changed or damaged", caught.exception.message)
        self.assertEqual(store.load(self.new_home)["seq"], 0)

    def test_importing_needs_an_etta_home(self):
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(os.path.join(self.tmp, "nowhere"), self.export_path)
        self.assertEqual(caught.exception.code, "E_NO_HOME")


class BundleRecordsTest(HomeCase):
    """The files an export carries beside the state arrive where the engine reads them."""

    def setUp(self):
        super().setUp()
        self.finish_onboarding()
        chart = "charts/%s-fig1.svg" % QUIZ_ID
        self.files = {
            "quizzes/2026-12/%s.md" % QUIZ_ID: "# Quiz: Linear equations\n\nScore: 1 of 2\n",
            "quizzes/2026-12/%s.md" % OLD_QUIZ_ID: "# Quiz: Linear equations\n\nScore: 0 of 2\n",
            "lessons/algebra/alg_001-linear-equations.md": "# Linear equations\n\nNotes \u2014 balance both sides.\n",
            "projects/alg_proj_01/feedback-2026-12-18.md": "# Feedback\n\nRevise.\n",
            "projects/alg_proj_01/feedback-2026-12-19.md": "# Feedback\n\nCloser.\n",
            "projects/alg_proj_01/feedback-2026-12-19-2.md": "# Feedback\n\nPassed.\n",
            chart: "<svg xmlns='http://www.w3.org/2000/svg'/>",
            # C165: a JSON export left these three behind; the zip carries every file.
            "projects/alg_proj_01/BRIEF.md": "# Brief\n", "charts/unused.svg": "<svg/>",
            "projects/alg_proj_01/work.py": "print(1)\n",
        }
        for rel, text in self.files.items():
            store.write_text(self.home, rel, text)
        store.save_quiz_record(self.home, quiz_record(QUIZ_ID, day(-1), chart=chart))
        store.save_quiz_record(self.home, quiz_record(OLD_QUIZ_ID, day(-19)))
        self.complete("alg_001", on=-1, last_quiz=QUIZ_ID)
        self.complete("alg_002", on=-5)
        self.save()
        self.new_home = os.path.join(self.tmp, "Laptop")
        store.init_home(self.new_home, {"daily_goal_minutes": 15}, {"name": "Ada"}, NOW)

    def export(self):
        out = transfer.export_bundle(self.home, store.load(self.home), NOW)
        return out, self.path(*out["path"].split("/"))

    def test_the_import_says_what_the_file_carries(self):
        _, path = self.export()
        report = transfer.import_bundle(self.new_home, path)
        carried = report["carried"]
        self.assertEqual((carried["quiz_records"], carried["quiz_reports"], carried["quiz_figures"],
                          carried["lesson_files"], carried["project_files"], carried["charts"],
                          carried["history_days"]), (2, 2, 1, 1, 5, 1, 1))
        self.assertIs(report["complete_at_export"], True)
        self.assertNotIn("left_out_at_export", report)

    def test_records_arrive_where_the_engine_looks_for_them(self):
        _, path = self.export()
        out = transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertEqual(out["carried"]["quiz_records"], 2)
        for rel, text in self.files.items():
            with open(os.path.join(self.new_home, *rel.split("/")), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), text, rel)
            self.assertIn(rel, out["dirty"])
        # Review and amend read the record of the concept's latest quiz.
        self.assertEqual(quizflow.review(self.new_home, QUIZ_ID), quizflow.review(self.home, QUIZ_ID))
        self.assertEqual(store.load_quiz_record(self.new_home, OLD_QUIZ_ID),
                         store.load_quiz_record(self.home, OLD_QUIZ_ID))
        self.assertEqual(store.row(store.load(self.new_home), "alg_001")["last_quiz"], QUIZ_ID)
        self.assertEqual(list(store.iter_events(self.new_home))[:-1], list(store.iter_events(self.home)))

    def test_a_failed_write_leaves_the_home_fresh_so_the_import_can_be_repeated(self):
        _, path = self.export()
        real = store.write_raw
        calls = []

        def fail_third(home, rel, data, mtime_ns=None):
            calls.append(rel)
            if len(calls) == 3:
                raise EttaError("E_WRITE_FAILED", "disk full", "free some space")
            return real(home, rel, data, mtime_ns)

        with mock.patch.object(store, "write_raw", side_effect=fail_third):
            with self.assertRaises(EttaError) as caught:
                transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertIn("run the import again", caught.exception.fix)
        self.assertEqual(store.load(self.new_home)["seq"], 0)
        out = transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertTrue(out["applied"])

    def test_an_export_that_was_not_whole_says_so_on_import(self):
        # C165: the JSON export said how many records its size limit had left out. A zip has
        # no such limit; what it can lack is a file its own folder lacked, and it says so.
        os.remove(self.path("quizzes", "2026-12", "%s.json" % QUIZ_ID))
        out, path = self.export()
        self.assertIs(out["complete"], False)
        report = transfer.import_bundle(self.new_home, path)
        self.assertIs(report["complete_at_export"], False)
        self.assertEqual(report["left_out_at_export"], out["left_out"])
        self.assertIn({"missing": transfer.MISSING_QUIZ_RECORDS, "count": 1,
                       "reason": transfer.REASON_MISSING_QUIZZES}, report["left_out_at_export"])

    def test_the_kind_of_file_is_told_by_its_first_bytes_not_its_name(self):
        # C165: a zip under any name is read; a JSON export named .zip is still not a zip.
        _, path = self.export()
        zip_named_json = shutil.copyfile(path, os.path.join(self.tmp, "etta-export.json"))
        self.assertIs(transfer.import_bundle(self.new_home, zip_named_json)["can_apply"], True)
        json_named_zip = os.path.join(self.tmp, "etta-export.zip")
        with open(json_named_zip, "w", encoding="utf-8") as handle:
            handle.write(json_export(self.state))
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, json_named_zip, apply=True, now=LATER)
        self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
        self.assertIn("not an Etta export", caught.exception.message)
        self.assertTrue(transfer.import_bundle(self.new_home, zip_named_json, apply=True, now=LATER)["applied"])

    def test_a_zip_behind_other_bytes_is_not_opened(self):
        # C165: with the JSON reader gone, every file that is not refused goes to the zip
        # reader, and Python's would find a zip that starts further into a file. The first
        # bytes decide, as they always did: a good export behind a line of text is refused.
        _, path = self.export()
        with open(path, "rb") as handle:
            whole = handle.read()
        prefixed = os.path.join(self.tmp, "prefixed.zip")
        with open(prefixed, "wb") as handle:
            handle.write(b'{"app": "Etta"}\n' + whole)
        self.assertTrue(zipfile.is_zipfile(prefixed), "the zip reader alone would have opened it")
        before = tree(self.new_home)
        for apply in (False, True):
            with self.assertRaises(EttaError) as caught:
                transfer.import_bundle(self.new_home, prefixed, apply=apply, now=LATER)
            self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
        self.assertEqual(tree(self.new_home), before)

    def test_entries_that_could_write_outside_their_place_are_refused(self):
        # C165: the JSON reader left such entries out and wrote the rest. Now none of the
        # file is read, so nothing it names is written, inside the folder or outside it.
        text = json_export(self.state, quizzes=[{"quiz_id": "../../escape"}, "not a record"],
                           files={"../outside.md": "x", "state.json": "{}", "lessons/../../x.md": "x",
                                  "lessons/a.md": 5, "lessons/ok.md": "fine", "projects/p/BRIEF.md": "x"},
                           history=[{"seq": "1"}, {"seq": 1, "date": "2026-12-01", "patch": {"concepts": {}}}])
        changed = os.path.join(self.tmp, "changed.json")
        with open(changed, "w", encoding="utf-8") as handle:
            handle.write(text)
        before = tree(self.new_home)
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, changed, apply=True, now=LATER)
        self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
        self.assertEqual(tree(self.new_home), before)
        self.assertFalse(os.path.exists(os.path.join(self.new_home, "lessons", "ok.md")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "outside.md")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "x.md")))
        self.assertEqual(store.load(self.new_home)["seq"], 0)


if __name__ == "__main__":
    unittest.main()
