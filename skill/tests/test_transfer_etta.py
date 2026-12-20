"""transfer.import_etta: standing carried over from the newer Etta desktop app, through the import map."""

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from test_surfaces_support import HomeCase, NOW, TODAY, day  # noqa: E402

from ettalib import constants as C  # noqa: E402
from ettalib import curriculum, mastery, session, store, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

try:
    import sqlite3
except ImportError:
    sqlite3 = None

# The tables of the newer app's schema.sql that an import reads.
ETTA_V1_SCHEMA = """
CREATE TABLE IF NOT EXISTS concepts (
    id                   TEXT PRIMARY KEY,
    domain               TEXT NOT NULL,
    module               TEXT NOT NULL,
    title                TEXT NOT NULL,
    prerequisites        TEXT NOT NULL DEFAULT '[]',
    learning_objectives  TEXT NOT NULL DEFAULT '[]',
    difficulty_tier      INTEGER,
    error_patterns       TEXT NOT NULL DEFAULT '[]',
    mastery_score        REAL NOT NULL DEFAULT 0.0 CHECK(mastery_score >= 0.0 AND mastery_score <= 1.0),
    ease_factor          REAL NOT NULL DEFAULT 2.5 CHECK(ease_factor >= 1.3 AND ease_factor <= 3.5),
    interval_days        INTEGER NOT NULL DEFAULT 1 CHECK(interval_days >= 1 AND interval_days <= 180),
    next_review          TEXT,
    last_correct         TEXT,
    last_latency_ms      INTEGER CHECK(last_latency_ms IS NULL OR last_latency_ms >= 0),
    attempt_count        INTEGER NOT NULL DEFAULT 0 CHECK(attempt_count >= 0),
    streak_correct       INTEGER NOT NULL DEFAULT 0 CHECK(streak_correct >= 0)
);
CREATE TABLE IF NOT EXISTS quiz_answers (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    concept_id            TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    question_id           TEXT NOT NULL,
    question_type         TEXT NOT NULL CHECK(question_type IN ('multiple_choice','fill_in_blank','free_response')),
    prompt                TEXT NOT NULL,
    user_answer           TEXT,
    is_correct            INTEGER NOT NULL DEFAULT 0,
    score                 REAL,
    is_transfer           INTEGER NOT NULL DEFAULT 0,
    error_pattern_detected TEXT,
    latency_ms            INTEGER CHECK(latency_ms IS NULL OR latency_ms >= 0),
    created_at            TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS xp_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    amount      INTEGER NOT NULL CHECK(amount >= 0 AND amount <= 100),
    source      TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS session_minutes (
    date    TEXT PRIMARY KEY,
    minutes INTEGER NOT NULL DEFAULT 0 CHECK(minutes >= 0)
);
"""

# A small map in the shipped map's shape. Its keys are the app's ids; "alg_002" is one
# that looks like a plugin id but names another concept.
MAP = {
    "e_lin": {"title": "Linear equations", "match": "same", "plugin_ids": ["alg_001"]},
    "e_low": {"title": "Solving for x", "match": "same", "plugin_ids": ["alg_001"]},
    "e_quad": {"title": "Two topics in one", "match": "same", "plugin_ids": ["alg_002", "alg_003"]},
    "e_new": {"title": "A newer topic", "match": "added", "plugin_ids": ["alg_004"]},
    "e_cov1": {"title": "Covered by one", "match": "covered", "plugin_ids": ["alg_005"]},
    "e_cov3": {"title": "A preview of three", "match": "covered", "plugin_ids": ["alg_006", "alg_007", "alg_008"]},
    "e_drop": {"title": "Left out", "match": "dropped", "plugin_ids": []},
    "alg_002": {"title": "Integer operations", "match": "same", "plugin_ids": ["alg_009"]},
    "e_placed": {"title": "Placed", "match": "same", "plugin_ids": ["alg_010"]},
    "e_gone": {"title": "Target no longer taught", "match": "same", "plugin_ids": ["zzz_404"]},
    "e_never": {"title": "Never opened", "match": "same", "plugin_ids": ["alg_011"]},
}

# id, mastery, ease, interval, next_review, last_correct, attempts (quizzes), streak
CONCEPTS = [
    ("e_lin", 0.90, 2.6, 12, "2026-12-28", "2026-12-15", 3, 2),
    ("e_low", 0.60, 2.2, 3, "2026-12-18", "2026-12-10", 2, 0),
    ("e_quad", 0.85, 2.5, 8, "2027-01-05", "2026-12-12", 2, 1),
    ("e_new", 0.50, 2.4, 1, None, None, 1, 0),
    ("e_cov1", 0.95, 2.7, 20, "2027-01-10", "2026-12-19", 4, 3),
    ("e_cov3", 0.90, 2.5, 6, "2026-12-30", "2026-12-14", 3, 2),
    ("e_drop", 0.70, 2.5, 6, "2026-12-30", "2026-12-14", 1, 0),
    ("alg_002", 0.75, 2.5, 4, "2026-12-20", "2026-12-16", 2, 1),
    ("e_placed", 0.85, 2.5, 1, None, None, 0, 0),            # the app's placement check
    ("e_gone", 0.80, 2.5, 6, "2026-12-30", "2026-12-14", 1, 1),
    ("e_never", 0.00, 2.5, 1, None, None, 0, 0),
    ("e_orphan", 0.70, 2.5, 6, "2026-12-30", "2026-12-14", 1, 0),   # not in the map at all
]


def cov1_answers():
    """25 answers on e_cov1: five early wrong ones, then twenty right (every fourth a transfer)."""
    rows = []
    for n in range(25):
        wrong = n < 5
        rows.append(("e_cov1", "q%d" % (n % 10 + 1), "free_response",
                     "Prompt %d: expand (x + 1)^2" % n, "answer %d" % n, 0 if wrong else 1,
                     1 if (not wrong and n % 4 == 0) else 0, "sign_error" if wrong else None,
                     "2026-12-%02dT1%d:00:00Z" % (10 + n // 5, n % 5)))
    return rows


ANSWERS = cov1_answers() + [
    ("e_lin", "q1", "multiple_choice", "Solve 2x = 6", "x = 3", 1, 0, None, "2026-12-15T09:00:00Z"),
    ("e_lin", "q2", "fill_in_blank", "Solve x - 1 = 4", "x = 3", 0, 0, "arithmetic_slip", "2026-12-15T09:01:00Z"),
]
XP_EVENTS = [(40, "quiz", "Quiz passed", "2026-12-15T09:05:00Z"), (25, "lesson", "Lesson", "2026-12-18T10:00:00Z"),
             (35, "quiz", "Quiz passed", "2026-12-19T11:00:00Z")]
MINUTES = [("2026-12-18", 25), ("2026-12-19", 40)]
PER_SESSION = C.NEW_PER_SESSION_DEFAULT % C.NEW_PER_SESSION_RANGE[1] + 1     # allowed, and not the default
SETTINGS = [("daily_goal_minutes", "45"), ("new_concepts_per_session", str(PER_SESSION)), ("theme", "dark"),
            ("__streak_state", json.dumps({"current_streak": 5, "longest_streak": 12, "freezes_available": 1,
                                           "last_active_date": "2026-12-19"}))]


def window_of(rows):
    return [mastery.entry(bool(row[5]), bool(row[6])) for row in rows][-C.WINDOW:]


def as_export(concepts=CONCEPTS, answers=ANSWERS, xp=XP_EVENTS, minutes=MINUTES, settings=SETTINGS):
    """The newer app's export file (export.rs): camelCase rows, settings as a map, no "__" keys."""
    return {
        "app": "Etta", "exportVersion": 1, "exportedAt": "2026-12-19T20:00:00Z",
        "concepts": [{"id": cid, "domain": "algebra", "module": "m", "title": cid, "prerequisites": [],
                      "learningObjectives": [], "difficultyTier": 1, "errorPatterns": [],
                      "masteryScore": score, "easeFactor": ease, "intervalDays": interval,
                      "nextReview": due, "lastCorrect": last, "lastLatencyMs": None,
                      "attemptCount": attempts, "streakCorrect": streak}
                     for cid, score, ease, interval, due, last, attempts, streak in concepts],
        "quizAnswers": [{"id": n, "conceptId": a[0], "questionId": a[1], "questionType": a[2], "prompt": a[3],
                         "userAnswer": a[4], "isCorrect": bool(a[5]), "score": None, "isTransfer": bool(a[6]),
                         "errorPatternDetected": a[7], "latencyMs": None, "createdAt": a[8]}
                        for n, a in enumerate(answers, 1)],
        "xpEvents": [{"id": n, "amount": e[0], "source": e[1], "description": e[2], "createdAt": e[3]}
                     for n, e in enumerate(xp, 1)],
        "masterySnapshots": [],
        "sessionMinutes": [{"date": d, "minutes": m} for d, m in minutes],
        "settings": {key: value for key, value in settings if not key.startswith("__")},
    }


class EttaCase(HomeCase):
    def setUp(self):
        super().setUp()
        self.map_path = os.path.join(self.tmp, "map.json")
        with open(self.map_path, "w", encoding="utf-8") as handle:
            json.dump(MAP, handle)
        self.export_path = os.path.join(self.tmp, "etta-export.json")
        self.write_export(as_export())

    def write_export(self, doc):
        with open(self.export_path, "w", encoding="utf-8") as handle:
            json.dump(doc, handle)

    def run_import(self, path=None, apply=False, map_path=None):
        return transfer.import_etta(self.home, self.state, self.cur, path or self.export_path, NOW,
                                    apply=apply, map_path=map_path or self.map_path)


class CreditTest(EttaCase):
    def test_dry_run_counts_and_writes_nothing(self):
        before = self.saved_state()
        out = self.run_import()
        self.assertFalse(out["applied"])
        self.assertEqual(out["source"], "export")
        self.assertEqual(out["concepts_in_app"], len(CONCEPTS))
        self.assertEqual(out["counts"], {"mapped": 7, "unmapped": 3, "partly_matched": 1, "skipped": 0,
                                         "not_started": 1})
        self.assertEqual(out["would_credit"], {"concepts": 7, "attempted": 6, "placed": 1, "completed": 3,
                                               "due_for_review": 2})
        self.assertEqual(sorted(out["unmapped_ids"]), ["e_drop", "e_gone", "e_orphan"])
        self.assertEqual(out["skipped_ids"], [])
        (partly,) = out["partly_matched"]
        self.assertEqual((partly["id"], partly["title"], partly["advice"]),
                         ("e_cov3", "A preview of three", "partly matched - test out instead"))
        self.assertEqual([p["id"] for p in partly["plugin"]], ["alg_006", "alg_007", "alg_008"])
        self.assertTrue(all(p["title"] for p in partly["plugin"]))
        self.assertIn("test out", out["summary"])
        self.assertNotIn("dirty", out)
        self.assertEqual(self.saved_state(), before)

    def test_same_added_and_single_covered_rows_carry_standing(self):
        out = self.run_import(apply=True)
        self.assertTrue(out["applied"])
        self.assertEqual(sorted(self.state["concepts"]),
                         ["alg_001", "alg_002", "alg_003", "alg_004", "alg_005", "alg_009", "alg_010"])
        quad = store.row(self.state, "alg_002")
        self.assertEqual((quad["mastery"], quad["attempts"], quad["ease"], quad["interval"], quad["due"]),
                         (0.85, 2, 2.5, 8, "2027-01-05"))
        self.assertEqual(store.row(self.state, "alg_003")["mastery"], 0.85)
        self.assertEqual(store.row(self.state, "alg_004")["mastery"], 0.50)
        # The app's id "alg_002" names another concept: it lands on alg_009, as the map says.
        self.assertEqual(store.row(self.state, "alg_009")["mastery"], 0.75)
        for cid in ("alg_006", "alg_007", "alg_008", "alg_011"):
            self.assertNotIn(cid, self.state["concepts"], cid)

    def test_several_sources_for_one_concept_the_lowest_mastery_wins(self):
        lin = mastery.composite(window_of(ANSWERS[-2:]), C.DEFAULT_PROFILE)    # e_lin: 1 of 2 right
        self.assertLess(lin, 0.60)
        self.run_import(apply=True)
        row = store.row(self.state, "alg_001")
        self.assertEqual((row["mastery"], row["attempts"], row["due"]), (lin, 3, "2026-12-28"))
        self.assertEqual(row["window"], window_of(ANSWERS[-2:]))

        concepts = [c for c in CONCEPTS if c[0] != "e_low"] + [("e_low", 0.30, 2.2, 3, "2026-12-18", None, 2, 0)]
        self.write_export(as_export(concepts=concepts))
        self.state = store.init_home(os.path.join(self.tmp, "Again"), self.settings, self.learner, NOW)
        self.home = os.path.join(self.tmp, "Again")
        self.run_import(apply=True)
        row = store.row(self.state, "alg_001")
        self.assertEqual((row["mastery"], row["attempts"], row["due"]), (0.30, 2, "2026-12-18"))
        self.assertEqual(row["window"], transfer._synthetic_window(0.30))

    def test_a_placement_does_not_beat_lower_real_evidence(self):
        concepts = [c for c in CONCEPTS if c[0] != "e_low"] + [("e_low", 0.85, 2.5, 1, None, None, 0, 0)]
        self.write_export(as_export(concepts=concepts))
        self.run_import(apply=True)
        row = store.row(self.state, "alg_001")          # e_lin answered 1 of 2 right
        self.assertFalse(row["seeded"])
        self.assertEqual(row["mastery"], mastery.composite(window_of(ANSWERS[-2:]), C.DEFAULT_PROFILE))

    def test_real_answers_become_the_window(self):
        self.run_import(apply=True)
        row = store.row(self.state, "alg_005")
        expected = window_of(cov1_answers())
        self.assertEqual(row["window"], expected)
        self.assertEqual(len(row["window"]), C.WINDOW)
        self.assertEqual(row["mastery"], mastery.composite(expected, C.DEFAULT_PROFILE))
        self.assertEqual((row["attempts"], row["streak"], row["last_attempt"]), (4, 3, "2026-12-14"))

    def test_recent_wrong_answers_come_over_as_mistakes(self):
        self.run_import(apply=True)
        mistakes = store.row(self.state, "alg_005")["mistakes"]
        self.assertEqual(len(mistakes), C.MISTAKES_KEPT)
        self.assertEqual(mistakes[0], {"date": "2026-12-10", "q": "Prompt 4: expand (x + 1)^2", "a": "answer 4",
                                       "correct": transfer.NOT_RECORDED, "pattern": "sign_error", "note": None,
                                       "transfer": False})
        self.assertEqual([m["q"][:8] for m in mistakes], ["Prompt 4", "Prompt 3", "Prompt 2", "Prompt 1", "Prompt 0"])

    def test_a_placed_concept_comes_over_placed(self):
        self.run_import(apply=True)
        row = store.row(self.state, "alg_010")
        self.assertTrue(row["seeded"])
        self.assertEqual((row["attempts"], row["mastery"]), (0, 0.85))
        self.assertEqual(row["due"], day(C.SEED_REVIEW_DAYS))
        self.assertEqual(row["last_correct"], day(0))

    def test_the_learners_own_work_here_is_never_overwritten(self):
        self.complete("alg_009", mastery=0.95)
        self.complete("alg_001", mastery=0.91)
        self.place("alg_010")
        out = self.run_import(apply=True)
        self.assertEqual(sorted(out["skipped_ids"]), ["alg_002", "e_lin", "e_low", "e_placed"])
        self.assertEqual(out["counts"]["skipped"], 4)
        self.assertEqual(out["counts"]["mapped"], 3)
        self.assertEqual(store.row(self.state, "alg_009")["mastery"], 0.95)
        self.assertEqual(store.row(self.state, "alg_001")["mastery"], 0.91)
        self.assertIn("already practised here", out["summary"])

    def test_a_concept_only_placed_here_takes_the_apps_real_answers(self):
        self.place("alg_005")
        self.update_row("alg_005", mistakes=[{"date": day(-1), "q": "q", "a": "a", "correct": "c",
                                              "pattern": "p", "note": None}])
        self.run_import(apply=True)
        row = store.row(self.state, "alg_005")
        self.assertEqual(row["attempts"], 4)
        self.assertEqual(len(row["mistakes"]), C.MISTAKES_KEPT)
        self.assertEqual(row["mistakes"][0]["date"], day(-1), "newest first, the learner's own included")

    def test_xp_streak_pace_and_study_time_come_over(self):
        self.state["activity"]["seconds"] = {"2026-12-19": 300}
        out = self.run_import(apply=True)
        self.assertEqual(out["xp"], {"in_app": 100, "carried": 100})
        self.assertEqual(self.state["xp"]["total"], 100)
        self.assertEqual(out["settings"], {
            "daily_goal_minutes": {"from": 30, "to": 45},
            "new_concepts_per_session": {"from": C.NEW_PER_SESSION_DEFAULT, "to": PER_SESSION}})
        self.assertEqual(self.state["settings"]["daily_goal_minutes"], 45)
        self.assertEqual(self.state["settings"]["new_concepts_per_session"], PER_SESSION)
        self.assertNotIn("theme", self.state["settings"])
        self.assertEqual(out["study_days"], 1)
        self.assertEqual(self.state["activity"]["seconds"], {"2026-12-18": 1500, "2026-12-19": 300})
        self.assertEqual(self.state["streak"]["last_active"], "2026-12-19")
        self.assertEqual(self.state["imports"][-1]["source"], "etta-v1")

    def test_xp_is_carried_once(self):
        self.run_import(apply=True)
        again = self.run_import(apply=True)
        self.assertEqual(again["xp"]["carried"], 0)
        self.assertTrue(again["xp"]["note"])
        self.assertEqual(self.state["xp"]["total"], 100)

    def test_settings_the_skill_does_not_offer_are_not_copied(self):
        settings = [("daily_goal_minutes", "37"), ("new_concepts_per_session", "50")]
        self.write_export(as_export(settings=settings))
        self.assertEqual(self.run_import()["settings"], {})

    def test_onboarding_is_completed_and_saved_as_one_event(self):
        out = self.run_import(apply=True)
        self.assertTrue(out["onboarding_completed"])
        self.assertEqual(self.state["onboarding"]["placement"]["source"], "etta-import")
        self.assertNotEqual(session.build(self.state, self.cur, TODAY)["mode"], "first_run")
        event = self.events()[-1]
        self.assertEqual(event["type"], "import")
        self.assertEqual(event["payload"]["source"], "etta-v1")
        self.assertEqual(event["payload"]["concepts"], 7)
        self.assertEqual(event["payload"]["xp"], 100)
        self.assertEqual(self.saved_state()["concepts"], self.state["concepts"])
        self.assertEqual(out["summary"][:len("Carried standing on 7 concepts")], "Carried standing on 7 concepts")

    def test_an_export_works_its_streak_out_from_the_days_studied(self):
        out = self.run_import()
        # Study on the 15th, 18th and 19th: a run of two ending on the 19th.
        self.assertEqual(out["streak"], {"current": 2, "longest": 2, "last_active": "2026-12-19"})


class MapTest(EttaCase):
    def test_a_missing_map_is_a_clear_error(self):
        for path in (os.path.join(self.tmp, "nowhere.json"),):
            with self.assertRaises(EttaError) as caught:
                self.run_import(map_path=path)
            self.assertEqual(caught.exception.code, "E_NO_IMPORT_MAP")
            self.assertTrue(caught.exception.fix)

    def test_a_damaged_map_is_a_clear_error(self):
        for content in ("not json", "[1, 2]", json.dumps({"e_lin": {"match": "same"}})):
            with open(self.map_path, "w", encoding="utf-8") as handle:
                handle.write(content)
            with self.assertRaises(EttaError) as caught:
                self.run_import(apply=True)
            self.assertEqual(caught.exception.code, "E_NO_IMPORT_MAP", content)
        self.assertEqual(self.state["concepts"], {})

    def test_the_map_is_read_from_the_skills_data_by_default(self):
        data = tempfile.mkdtemp(prefix="etta-data-")
        self.addCleanup(shutil.rmtree, data, ignore_errors=True)
        fake = mock.Mock(wraps=self.cur)
        fake.data_dir = os.path.join(data, "curriculum")
        fake.import_map_path = lambda: curriculum.Curriculum.import_map_path(fake)
        with self.assertRaises(EttaError) as caught:
            transfer._read_etta_map(fake)
        self.assertIn(os.path.join(data, "import", transfer.MAP_FILE), caught.exception.message)
        os.makedirs(os.path.join(data, "import"))
        with open(os.path.join(data, "import", transfer.MAP_FILE), "w", encoding="utf-8") as handle:
            json.dump(MAP, handle)
        self.assertEqual(transfer._read_etta_map(fake), MAP)

    @unittest.skipUnless(os.path.isfile(os.path.join(_paths.DATA_DIR, "import", transfer.MAP_FILE)),
                         "the shipped import map is not in the skill's data yet")
    def test_the_shipped_map_has_the_shape_the_import_reads(self):
        mapping = transfer._read_etta_map(self.cur)
        self.assertTrue(mapping)
        for app_id, entry in mapping.items():
            self.assertIn(entry["match"], ("same", "covered", "added", "dropped"), app_id)
            if entry["match"] != "dropped":
                self.assertTrue(entry["plugin_ids"], app_id)
            for pid in entry["plugin_ids"]:
                self.assertTrue(self.cur.has(pid), "%s -> %s" % (app_id, pid))


class SourcesTest(EttaCase):
    def make_db(self, path, wal=False):
        conn = sqlite3.connect(path)
        if wal:
            conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(ETTA_V1_SCHEMA)
        conn.executemany("INSERT INTO concepts (id, domain, module, title, mastery_score, ease_factor, "
                         "interval_days, next_review, last_correct, attempt_count, streak_correct) "
                         "VALUES (?, 'algebra', 'm', 't', ?, ?, ?, ?, ?, ?, ?)", CONCEPTS)
        conn.executemany("INSERT INTO quiz_answers (concept_id, question_id, question_type, prompt, user_answer, "
                         "is_correct, is_transfer, error_pattern_detected, created_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", ANSWERS)
        conn.executemany("INSERT INTO xp_events (amount, source, description, created_at) VALUES (?, ?, ?, ?)",
                         XP_EVENTS)
        conn.executemany("INSERT INTO session_minutes VALUES (?, ?)", MINUTES)
        conn.executemany("INSERT INTO settings VALUES (?, ?)", SETTINGS)
        conn.commit()
        return conn

    @unittest.skipIf(sqlite3 is None, "this Python has no sqlite3 module")
    def test_the_database_and_the_export_carry_the_same_standing(self):
        db = os.path.join(self.tmp, "etta.db")
        self.make_db(db).close()
        from_db = self.run_import(path=db)
        from_export = self.run_import()
        self.assertEqual(from_db["source"], "database")
        for key in ("counts", "would_credit", "partly_matched", "unmapped_ids", "xp", "settings", "study_days"):
            self.assertEqual(from_db[key], from_export[key], key)
        # The database keeps the app's own streak record; an export leaves it out.
        self.assertEqual(from_db["streak"], {"current": 5, "longest": 12, "last_active": "2026-12-19"})
        self.run_import(path=db, apply=True)
        other = os.path.join(self.tmp, "Other")
        state = store.init_home(other, self.settings, self.learner, NOW)
        transfer.import_etta(other, state, self.cur, self.export_path, NOW, apply=True, map_path=self.map_path)
        self.assertEqual(state["concepts"], self.state["concepts"])

    @unittest.skipIf(sqlite3 is None, "this Python has no sqlite3 module")
    def test_a_live_database_is_read_with_its_write_ahead_log_and_left_as_it_was(self):
        db = os.path.join(self.tmp, "live.db")
        conn = self.make_db(db, wal=True)
        try:
            conn.execute("UPDATE concepts SET attempt_count = 6 WHERE id = 'e_new'")
            conn.commit()
            self.assertTrue(os.path.exists(db + "-wal"))
            listing = sorted(os.listdir(self.tmp))
            before = [open(p, "rb").read() for p in (db, db + "-wal")]
            temp_before = set(os.listdir(tempfile.gettempdir()))
            self.run_import(path=db, apply=True)
            self.assertEqual(store.row(self.state, "alg_004")["attempts"], 6)
            self.assertEqual([open(p, "rb").read() for p in (db, db + "-wal")], before)
            self.assertEqual(sorted(os.listdir(self.tmp)), listing, "nothing written beside the database")
            self.assertFalse([name for name in set(os.listdir(tempfile.gettempdir())) - temp_before
                              if name.startswith("etta-import-")], "the private copy is removed")
        finally:
            conn.close()

    @unittest.skipIf(sqlite3 is None, "this Python has no sqlite3 module")
    def test_a_database_missing_optional_tables_still_imports(self):
        db = os.path.join(self.tmp, "partial.db")
        conn = sqlite3.connect(db)
        conn.executescript(ETTA_V1_SCHEMA.split("CREATE TABLE IF NOT EXISTS settings")[0]
                           + "CREATE TABLE session_minutes (date TEXT PRIMARY KEY, minutes INTEGER);")
        conn.executemany("INSERT INTO concepts (id, domain, module, title, mastery_score, ease_factor, "
                         "interval_days, next_review, last_correct, attempt_count, streak_correct) "
                         "VALUES (?, 'algebra', 'm', 't', ?, ?, ?, ?, ?, ?, ?)", CONCEPTS)
        conn.commit()
        conn.close()
        out = self.run_import(path=db)
        self.assertEqual(out["would_credit"]["concepts"], 7)
        self.assertEqual((out["xp"]["in_app"], out["streak"], out["settings"]), (0, None, {}))

    @unittest.skipIf(sqlite3 is None, "this Python has no sqlite3 module")
    def test_the_older_apps_data_is_pointed_at_import_astrolabe(self):
        db = os.path.join(self.tmp, "astrolabe.db")
        conn = sqlite3.connect(db)
        conn.executescript(ETTA_V1_SCHEMA.split("CREATE TABLE IF NOT EXISTS quiz_answers")[0]
                           + "CREATE TABLE lesson_views (id INTEGER PRIMARY KEY, concept_id TEXT, "
                             "lesson_id TEXT, viewed_at TEXT);")
        conn.close()
        older_export = os.path.join(self.tmp, "astrolabe-export.json")
        with open(older_export, "w", encoding="utf-8") as handle:
            json.dump({"exportedAt": "2026-12-19T10:00:00Z", "version": "1.3", "concepts": []}, handle)
        for path in (db, older_export):
            with self.assertRaises(EttaError) as caught:
                self.run_import(path=path, apply=True)
            self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
            self.assertIn("import-astrolabe", caught.exception.fix)
        self.assertEqual(self.state["concepts"], {})

    def test_files_that_are_not_the_apps_data(self):
        skill_export = os.path.join(self.tmp, "skill.json")
        with open(skill_export, "w", encoding="utf-8") as handle:
            json.dump({"app": "Etta", "kind": "skill-export", "export_version": 3, "state": {}}, handle)
        broken = os.path.join(self.tmp, "broken.json")
        with open(broken, "w", encoding="utf-8") as handle:
            handle.write("{")
        for path in (os.path.join(self.tmp, "missing.db"), broken, skill_export):
            with self.assertRaises(EttaError) as caught:
                self.run_import(path=path, apply=True)
            self.assertEqual(caught.exception.code, "E_BAD_IMPORT", path)
            self.assertTrue(caught.exception.fix)
        self.assertEqual(self.state["concepts"], {})


if __name__ == "__main__":
    unittest.main()
