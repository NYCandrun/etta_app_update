"""transfer.py: export, restoring an export into a fresh home, and the Astrolabe import."""

import hashlib
import json
import os
import sys
import unittest
from datetime import datetime, timezone
from unittest import mock

from test_surfaces_support import HomeCase, NOW, TODAY, day

from ettalib import constants as C
from ettalib import mastery, session, store, transfer
from ettalib.errors import EttaError

try:
    import sqlite3
except ImportError:
    sqlite3 = None

LATER = datetime(2026, 12, 20, 18, 30, 0, tzinfo=timezone.utc)

# The older app's schema, copied from /home/user/etta_app/src-tauri/src/db/init.rs
# (concepts in full; settings because the old app kept XP and streak there).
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
"""

# id, mastery, ease, interval, next_review, last_correct, attempts, streak
ASTROLABE_ROWS = [
    ("alg_001", 0.90, 2.6, 15, "2026-12-25", "2026-12-10", 5, 3),
    ("alg_002", 0.45, 2.1, 1, "2026-12-12", "2026-12-01", 2, 0),
    ("alg_003", 0.00, 2.5, 1, None, None, 0, 0),              # never attempted
    ("alg_004", 0.82, 2.5, 6, None, "2026-12-19", 1, 1),      # no review date stored
    ("zzz_999", 0.70, 2.5, 6, "2026-12-30", "2026-12-10", 3, 1),    # not in this curriculum
    ("old_concept", 0.70, 2.5, 6, "2026-12-30", "2026-12-10", 3, 1),
]


def file_hash(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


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
        self.assertEqual(out, {"path": "exports/etta-export-%s.json" % day(0),
                               "dirty": ["exports/etta-export-%s.json" % day(0)]})
        bundle = json.loads(self.read(*out["path"].split("/")))
        self.assertEqual(bundle["app"], "Etta")
        self.assertEqual(bundle["kind"], "skill-export")
        self.assertEqual(bundle["export_version"], 2)
        self.assertEqual(bundle["exported_at"], "2026-12-20T15:00:00Z")
        self.assertEqual(bundle["state"], self.saved_state())
        self.assertEqual(bundle["state_checksum"], store.checksum(self.state))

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

    def bundle_with(self, **changes):
        """A copy of the export with some top-level keys changed (None removes a key)."""
        with open(self.export_path, encoding="utf-8") as handle:
            bundle = json.load(handle)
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

        restored = self.saved_state(self.new_home)
        for section in ("settings", "learner", "onboarding", "concepts", "xp", "streak", "projects"):
            self.assertEqual(restored[section], original[section], section)
        self.assertEqual(restored["activity"]["seconds"], original["activity"]["seconds"])
        self.assertEqual(restored["created_at"], original["created_at"])
        self.assertEqual(restored["seq"], 1)
        self.assertEqual(restored["schema_version"], C.SCHEMA_VERSION)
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

    def test_dry_run_reports_and_writes_nothing(self):
        before = file_hash(os.path.join(self.new_home, "state.json"))
        out = transfer.import_bundle(self.new_home, self.export_path)
        self.assertEqual(out["applied"], False)
        self.assertEqual(out["can_apply"], True)
        self.assertEqual(out["exported_at"], "2026-12-20T15:00:00Z")
        self.assertEqual(out["would_import"], {
            "learner": "Ada", "concepts": 3, "attempted": 2, "placed": 1, "xp": 190,
            "streak_days": 3, "projects": 1, "study_days": 2, "onboarding_complete": True})
        self.assertEqual((out["unknown_ids"], out["unknown_count"]), ([], 0))
        self.assertNotIn("dirty", out)
        self.assertEqual(file_hash(os.path.join(self.new_home, "state.json")), before)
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

    def test_fresh_means_seq_zero_and_onboarding_not_done(self):
        used = store.load(self.new_home)
        used["learner"]["name"] = "Renamed"
        store.commit(self.new_home, used, "setting", {}, NOW)          # seq 1, onboarding still open
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, self.export_path, apply=True)
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")

    def test_a_home_past_onboarding_is_not_fresh_whatever_its_seq(self):
        placed = store.load(self.new_home)
        placed["onboarding"] = {"complete": True, "placement": None}
        with mock.patch.object(store, "load", return_value=placed):
            dry = transfer.import_bundle(self.new_home, self.export_path)
            self.assertFalse(dry["can_apply"])
            with self.assertRaises(EttaError) as caught:
                transfer.import_bundle(self.new_home, self.export_path, apply=True)
        self.assertEqual(caught.exception.code, "E_HOME_NOT_EMPTY")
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

    def test_unknown_concepts_are_left_out_and_reported(self):
        with open(self.export_path, encoding="utf-8") as handle:
            state = json.load(handle)["state"]
        state["concepts"]["gone_001"] = {"attempts": 2, "mastery": 0.9}
        state["concepts"]["alg_004"] = "not a row"
        path = self.bundle_with(state=state, state_checksum=None)
        out = transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertEqual((out["unknown_ids"], out["unknown_count"]), (["alg_004", "gone_001"], 2))
        self.assertEqual(sorted(self.saved_state(self.new_home)["concepts"]), ["alg_001", "alg_002", "alg_003"])

    def test_settings_added_since_the_export_keep_their_defaults(self):
        with open(self.export_path, encoding="utf-8") as handle:
            state = json.load(handle)["state"]
        del state["settings"]["math_style"]
        del state["xp"]["projects"]
        out = transfer.import_bundle(self.new_home, self.bundle_with(state=state, state_checksum=None),
                                     apply=True, now=LATER)
        self.assertTrue(out["applied"])
        restored = self.saved_state(self.new_home)
        self.assertEqual(restored["settings"]["math_style"], "latex")
        self.assertEqual(restored["settings"]["daily_goal_minutes"], 45)
        self.assertEqual(restored["xp"]["projects"], [])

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
            (self.bundle_with(export_version=3), "E_NEWER_SCHEMA"),
        ]
        before = file_hash(os.path.join(self.new_home, "state.json"))
        for path, code in cases:
            for apply in (False, True):
                with self.assertRaises(EttaError, msg=path) as caught:
                    transfer.import_bundle(self.new_home, path, apply=apply)
                self.assertEqual(caught.exception.code, code, path)
                self.assertTrue(caught.exception.fix)
        self.assertEqual(file_hash(os.path.join(self.new_home, "state.json")), before)

    def test_desktop_app_export_gets_a_pointed_message(self):
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, self.bundle_with(kind=None, exportVersion=1))
        self.assertIn("desktop app", caught.exception.message)

    def test_a_newer_data_format_is_refused(self):
        with open(self.export_path, encoding="utf-8") as handle:
            state = json.load(handle)["state"]
        state["schema_version"] = C.SCHEMA_VERSION + 1
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, self.bundle_with(state=state, state_checksum=None), apply=True)
        self.assertEqual(caught.exception.code, "E_NEWER_SCHEMA")

    def test_an_edited_or_damaged_export_is_refused(self):
        with open(self.export_path, encoding="utf-8") as handle:
            state = json.load(handle)["state"]
        state["xp"]["total"] = 999999
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, self.bundle_with(state=state), apply=True)
        self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
        self.assertIn("checksum", caught.exception.message)

    def test_importing_needs_an_etta_home(self):
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(os.path.join(self.tmp, "nowhere"), self.export_path)
        self.assertEqual(caught.exception.code, "E_NO_HOME")


@unittest.skipIf(sqlite3 is None, "this Python has no sqlite3 module")
class AstrolabeTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.db_path = os.path.join(self.tmp, "astrolabe.db")
        self.make_db(self.db_path, ASTROLABE_ROWS).close()

    def make_db(self, path, rows, wal=False):
        conn = sqlite3.connect(path)
        if wal:
            conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(ASTROLABE_SCHEMA)
        conn.executemany(
            "INSERT INTO concepts (id, domain, module, title, mastery_score, ease_factor, interval_days, "
            "next_review, last_correct, attempt_count, streak_correct) "
            "VALUES (?, 'algebra', 'm', 't', ?, ?, ?, ?, ?, ?, ?)", rows)
        conn.execute("INSERT INTO settings VALUES ('total_xp', '57')")
        conn.commit()
        return conn

    def run_import(self, apply=False, path=None):
        return transfer.import_astrolabe(self.home, self.state, self.cur, path or self.db_path, NOW, apply=apply)

    def test_dry_run_counts_and_writes_nothing(self):
        before_state = self.saved_state()
        before_db = file_hash(self.db_path)
        out = self.run_import()
        self.assertEqual(out["applied"], False)
        self.assertEqual(out["rows_in_database"], 6)
        self.assertEqual(out["would_import"], 3)
        self.assertEqual(out["completed"], 2)          # alg_001 and alg_004 are over the gate
        self.assertEqual(out["due_for_review"], 2)     # alg_002 is overdue, alg_004 has no date
        self.assertEqual(out["skipped_untouched"], 1)
        self.assertEqual(out["kept_existing"], 0)
        self.assertEqual(out["unknown_ids"], ["old_concept", "zzz_999"])
        self.assertEqual(out["unknown_count"], 2)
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
        self.assertEqual(sorted(self.state["concepts"]), ["alg_001", "alg_002", "alg_004"])

        row = store.row(self.state, "alg_001")
        self.assertEqual(row["mastery"], 0.90)
        self.assertEqual(row["ease"], 2.6)
        self.assertEqual(row["interval"], 15)
        self.assertEqual(row["due"], "2026-12-25")
        self.assertEqual(row["last_correct"], "2026-12-10")
        self.assertEqual(row["attempts"], 5)
        self.assertEqual(row["streak"], 3)
        self.assertEqual(row["window"], [0] + [1] * 9)
        self.assertIsNone(row["last_attempt"])
        self.assertFalse(row["seeded"])

        weak = store.row(self.state, "alg_002")
        self.assertEqual(weak["window"], [0] * 5 + [1] * 5)   # 4.5 rounds half up to 5
        self.assertEqual((weak["mastery"], weak["streak"], weak["attempts"]), (0.45, 0, 2))
        self.assertIsNone(store.row(self.state, "alg_004")["due"])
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
                                            "kept_existing": 0, "unknown_concepts": 2})
        self.assertEqual(sorted(event["patch"]["concepts"]), ["alg_001", "alg_002", "alg_004"])
        self.assertEqual(self.saved_state()["concepts"], self.state["concepts"])

    def test_old_xp_and_streak_are_not_carried(self):
        out = self.run_import(apply=True)
        self.assertEqual(self.state["xp"]["total"], 0)
        self.assertEqual(self.state["streak"]["current"], 0)
        self.assertIn("XP", out["not_carried"])

    def test_progress_made_here_is_kept(self):
        self.complete("alg_001", mastery=0.95)
        self.place("alg_002")
        self.update_row("alg_002", mistakes=[{"date": day(-1), "q": "q", "a": "a", "correct": "c",
                                              "pattern": "p", "note": None}])
        out = self.run_import(apply=True)
        self.assertEqual((out["imported"], out["kept_existing"]), (2, 1))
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
        self.make_db(empty, [ASTROLABE_ROWS[2]]).close()
        out = self.run_import(apply=True, path=empty)
        self.assertEqual(out["imported"], 0)
        self.assertFalse(self.state["onboarding"]["complete"])

    def test_changes_still_in_the_write_ahead_log_are_read(self):
        """The old app ran in WAL mode; while it is open, recent rows live in astrolabe.db-wal."""
        wal_path = os.path.join(self.tmp, "live.db")
        conn = self.make_db(wal_path, ASTROLABE_ROWS[:1], wal=True)
        try:
            conn.execute("INSERT INTO concepts (id, domain, module, title, mastery_score, attempt_count) "
                         "VALUES ('alg_010', 'algebra', 'm', 't', 0.8, 4)")
            conn.commit()
            self.assertTrue(os.path.exists(wal_path + "-wal"))
            before = file_hash(wal_path), file_hash(wal_path + "-wal")
            out = self.run_import(apply=True, path=wal_path)
            self.assertEqual(out["imported"], 2)
            self.assertEqual(store.row(self.state, "alg_010")["attempts"], 4)
            self.assertEqual((file_hash(wal_path), file_hash(wal_path + "-wal")), before)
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
            "attempt_count": "3", "streak_correct": -2})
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
        self.assertEqual((low["due"], low["last_correct"], low["streak"]), (None, None, 0))
        self.assertEqual(low["window"], [0] * 10)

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

    def test_python_without_sqlite(self):
        with mock.patch.dict(sys.modules, {"sqlite3": None}):
            with self.assertRaises(EttaError) as caught:
                self.run_import(apply=True)
        self.assertEqual(caught.exception.code, "E_NO_SQLITE")
        self.assertTrue(caught.exception.fix)
        self.assertEqual(self.state["concepts"], {})


if __name__ == "__main__":
    unittest.main()
