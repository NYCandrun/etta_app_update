"""transfer.py: export bundles, restoring them into a fresh home, and the import from Astrolabe."""

import hashlib
import json
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from test_surfaces_support import HomeCase, NOW, TODAY, day  # noqa: E402

from ettalib import constants as C  # noqa: E402
from ettalib import mastery, quizflow, session, store, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

try:
    import sqlite3
except ImportError:
    sqlite3 = None

LATER = datetime(2026, 12, 20, 18, 30, 0, tzinfo=timezone.utc)
FACTOR = C.LEVEL_STEP // 100          # an Astrolabe level cost N * 100 XP; here N * LEVEL_STEP

# The older app's schema: concepts in full; settings, where it kept XP and the day streak;
# lesson_views, a table only that app had.
ASTROLABE_SCHEMA = """
CREATE TABLE IF NOT EXISTS concepts (
    id              TEXT PRIMARY KEY,
    domain          TEXT NOT NULL,
    module          TEXT NOT NULL,
    title           TEXT NOT NULL,
    prerequisites   TEXT NOT NULL DEFAULT '[]',
    learning_objectives TEXT NOT NULL DEFAULT '[]',
    difficulty_tier INTEGER,
    error_patterns  TEXT NOT NULL DEFAULT '[]',
    mastery_score   REAL NOT NULL DEFAULT 0.0 CHECK(mastery_score >= 0.0 AND mastery_score <= 1.0),
    ease_factor     REAL NOT NULL DEFAULT 2.5 CHECK(ease_factor >= 1.3 AND ease_factor <= 3.5),
    interval_days   INTEGER NOT NULL DEFAULT 1 CHECK(interval_days >= 1 AND interval_days <= 180),
    next_review     TEXT,
    last_correct    TEXT,
    last_latency_ms INTEGER CHECK(last_latency_ms IS NULL OR last_latency_ms >= 0),
    attempt_count   INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
    streak_correct  INTEGER NOT NULL DEFAULT 0 CHECK(streak_correct >= 0)
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lesson_views (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    concept_id      TEXT NOT NULL,
    lesson_id       TEXT NOT NULL DEFAULT '',
    viewed_at       TEXT NOT NULL
);
"""

# id, mastery, ease, interval, next_review, last_correct, answers given, streak of right answers
ASTROLABE_ROWS = [
    ("alg_001", 0.90, 2.6, 15, "2026-12-25", "2026-12-10", 25, 3),   # three quizzes' worth
    ("alg_002", 0.45, 2.1, 1, "2026-12-12", "2026-12-01", 12, 0),
    ("alg_003", 0.00, 2.5, 1, None, None, 0, 0),              # never attempted
    ("alg_004", 0.82, 2.5, 6, None, "2026-12-19", 1, 1),      # no review date stored
    ("zzz_999", 0.70, 2.5, 6, "2026-12-30", "2026-12-10", 3, 1),    # not in this curriculum
    ("old_concept", 0.70, 2.5, 6, "2026-12-30", "2026-12-10", 3, 1),
]
ASTROLABE_SETTINGS = [("total_xp", "57"), ("current_streak_days", "4"), ("longest_streak_days", "9"),
                      ("last_active_date", "2026-12-19"), ("theme", "dark")]

QUIZ_ID = "q-20261219-101500-alg_001"
OLD_QUIZ_ID = "q-20261201-090000-alg_001"


def file_hash(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def astrolabe_export(rows=ASTROLABE_ROWS, settings=ASTROLABE_SETTINGS):
    """The older app's JSON export (its export command's shape)."""
    concepts = [{"id": cid, "domain": "algebra", "module": "m", "title": "t", "prerequisites": [],
                 "learningObjectives": [], "difficultyTier": 1, "errorPatterns": [],
                 "masteryScore": score, "easeFactor": ease, "intervalDays": interval, "nextReview": due,
                 "lastCorrect": last, "lastLatencyMs": None, "attemptCount": answers, "streakCorrect": streak}
                for cid, score, ease, interval, due, last, answers, streak in rows]
    return {"exportedAt": "2026-12-19T20:00:00+00:00", "version": "1.3", "concepts": concepts,
            "settings": [{"key": key, "value": value} for key, value in settings],
            "submissions": [], "contentHistory": [], "xpEvents": [], "masterySnapshots": [],
            "quizAnswers": [], "lessonViews": []}


def quiz_record(quiz_id, date, chart=None):
    """A recorded quiz as quizflow keeps it (the fields review reads)."""
    review = [{"id": "q1", "prompt": "Solve 2x = 6.", "verdict": "correct", "your_answer": "x = 3"},
              {"id": "q2", "prompt": "Solve x + 4 = 1.", "verdict": "incorrect", "your_answer": "x = 5",
               "correct_answer": "x = -3", "feedback": "Subtract 4 from both sides.", "pattern": "sign_error"}]
    if chart:
        review[0]["figure"] = chart
    return {"quiz_id": quiz_id, "kind": "standard", "concept": "alg_001", "title": "Linear equations",
            "date": date, "score": {"correct": 1, "total": 2, "percent": 50}, "passed": False,
            "review": review}


def fold_compact(events):
    """The concept summaries a reader of compact history ends up with."""
    rows = {}
    for event in events:
        if event.get("full"):
            rows = {}
        for cid, row in event["patch"]["concepts"].items():
            if row is None:
                rows.pop(cid, None)
            else:
                rows[cid] = row
    return rows


class ExportTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.finish_onboarding()
        self.complete("alg_001")
        self.place("alg_002")
        self.state["xp"]["total"] = 130
        self.save()

    def test_export_file(self):
        out = transfer.export_bundle(self.home, self.state, NOW)
        name = "exports/etta-export-%s.json" % day(0)
        self.assertEqual((out["path"], out["dirty"]), (name, [name]))
        self.assertEqual(out["bytes"], os.path.getsize(self.path(*name.split("/"))))
        self.assertEqual(out["carried"], {"quizzes": 0, "reports": 0, "lesson_notes": 0, "project_feedback": 0,
                                          "charts": 0, "history_events": 1})
        self.assertEqual(out["left_out"], {})
        self.assertTrue(out["not_carried"])
        self.assertNotIn("pending_quiz", out)
        bundle = json.loads(self.read(*out["path"].split("/")))
        self.assertEqual(bundle["app"], "Etta")
        self.assertEqual(bundle["kind"], "skill-export")
        self.assertEqual(bundle["export_version"], transfer.EXPORT_VERSION)
        self.assertEqual(bundle["exported_at"], "2026-12-20T15:00:00Z")
        self.assertEqual(bundle["state"], self.saved_state())
        self.assertEqual(bundle["state_checksum"], store.checksum(self.state))
        (event,) = bundle["records"]["history"]
        self.assertEqual((event["seq"], event["type"], event["date"], event["compact"]), (1, "test_setup", day(0), True))
        self.assertEqual(event["patch"]["concepts"], {
            "alg_001": {"attempts": 1, "mastery": 0.9, "last_attempt": day(-3)},
            "alg_002": {"mastery": 0.85, "seeded": True}})

    def test_working_keys_are_left_out(self):
        self.state["_scratch"] = {"x": 1}
        out = transfer.export_bundle(self.home, self.state, NOW)
        text = self.read(*out["path"].split("/"))
        bundle = json.loads(text)
        self.assertFalse([key for key in bundle["state"] if key.startswith("_")])
        self.assertNotIn("checksum", bundle["state"])
        self.assertNotIn("_base", text)

    def test_export_is_named_for_the_local_date_and_changes_no_state(self):
        self.state["settings"]["utc_offset_minutes"] = -600   # 15:00 UTC is still the 20th; 05:00 UTC is the 19th
        early = datetime(2026, 12, 20, 5, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(transfer.export_bundle(self.home, self.state, early)["path"],
                         "exports/etta-export-%s.json" % day(-1))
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
        self.state["streak"] = {"current": 3, "longest": 5, "last_active": day(0)}
        self.state["activity"]["seconds"] = {day(-1): 1500, day(0): 600}
        self.state["projects"] = {"alg_proj_01": {"status": "passed", "score": 82, "date": day(-1), "attempts": 1}}
        self.save()
        self.export_path = self.path(*transfer.export_bundle(self.home, self.state, NOW)["path"].split("/"))
        self.new_home = os.path.join(self.tmp, "NewEtta")
        store.init_home(self.new_home, {"daily_goal_minutes": 15}, {"name": "Someone"}, NOW)

    def exported(self):
        with open(self.export_path, encoding="utf-8") as handle:
            return json.load(handle)

    def bundle_with(self, **changes):
        """A copy of the export with some top-level keys changed (None removes a key)."""
        bundle = self.exported()
        for key, value in changes.items():
            if value is None:
                bundle.pop(key, None)
            else:
                bundle[key] = value
        self.changed_files = getattr(self, "changed_files", 0) + 1
        path = os.path.join(self.tmp, "changed-%d.json" % self.changed_files)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(bundle, handle)
        return path

    def test_round_trip_into_a_fresh_home(self):
        original = self.saved_state()
        out = transfer.import_bundle(self.new_home, self.export_path, apply=True, now=LATER)
        self.assertTrue(out["applied"])
        self.assertEqual(out["seq"], 1)
        self.assertEqual(out["imported"]["concepts"], 3)
        self.assertIn("state.json", out["dirty"])
        self.assertIn("archive/history.jsonl", out["dirty"])
        self.assertEqual(out["removed"], [])

        restored = self.saved_state(self.new_home)
        for section in ("settings", "learner", "onboarding", "concepts", "xp", "streak", "projects"):
            self.assertEqual(restored[section], original[section], section)
        self.assertEqual(restored["activity"]["seconds"], original["activity"]["seconds"])
        self.assertEqual(restored["created_at"], original["created_at"])
        self.assertEqual(restored["seq"], 1)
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
        transfer.import_bundle(self.new_home, self.export_path, apply=True, now=LATER)
        events = list(store.iter_events(self.new_home))
        self.assertEqual([(e["type"], bool(e.get("compact"))) for e in events],
                         [("test_setup", True), ("import", False)])
        self.assertEqual(fold_compact(events[:1]),
                         {cid: transfer._compact_row(row) for cid, row in self.state["concepts"].items()})

    def test_dry_run_reports_and_writes_nothing(self):
        before = file_hash(os.path.join(self.new_home, "state.json"))
        out = transfer.import_bundle(self.new_home, self.export_path)
        self.assertEqual(out["applied"], False)
        self.assertEqual(out["can_apply"], True)
        self.assertEqual(out["exported_at"], "2026-12-20T15:00:00Z")
        self.assertEqual(out["would_import"], {
            "learner": "Ada", "concepts": 3, "attempted": 2, "placed": 1, "xp": 190,
            "streak_days": 3, "projects": 1, "study_days": 2, "onboarding_complete": True})
        self.assertEqual(out["records"]["history_events"], 1)
        self.assertEqual((out["unknown_ids"], out["unknown_count"]), ([], 0))
        self.assertNotIn("damaged_entries", out)
        self.assertNotIn("dirty", out)
        self.assertEqual(file_hash(os.path.join(self.new_home, "state.json")), before)
        self.assertEqual(len(self.events(self.new_home)), 1)
        self.assertFalse(os.path.exists(os.path.join(self.new_home, "archive")))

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
        self.assertEqual(out["seq"], 2)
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
        state = self.exported()["state"]
        state["concepts"]["gone_001"] = {"attempts": 2, "mastery": 0.9}
        state["concepts"]["alg_004"] = "not a row"
        path = self.bundle_with(state=state, state_checksum=None)
        out = transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertEqual((out["unknown_ids"], out["unknown_count"]), (["gone_001"], 1))
        self.assertTrue(out["unknown_note"])
        self.assertEqual(out["damaged_entries"], 1)
        concepts = self.saved_state(self.new_home)["concepts"]
        self.assertEqual(sorted(concepts), ["alg_001", "alg_002", "alg_003", "gone_001"])
        self.assertEqual(concepts["gone_001"], {"attempts": 2, "mastery": 0.9})

    def test_settings_added_since_the_export_keep_their_defaults(self):
        state = self.exported()["state"]
        del state["settings"]["math_style"]
        del state["xp"]["projects"]
        out = transfer.import_bundle(self.new_home, self.bundle_with(state=state, state_checksum=None),
                                     apply=True, now=LATER)
        self.assertTrue(out["applied"])
        restored = self.saved_state(self.new_home)
        self.assertEqual(restored["settings"]["math_style"], "latex")
        self.assertEqual(restored["settings"]["daily_goal_minutes"], 45)
        self.assertEqual(restored["xp"]["projects"], [])

    def test_a_bundle_from_before_records_were_carried_still_imports(self):
        path = self.bundle_with(export_version=2, records=None, records_checksum=None, left_out=None)
        out = transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertEqual(out["imported"]["concepts"], 3)
        self.assertEqual(out["records"], {"quizzes": 0, "reports": 0, "lesson_notes": 0, "project_feedback": 0,
                                          "charts": 0, "history_events": 0})
        self.assertFalse(os.path.exists(os.path.join(self.new_home, "archive")))
        self.assertEqual([e["type"] for e in store.iter_events(self.new_home)], ["init", "import"])

    def test_files_that_are_not_an_etta_skill_export(self):
        not_json = os.path.join(self.tmp, "broken.json")
        with open(not_json, "w", encoding="utf-8") as handle:
            handle.write('{"app": "Etta", "state": {')
        desktop_export = self.bundle_with(kind=None, exportVersion=1, concepts=[])
        cases = [
            (os.path.join(self.tmp, "missing.json"), "E_BAD_IMPORT"),
            (not_json, "E_BAD_IMPORT"),
            (self.bundle_with(app="Other"), "E_BAD_IMPORT"),
            (desktop_export, "E_BAD_IMPORT"),
            (self.bundle_with(state=[1, 2]), "E_BAD_IMPORT"),
            (self.bundle_with(state={"settings": {}}, state_checksum=None), "E_BAD_IMPORT"),
            (self.bundle_with(records=[1], records_checksum=None), "E_BAD_IMPORT"),
            (self.bundle_with(export_version=transfer.EXPORT_VERSION + 1), "E_NEWER_SCHEMA"),
        ]
        before = file_hash(os.path.join(self.new_home, "state.json"))
        for path, code in cases:
            for apply in (False, True):
                with self.assertRaises(EttaError, msg=path) as caught:
                    transfer.import_bundle(self.new_home, path, apply=apply)
                self.assertEqual(caught.exception.code, code, path)
                self.assertTrue(caught.exception.fix)
        self.assertEqual(file_hash(os.path.join(self.new_home, "state.json")), before)

    def test_a_desktop_app_export_is_pointed_at_its_own_import(self):
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, self.bundle_with(kind=None, exportVersion=1))
        self.assertIn("desktop app", caught.exception.message)
        self.assertIn("import-etta", caught.exception.fix)
        older = os.path.join(self.tmp, "astrolabe-export.json")
        with open(older, "w", encoding="utf-8") as handle:
            json.dump(astrolabe_export(), handle)
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, older)
        self.assertIn("import-astrolabe", caught.exception.fix)

    def test_a_newer_data_format_is_refused(self):
        state = self.exported()["state"]
        state["schema_version"] = C.SCHEMA_VERSION + 1
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, self.bundle_with(state=state, state_checksum=None), apply=True)
        self.assertEqual(caught.exception.code, "E_NEWER_SCHEMA")

    def test_an_edited_or_damaged_export_is_refused(self):
        state = self.exported()["state"]
        state["xp"]["total"] = 999999
        records = self.exported()["records"]
        records["history"][0]["patch"]["concepts"]["alg_001"]["mastery"] = 1.0
        for path in (self.bundle_with(state=state), self.bundle_with(records=records)):
            with self.assertRaises(EttaError) as caught:
                transfer.import_bundle(self.new_home, path, apply=True)
            self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
            self.assertIn("checksum", caught.exception.message)

    def test_importing_needs_an_etta_home(self):
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(os.path.join(self.tmp, "nowhere"), self.export_path)
        self.assertEqual(caught.exception.code, "E_NO_HOME")


class BundleRecordsTest(HomeCase):
    """What the learner needs to carry on elsewhere travels in the bundle, not only the state."""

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
        }
        self.left_here = {"projects/alg_proj_01/BRIEF.md": "# Brief\n", "charts/unused.svg": "<svg/>",
                          "projects/alg_proj_01/work.py": "print(1)\n"}
        for rel, text in list(self.files.items()) + list(self.left_here.items()):
            store.write_text(self.home, rel, text)
        store.save_quiz_record(self.home, quiz_record(QUIZ_ID, day(-1), chart=chart))
        store.save_quiz_record(self.home, quiz_record(OLD_QUIZ_ID, day(-19)))
        self.complete("alg_001", on=-1, last_quiz=QUIZ_ID)
        self.complete("alg_002", on=-5)
        self.save()
        self.new_home = os.path.join(self.tmp, "Laptop")
        store.init_home(self.new_home, {"daily_goal_minutes": 15}, {"name": "Ada"}, NOW)

    def export(self):
        out = transfer.export_bundle(self.home, self.state, NOW)
        return out, self.path(*out["path"].split("/"))

    def test_the_export_says_what_it_carries(self):
        store.write_pending(self.home, {"quiz_id": "q-20261220-140000-alg_002"})
        out, _ = self.export()
        self.assertEqual(out["carried"], {"quizzes": 2, "reports": 2, "lesson_notes": 1, "project_feedback": 3,
                                          "charts": 1, "history_events": 1})
        self.assertEqual(out["left_out"], {})
        self.assertEqual(out["pending_quiz"], "q-20261220-140000-alg_002")

    def test_records_arrive_where_the_engine_looks_for_them(self):
        _, path = self.export()
        out = transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertEqual(out["records"]["quizzes"], 2)
        for rel, text in self.files.items():
            with open(os.path.join(self.new_home, *rel.split("/")), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), text, rel)
            self.assertIn(rel, out["dirty"])
        for rel in self.left_here:
            self.assertFalse(os.path.exists(os.path.join(self.new_home, *rel.split("/"))), rel)
        # Review and amend read the record of the concept's latest quiz.
        self.assertEqual(quizflow.review(self.new_home, QUIZ_ID), quizflow.review(self.home, QUIZ_ID))
        self.assertEqual(store.load_quiz_record(self.new_home, OLD_QUIZ_ID),
                         store.load_quiz_record(self.home, OLD_QUIZ_ID))
        self.assertEqual(store.row(store.load(self.new_home), "alg_001")["last_quiz"], QUIZ_ID)
        compact = [e for e in store.iter_events(self.new_home) if e.get("compact")]
        self.assertEqual(fold_compact(compact),
                         {cid: transfer._compact_row(row) for cid, row in self.state["concepts"].items()})

    def test_a_failed_write_leaves_the_home_fresh_so_the_import_can_be_repeated(self):
        _, path = self.export()
        real = store.write_text
        calls = []

        def fail_third(home, rel, text):
            calls.append(rel)
            if len(calls) == 3:
                raise EttaError("E_WRITE_FAILED", "disk full", "free some space")
            return real(home, rel, text)

        with mock.patch.object(store, "write_text", side_effect=fail_third):
            with self.assertRaises(EttaError):
                transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertEqual(store.load(self.new_home)["seq"], 0)
        out = transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertTrue(out["applied"])

    def test_the_bundle_stays_under_its_size_limit_and_says_what_stayed_behind(self):
        _, full_path = self.export()
        full = os.path.getsize(full_path)
        latest = len(transfer._compact(store.load_quiz_record(self.home, QUIZ_ID)))
        body = transfer._state_body(self.state)
        limit = (len(transfer._compact(body)) + len(transfer._compact(store.checksum(body))) + 512
                 + latest + 40)
        self.assertLess(limit, full)
        with mock.patch.object(transfer, "BUNDLE_MAX_BYTES", limit):
            out, path = self.export()
        self.assertLessEqual(out["bytes"], limit)
        self.assertEqual(out["carried"]["quizzes"], 1, "the latest quiz on a concept goes first")
        self.assertGreater(sum(out["left_out"].values()), 0)
        with open(path, encoding="utf-8") as handle:
            bundle = json.load(handle)
        self.assertEqual(bundle["records"]["quizzes"][0]["quiz_id"], QUIZ_ID)
        self.assertEqual(bundle["left_out"], out["left_out"])
        report = transfer.import_bundle(self.new_home, path)
        self.assertEqual(report["left_out_at_export"], out["left_out"])

    def test_the_state_always_goes_in(self):
        with mock.patch.object(transfer, "BUNDLE_MAX_BYTES", 10):
            out, path = self.export()
        self.assertEqual(out["carried"], {"quizzes": 0, "reports": 0, "lesson_notes": 0, "project_feedback": 0,
                                          "charts": 0, "history_events": 0})
        self.assertEqual(out["left_out"], {"quizzes": 2, "lesson_notes": 1, "project_feedback": 3,
                                           "history_events": 1})
        report = transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertEqual(report["imported"]["concepts"], 2)

    def test_a_long_history_is_folded_into_a_summary_at_the_front(self):
        for n in range(4):
            self.update_row("alg_003", attempts=n + 1, mastery=0.5 + n / 10.0)
            self.save()
        with mock.patch.object(transfer, "HISTORY_EVENTS_MAX", 2):
            _, path = self.export()
        with open(path, encoding="utf-8") as handle:
            history = json.load(handle)["records"]["history"]
        self.assertEqual([(e["seq"], e["type"], bool(e.get("full"))) for e in history],
                         [(1, "history_summary", True), (2, "test_setup", False), (3, "test_setup", False)])
        self.assertEqual(fold_compact(history),
                         {cid: transfer._compact_row(row) for cid, row in self.state["concepts"].items()})

    def test_entries_that_could_write_outside_their_place_are_refused(self):
        _, path = self.export()
        with open(path, encoding="utf-8") as handle:
            bundle = json.load(handle)
        bundle["records"] = {
            "quizzes": [{"quiz_id": "../../escape"}, "not a record"],
            "files": {"../outside.md": "x", "state.json": "{}", "lessons/../../x.md": "x",
                      "lessons/a.md": 5, "lessons/ok.md": "fine", "projects/p/BRIEF.md": "x"},
            "history": [{"seq": "1"}, {"seq": 1, "date": "2026-12-01", "patch": {"concepts": {}}}],
        }
        bundle.pop("records_checksum")
        changed = os.path.join(self.tmp, "changed.json")
        with open(changed, "w", encoding="utf-8") as handle:
            json.dump(bundle, handle)
        out = transfer.import_bundle(self.new_home, changed, apply=True, now=LATER)
        self.assertEqual(out["damaged_entries"], 8)
        self.assertEqual(out["records"]["lesson_notes"], 1)
        with open(os.path.join(self.new_home, "lessons", "ok.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "fine")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "outside.md")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "x.md")))
        self.assertEqual(store.load(self.new_home)["seq"], 1)


@unittest.skipIf(sqlite3 is None, "this Python has no sqlite3 module")
class AstrolabeTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.db_path = os.path.join(self.tmp, "astrolabe.db")
        self.make_db(self.db_path, ASTROLABE_ROWS).close()

    def make_db(self, path, rows, wal=False, settings=ASTROLABE_SETTINGS):
        conn = sqlite3.connect(path)
        if wal:
            conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(ASTROLABE_SCHEMA)
        conn.executemany(
            "INSERT INTO concepts (id, domain, module, title, mastery_score, ease_factor, interval_days, "
            "next_review, last_correct, attempt_count, streak_correct) "
            "VALUES (?, 'algebra', 'm', 't', ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.executemany("INSERT INTO settings VALUES (?, ?)", settings)
        conn.commit()
        return conn

    def run_import(self, apply=False, path=None):
        return transfer.import_astrolabe(self.home, self.state, self.cur, path or self.db_path, NOW, apply=apply)

    def test_dry_run_counts_and_writes_nothing(self):
        before_state = self.saved_state()
        before_db = file_hash(self.db_path)
        out = self.run_import()
        self.assertEqual(out["applied"], False)
        self.assertEqual(out["source"], "database")
        self.assertEqual(out["rows_read"], 6)
        self.assertEqual(out["would_import"], 3)
        self.assertEqual(out["completed"], 2)          # alg_001 and alg_004 are over the gate
        self.assertEqual(out["due_for_review"], 2)     # alg_002 is overdue, alg_004 has no date
        self.assertEqual(out["skipped_untouched"], 1)
        self.assertEqual(out["kept_existing"], 0)
        self.assertEqual(out["unknown_ids"], ["old_concept", "zzz_999"])
        self.assertEqual(out["unknown_count"], 2)
        self.assertEqual(out["xp"], {"in_app": 57, "carried": 57 * FACTOR, "factor": FACTOR})
        self.assertEqual(out["streak"], {"current": 4, "longest": 9, "last_active": "2026-12-19"})
        self.assertTrue(out["summary"].startswith("Would carry progress on 3 concepts (2 completed)"))
        self.assertIn("%d XP" % (57 * FACTOR), out["summary"])
        self.assertIn("4 days", out["summary"])
        self.assertIn(out["not_carried"], out["summary"])
        self.assertNotIn("dirty", out)
        self.assertEqual(self.state["concepts"], {})
        self.assertEqual(self.saved_state(), before_state)
        self.assertEqual(file_hash(self.db_path), before_db)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["Etta", "astrolabe.db"])   # no side files left behind

    def test_apply_carries_the_schedule_columns(self):
        out = self.run_import(apply=True)
        self.assertTrue(out["applied"])
        self.assertEqual(out["imported"], 3)
        self.assertIn("state.json", out["dirty"])
        self.assertEqual(out["removed"], [])
        self.assertTrue(out["summary"].startswith("Carried progress on 3 concepts"))
        self.assertEqual(sorted(self.state["concepts"]), ["alg_001", "alg_002", "alg_004"])

        row = store.row(self.state, "alg_001")
        self.assertEqual(row["mastery"], 0.90)
        self.assertEqual(row["ease"], 2.6)
        self.assertEqual(row["interval"], 15)
        self.assertEqual(row["due"], "2026-12-25")
        self.assertEqual(row["last_correct"], "2026-12-10")
        self.assertEqual(row["attempts"], 3, "25 answers are three quizzes' worth")
        self.assertEqual(row["streak"], C.EASY_STREAK - 1, "a run of right answers is not a run of easy quizzes")
        self.assertEqual(row["window"], [0] + [1] * 9)
        self.assertIsNone(row["last_attempt"])
        self.assertFalse(row["seeded"])

        weak = store.row(self.state, "alg_002")
        self.assertEqual(weak["window"], [0] * 5 + [1] * 5)   # 4.5 rounds half up to 5
        self.assertEqual((weak["mastery"], weak["streak"], weak["attempts"]), (0.45, 0, 2))
        once = store.row(self.state, "alg_004")
        self.assertEqual((once["due"], once["attempts"], once["streak"]), (None, 1, 1))
        # Windows hold plain right/wrong answers only: no transfer evidence is invented.
        for cid in self.state["concepts"]:
            self.assertTrue(all(entry in (0, 1) for entry in store.row(self.state, cid)["window"]))
            self.assertEqual(len(store.row(self.state, cid)["window"]), transfer.SYNTHETIC_WINDOW_ROWS)

    def test_imported_concepts_read_correctly_in_the_engine(self):
        self.run_import(apply=True)
        status = {cid: session.status(self.state, self.cur, cid, TODAY) for cid in ("alg_001", "alg_002", "alg_004")}
        self.assertEqual(status["alg_001"]["status"], "completed")
        self.assertFalse(status["alg_001"]["review_due"])
        self.assertEqual(status["alg_002"]["status"], "in_progress")
        self.assertTrue(status["alg_002"]["review_due"])
        self.assertTrue(status["alg_004"]["review_due"])
        # The next quiz starts from the synthetic window: ten more right answers lift mastery.
        window = store.row(self.state, "alg_002")["window"]
        for _ in range(10):
            window = mastery.push_window(window, True, False)
        self.assertGreater(mastery.composite(window), 0.45)

    def test_apply_is_saved_as_one_import_event(self):
        self.run_import(apply=True)
        event = self.events()[-1]
        self.assertEqual(event["type"], "import")
        self.assertEqual(event["payload"], {"source": "astrolabe", "file": "astrolabe.db", "concepts": 3,
                                            "kept_existing": 0, "unknown_concepts": 2, "xp": 57 * FACTOR})
        self.assertEqual(sorted(event["patch"]["concepts"]), ["alg_001", "alg_002", "alg_004"])
        self.assertEqual(self.saved_state()["concepts"], self.state["concepts"])

    def test_xp_keeps_the_level_and_the_day_streak_comes_over(self):
        self.state["xp"]["total"] = 30
        self.save()
        out = self.run_import(apply=True)
        self.assertEqual(out["xp"]["carried"], 57 * FACTOR)
        self.assertEqual(self.state["xp"]["total"], 30 + 57 * FACTOR)
        self.assertEqual(self.state["streak"], {"current": 4, "longest": 9, "last_active": "2026-12-19"})
        self.assertEqual(self.state["imports"][-1]["xp"], 57 * FACTOR)
        self.assertEqual(self.saved_state()["xp"]["total"], 30 + 57 * FACTOR)

    def test_xp_is_carried_once_however_often_the_import_runs(self):
        self.run_import(apply=True)
        again = self.run_import(apply=True)
        self.assertEqual(again["xp"]["carried"], 0)
        self.assertTrue(again["xp"]["note"])
        self.assertEqual(self.state["xp"]["total"], 57 * FACTOR)
        self.assertEqual(again["imported"], 0, "every concept is now practised here")
        self.assertEqual(again["kept_existing"], 3)

    def test_a_newer_streak_here_is_kept(self):
        self.state["streak"] = {"current": 2, "longest": 3, "last_active": day(0)}
        self.run_import(apply=True)
        self.assertEqual(self.state["streak"], {"current": 2, "longest": 9, "last_active": day(0)})

    def test_without_xp_or_streak_settings_nothing_is_said_about_them(self):
        bare = os.path.join(self.tmp, "bare.db")
        self.make_db(bare, ASTROLABE_ROWS, settings=[]).close()
        out = self.run_import(path=bare)
        self.assertEqual(out["xp"], {"in_app": 0, "carried": 0, "factor": FACTOR})
        self.assertIsNone(out["streak"])
        self.assertNotIn("XP", out["summary"])
        self.assertNotIn("streak", out["summary"])

    def test_the_json_export_carries_the_same(self):
        export = os.path.join(self.tmp, "astrolabe-export.json")
        with open(export, "w", encoding="utf-8") as handle:
            json.dump(astrolabe_export(), handle)
        dry = self.run_import(path=export)
        from_db = self.run_import()
        self.assertEqual(dry["source"], "export")
        for key in ("rows_read", "would_import", "completed", "due_for_review", "skipped_untouched",
                    "unknown_ids", "xp", "streak"):
            self.assertEqual(dry[key], from_db[key], key)
        self.run_import(apply=True, path=export)
        rows = dict(self.state["concepts"])
        other = os.path.join(self.tmp, "Other")
        state = store.init_home(other, self.settings, self.learner, NOW)
        transfer.import_astrolabe(other, state, self.cur, self.db_path, NOW, apply=True)
        self.assertEqual(rows, state["concepts"])

    def test_progress_made_here_is_kept(self):
        self.complete("alg_001", mastery=0.95)
        self.place("alg_002")
        self.update_row("alg_002", mistakes=[{"date": day(-1), "q": "q", "a": "a", "correct": "c",
                                              "pattern": "p", "note": None}])
        out = self.run_import(apply=True)
        self.assertEqual((out["imported"], out["kept_existing"]), (2, 1))
        self.assertIn("1 concept already practised here keeps this record", out["summary"])
        self.assertEqual(store.row(self.state, "alg_001")["mastery"], 0.95)      # attempted here: untouched
        placed = store.row(self.state, "alg_002")                                # only placed here: real data wins
        self.assertEqual((placed["attempts"], placed["mastery"]), (2, 0.45))
        self.assertEqual(placed["mistakes"][0]["pattern"], "p")                  # other fields survive

    def test_onboarding_is_completed_by_an_import_of_real_progress(self):
        out = self.run_import(apply=True)
        self.assertTrue(out["onboarding_completed"])
        self.assertTrue(self.state["onboarding"]["complete"])
        self.assertTrue(self.state["onboarding"]["placement"]["skipped"])
        self.assertEqual(self.state["onboarding"]["placement"]["source"], "astrolabe-import")
        self.assertNotEqual(session.build(self.state, self.cur, TODAY)["mode"], "first_run")

    def test_existing_onboarding_is_left_alone(self):
        placement = {"date": day(-5), "correct": 4, "total": 6, "passed": [], "rung": 2, "seeded": 24,
                     "skipped": False}
        self.state["onboarding"] = {"complete": True, "placement": dict(placement)}
        out = self.run_import(apply=True)
        self.assertFalse(out["onboarding_completed"])
        self.assertEqual(self.state["onboarding"]["placement"], placement)

    def test_nothing_to_import_leaves_onboarding_open(self):
        empty = os.path.join(self.tmp, "empty.db")
        self.make_db(empty, [ASTROLABE_ROWS[2]], settings=[]).close()
        out = self.run_import(apply=True, path=empty)
        self.assertEqual(out["imported"], 0)
        self.assertFalse(self.state["onboarding"]["complete"])

    def test_changes_still_in_the_write_ahead_log_are_read(self):
        """The old app ran in WAL mode; while it is open, recent rows live in astrolabe.db-wal."""
        wal_path = os.path.join(self.tmp, "live.db")
        conn = self.make_db(wal_path, ASTROLABE_ROWS[:1], wal=True)
        try:
            conn.execute("INSERT INTO concepts (id, domain, module, title, mastery_score, attempt_count) "
                         "VALUES ('alg_010', 'algebra', 'm', 't', 0.8, 31)")
            conn.commit()
            self.assertTrue(os.path.exists(wal_path + "-wal"))
            listing = sorted(os.listdir(self.tmp))
            before = file_hash(wal_path), file_hash(wal_path + "-wal")
            out = self.run_import(apply=True, path=wal_path)
            self.assertEqual(out["imported"], 2)
            self.assertEqual(store.row(self.state, "alg_010")["attempts"], 4)
            self.assertEqual((file_hash(wal_path), file_hash(wal_path + "-wal")), before)
            self.assertEqual(sorted(os.listdir(self.tmp)), listing, "nothing written beside the database")
        finally:
            conn.close()

    def test_only_a_copy_is_opened_and_only_for_reading(self):
        with mock.patch("sqlite3.connect", wraps=sqlite3.connect) as connect:
            self.run_import(apply=True)
        (target,), options = connect.call_args
        self.assertTrue(target.startswith("file:"))
        self.assertTrue(target.endswith("?mode=ro"))
        self.assertTrue(options["uri"])
        self.assertNotIn(self.tmp, target)                       # not the learner's own file
        opened = target[len("file:"):-len("?mode=ro")]
        self.assertFalse(os.path.exists(os.path.dirname(opened)))   # and the copy is gone afterwards

    def test_values_outside_the_legal_ranges_are_clamped(self):
        fields = transfer._carried_fields({
            "id": "alg_001", "mastery_score": 1.7, "ease_factor": 9, "interval_days": 999,
            "next_review": "2026-12-25T10:00:00+00:00", "last_correct": "garbage",
            "attempt_count": "30", "streak_correct": -2})
        self.assertEqual(fields["mastery"], 1.0)
        self.assertEqual(fields["ease"], C.EASE_MAX)
        self.assertEqual(fields["interval"], C.INTERVAL_MAX)
        self.assertEqual(fields["due"], "2026-12-25")
        self.assertIsNone(fields["last_correct"])
        self.assertEqual((fields["attempts"], fields["streak"]), (3, 0))
        self.assertEqual(fields["window"], [1] * 10)
        low = transfer._carried_fields({
            "id": "alg_001", "mastery_score": None, "ease_factor": 0.2, "interval_days": 0,
            "next_review": None, "last_correct": 20261210, "attempt_count": 1, "streak_correct": None})
        self.assertEqual((low["mastery"], low["ease"], low["interval"]), (0.0, C.EASE_MIN, C.INTERVAL_MIN))
        self.assertEqual((low["due"], low["last_correct"], low["streak"], low["attempts"]), (None, None, 0, 1))
        self.assertEqual(low["window"], [0] * 10)

    def test_answers_become_quizzes(self):
        for answers, quizzes in ((1, 1), (10, 1), (11, 2), (20, 2), (95, 10)):
            fields = transfer._carried_fields({"id": "alg_001", "mastery_score": 0.5, "attempt_count": answers,
                                               "streak_correct": 40})
            self.assertEqual(fields["attempts"], quizzes, answers)
            self.assertEqual(fields["streak"], C.EASY_STREAK - 1)

    def test_files_that_are_not_an_astrolabe_database(self):
        text_file = os.path.join(self.tmp, "notes.db")
        with open(text_file, "w", encoding="utf-8") as handle:
            handle.write("this is not a database, it only has the right ending\n" * 50)
        other_db = os.path.join(self.tmp, "other.db")
        conn = sqlite3.connect(other_db)
        conn.execute("CREATE TABLE things (id TEXT)")
        conn.commit()
        conn.close()
        before = self.saved_state()
        for path in (os.path.join(self.tmp, "missing.db"), self.tmp, text_file, other_db):
            for apply in (False, True):
                with self.assertRaises(EttaError, msg=path) as caught:
                    self.run_import(apply=apply, path=path)
                self.assertEqual(caught.exception.code, "E_BAD_IMPORT", path)
                self.assertTrue(caught.exception.fix)
        self.assertEqual(self.saved_state(), before)
        self.assertEqual(self.state["concepts"], {})

    def test_the_newer_apps_data_is_pointed_at_import_etta(self):
        newer_db = os.path.join(self.tmp, "etta.db")
        conn = sqlite3.connect(newer_db)
        conn.executescript(ASTROLABE_SCHEMA.split("CREATE TABLE IF NOT EXISTS lesson_views")[0]
                           + "CREATE TABLE session_minutes (date TEXT PRIMARY KEY, minutes INTEGER NOT NULL);")
        conn.close()
        newer_export = os.path.join(self.tmp, "etta-export.json")
        with open(newer_export, "w", encoding="utf-8") as handle:
            json.dump({"app": "Etta", "exportVersion": 1, "exportedAt": "2026-12-19T10:00:00Z",
                       "concepts": [], "quizAnswers": []}, handle)
        for path in (newer_db, newer_export):
            with self.assertRaises(EttaError) as caught:
                self.run_import(apply=True, path=path)
            self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
            self.assertIn("import-etta", caught.exception.fix)
        self.assertEqual(self.state["concepts"], {})

    def test_a_database_that_does_not_say_which_app_wrote_it_is_read_as_astrolabe(self):
        bare = os.path.join(self.tmp, "bare.db")
        conn = sqlite3.connect(bare)
        conn.executescript(ASTROLABE_SCHEMA.split("CREATE TABLE IF NOT EXISTS settings")[0])
        conn.execute("INSERT INTO concepts (id, domain, module, title, mastery_score, attempt_count) "
                     "VALUES ('alg_001', 'algebra', 'm', 't', 0.9, 3)")
        conn.commit()
        conn.close()
        out = self.run_import(apply=True, path=bare)
        self.assertEqual((out["imported"], out["xp"]["in_app"], out["streak"]), (1, 0, None))

    def test_python_without_sqlite(self):
        with mock.patch.dict(sys.modules, {"sqlite3": None}):
            with self.assertRaises(EttaError) as caught:
                self.run_import(apply=True)
        self.assertEqual(caught.exception.code, "E_NO_SQLITE")
        self.assertTrue(caught.exception.fix)
        self.assertEqual(self.state["concepts"], {})


if __name__ == "__main__":
    unittest.main()
