"""transfer.py: the export zip, and restoring JSON export files (versions 2 and 3) into a fresh home.

The export zip itself is tested in depth in test_export_zip.py. Here: the export file the
`export` command writes, and the import of the JSON exports Etta wrote before the zip, which
must still import exactly as before.
"""

import collections
import hashlib
import json
import os
import re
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
from ettalib import clock, partkeys, quizflow, session, store, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

LATER = datetime(2026, 12, 20, 18, 30, 0, tzinfo=timezone.utc)
QUIZ_ID = "q-20261219-101500-alg_001"
OLD_QUIZ_ID = "q-20261201-090000-alg_001"


# --- the version 3 export writer -----------------------------------------------------------------
# While Etta was being developed it wrote its export as one JSON file (export version 3). The
# lossless zip replaced it before the first version was published, so no published version
# ever wrote such a file; the engine still imports one, and no longer has this writer. It is
# kept here, unchanged apart from where it finds the helpers transfer.py still has, so that
# these tests have version 3 files to import. C385: the files are made at test time with the
# present engine's own helpers (transfer._compact and _digest, store.checksum), so writer and
# reader move together and these tests would not notice a change to how such a file is
# checked. tools/behavior_lock/lockkit/oldexport.py builds the same files without the engine,
# and tests/test_stored_records.py opens a folder and an export a published version wrote.

V3_LIMITS = {"bundle_max_bytes": 16 * 1024 * 1024,   # the export stayed under this size
             "history_events_max": 10000}              # history summary events it carried
V3_CHART_REF = re.compile(r"charts/[A-Za-z0-9_.-]+\.svg")


def write_json_export(home, state, now):
    """Write exports/etta-export-<local date>.json. Returns what went in and what stayed behind.

    {"path", "dirty", "bytes", "carried": {...counts}, "left_out": {...counts}, "not_carried": text,
     "pending_quiz": quiz id (only when a quiz in progress was left out)}
    The state always goes in. The records follow in order of need, while they fit in
    V3_LIMITS["bundle_max_bytes"]: the record of each concept's latest quiz (amend and briefs read it),
    lesson notes, the history summary, project feedback, the reports of those quizzes,
    older quiz records with their reports (newest first), then the charts they show.
    """
    body = _state_body(state)
    room = [V3_LIMITS["bundle_max_bytes"] - len(transfer._compact(body))
            - len(transfer._compact(store.checksum(body))) - 512]
    left = collections.Counter()
    quizzes, files = [], {}

    def fits(size, kind):
        if size > room[0]:
            left[kind] += 1
            return False
        room[0] -= size
        return True

    def add_file(rel, kind):
        text = _carried_text(home, rel)
        if text is None:
            left[kind] += 1
        elif rel not in files and fits(len(transfer._compact(rel)) + len(transfer._compact(text)) + 2, kind):
            files[rel] = text

    def add_quiz(quiz_id):
        record = _read_quiz_record(home, recorded[quiz_id])
        if record is None:
            left["quizzes"] += 1
            return False
        size = len(transfer._compact(record))
        if size > transfer.BUNDLE_FILE_MAX_BYTES:
            left["quizzes"] += 1
            return False
        if fits(size + 1, "quizzes"):
            quizzes.append(record)
            return True
        return False

    recorded = _recorded_quizzes(home)                       # {quiz_id: relpath}, newest first
    latest = set(row.get("last_quiz") for row in transfer._as_dict(state.get("concepts")).values()
                 if isinstance(row, dict))
    first = [qid for qid in recorded if qid in latest]
    # What the state names but this folder does not hold (a working copy made without
    # quizzes/ and history/): counted, so the export never claims to be whole.
    left["missing_quiz_records"] += sum(1 for qid in latest if isinstance(qid, str)
                                        and transfer._QUIZ_ID.match(qid) and qid not in recorded)
    left["missing_history_events"] += transfer._missing_own_events(home, state)
    carried_ids = [qid for qid in first if add_quiz(qid)]
    for rel in _files_under(home, "lessons", ".md"):
        add_file(rel, "lesson_notes")
    history, dropped = _history_summary(home, room)
    left["history_events"] += dropped
    for rel in _project_feedback(home):
        add_file(rel, "project_feedback")
    for qid in carried_ids:
        add_file(_report_path(recorded[qid]), "reports")
    for qid in recorded:
        if qid not in latest and add_quiz(qid):
            carried_ids.append(qid)
            add_file(_report_path(recorded[qid]), "reports")
    for rel in _chart_refs(quizzes, files):
        add_file(rel, "charts")

    records = {"quizzes": quizzes, "files": files, "history": history}
    bundle = {"app": "Etta", "kind": transfer.EXPORT_KIND, "export_version": transfer.JSON_EXPORT_VERSION,
              "exported_at": clock.iso(now), "state": body, "state_checksum": store.checksum(body),
              "records": records, "records_checksum": transfer._digest(records),
              "left_out": {key: value for key, value in sorted(left.items()) if value}}
    date = clock.today(state.get("settings"), now).isoformat()
    text = json.dumps(bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    path = store.write_text(home, "%s/etta-export-%s.json" % (transfer.EXPORTS_DIR, date), text)
    out = {"path": path, "dirty": [path], "bytes": len(text.encode("utf-8")),
           "carried": transfer._record_counts(records), "left_out": bundle["left_out"],
           "not_carried": "Files the learner added to project folders, and any quiz still in progress, "
                          "stay here; copy a project folder by hand if it is needed elsewhere."}
    pending = store.read_pending(home)
    if pending and pending.get("quiz_id"):
        out["pending_quiz"] = pending["quiz_id"]
    if left["missing_quiz_records"] or left["missing_history_events"]:
        out["warnings"] = ["This folder lacks %d quiz record(s) and %d history event(s) the record refers "
                           "to, so the export is incomplete. If this is a working copy, copy the learner's "
                           "quizzes/ and history/ folders into it and export again, or export where the "
                           "learner's whole folder is reachable." % (left["missing_quiz_records"],
                                                                      left["missing_history_events"])]
    return out


def _state_body(state):
    body = {key: value for key, value in state.items() if not key.startswith("_")}
    body.pop("checksum", None)
    return body


def _recorded_quizzes(home):
    """{quiz_id: relative path of its record}, newest first (ids start with their date and time)."""
    found = {}
    root = os.path.join(home, store.QUIZZES_DIR)
    try:
        months = os.listdir(root)
    except OSError:
        return found
    for month in months:
        try:
            names = os.listdir(os.path.join(root, month))
        except OSError:
            continue
        for name in names:
            stem = name[:-len(".json")]
            if name.endswith(".json") and transfer._QUIZ_ID.match(stem):
                found[stem] = "%s/%s/%s" % (store.QUIZZES_DIR, month, name)
    return collections.OrderedDict(sorted(found.items(), key=lambda item: item[0][2:], reverse=True))


def _read_quiz_record(home, rel):
    path = os.path.join(home, *rel.split("/"))
    try:
        if os.path.getsize(path) > transfer.BUNDLE_FILE_MAX_BYTES * 4:
            return None
        with open(path, "rb") as handle:
            record = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) and transfer._QUIZ_ID.match(str(record.get("quiz_id"))) else None


def _report_path(record_rel):
    return record_rel[:-len(".json")] + ".md"


def _carried_text(home, rel):
    """A learner-facing text file's content, or None when it is missing, too large or not UTF-8."""
    path = os.path.join(home, *rel.split("/"))
    try:
        if os.path.getsize(path) > transfer.BUNDLE_FILE_MAX_BYTES:
            return None
        with open(path, "rb") as handle:
            return handle.read().decode("utf-8")
    except (OSError, ValueError):
        return None


def _files_under(home, top, suffix):
    """Relative paths of the files under `top` with this suffix that an import would accept, sorted."""
    found = []
    for folder, dirs, names in os.walk(os.path.join(home, top)):
        dirs.sort()
        rel_folder = os.path.relpath(folder, home).replace(os.sep, "/")
        for name in sorted(names):
            rel = "%s/%s" % (rel_folder, name)
            if name.endswith(suffix) and transfer._is_carried_file(rel):
                found.append(rel)
    return found


def _project_feedback(home):
    """Project feedback files, newest first within each project (at most SUBMISSIONS_KEPT each)."""
    found = []
    root = os.path.join(home, "projects")
    try:
        projects = sorted(os.listdir(root))
    except OSError:
        return found
    for pid in projects:
        try:
            names = os.listdir(os.path.join(root, pid))
        except OSError:
            continue
        feedback = sorted((n for n in names if n.startswith("feedback-") and n.endswith(".md")),
                          key=_feedback_order, reverse=True)
        for name in feedback[:C.SUBMISSIONS_KEPT]:
            rel = "projects/%s/%s" % (pid, name)
            if transfer._is_carried_file(rel):
                found.append(rel)
    return found


def _feedback_order(name):
    """feedback-<date>.md, then feedback-<date>-<n>.md for later reviews the same day."""
    stem = name[len("feedback-"):-len(".md")]
    attempt = stem[11:]
    return (stem[:10], int(attempt) if attempt.isdigit() else 0)


def _chart_refs(quizzes, files):
    """Chart files named in the carried quiz records and notes, in order of first mention."""
    seen = []
    texts = [transfer._compact(record).decode("utf-8") for record in quizzes] + [
        text for rel, text in sorted(files.items()) if rel.endswith(".md")]
    for text in texts:
        for match in V3_CHART_REF.findall(text):
            if match not in seen:
                seen.append(match)
    return seen


def _history_summary(home, room):
    """The history as a short series for progress over time: (events oldest first, events left out).

    Only events that changed a concept's summary fields (COMPACT_ROW_FIELDS) are kept, each
    with just those fields, and numbered 1, 2, ... in order. When there are more than
    V3_LIMITS["history_events_max"], or they do not fit in the room left, the oldest are folded into one
    leading "history_summary" event marked full: the concept rows as they stood at that point.
    """
    running = {}
    kept = collections.deque()
    cut, last_cut, dropped = {}, None, 0

    def drop_front():
        event = kept.popleft()
        _apply_compact(cut, event["patch"]["concepts"])
        return event

    for event in store.iter_events(home):
        changes = _compact_changes(running, event)
        if not changes:
            continue
        kept.append({"at": event.get("at"), "date": event.get("date"), "type": event.get("type"),
                     "patch": {"concepts": changes}, "compact": True})
        if len(kept) > V3_LIMITS["history_events_max"]:
            last_cut = drop_front()
            dropped += 1

    sizes = collections.deque(len(transfer._compact(event)) + 1 for event in kept)
    summary_bound = len(transfer._compact(running)) + 200      # the folded rows can be no larger than this
    total = sum(sizes)
    while kept and total + (summary_bound if (dropped or total > room[0]) else 0) > room[0]:
        last_cut = drop_front()
        total -= sizes.popleft()
        dropped += 1
    events = list(kept)
    if dropped and last_cut is not None:
        head = {"at": last_cut.get("at"), "date": last_cut.get("date"), "type": "history_summary",
                "patch": {"concepts": cut}, "compact": True, "full": True}
        if len(transfer._compact(head)) + total <= room[0]:
            events.insert(0, head)
    for number, event in enumerate(events, 1):
        event["seq"] = number
    room[0] -= sum(len(transfer._compact(event)) + 1 for event in events)
    return events, dropped


def _compact_changes(running, event):
    """The summary rows this event changes ({cid: row or None}); also applies them to `running`."""
    rows = transfer._as_dict(transfer._as_dict(event.get("patch")).get("concepts"))
    changes = {}
    if event.get("full"):
        after = {}
        for cid, row in rows.items():
            summary = transfer._compact_row(row)
            if summary:
                after[cid] = summary
        for cid in set(running) | set(after):
            if running.get(cid) != after.get(cid):
                changes[cid] = after.get(cid)
    else:
        for cid, row in rows.items():
            summary = transfer._compact_row(row)
            if running.get(cid) != summary:
                changes[cid] = summary
    _apply_compact(running, changes)
    return changes


def _apply_compact(rows, changes):
    for cid, row in changes.items():
        if row is None:
            rows.pop(cid, None)
        else:
            rows[cid] = row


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
        self.assertEqual(out["say"], "Your whole Etta record is saved in etta-export-%s.zip (%d KB), in the "
                         "exports folder of your Etta folder." % (day(0), (out["bytes"] + 999) // 1000))
        self.assertNotIn("warnings", out)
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
        self.export_path = self.path(*write_json_export(self.home, self.state, NOW)["path"].split("/"))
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
            (self.bundle_with(export_version=transfer.JSON_EXPORT_VERSION + 1), "E_NEWER_SCHEMA"),
        ]
        before = file_hash(os.path.join(self.new_home, "state.json"))
        for path, code in cases:
            for apply in (False, True):
                with self.assertRaises(EttaError, msg=path) as caught:
                    transfer.import_bundle(self.new_home, path, apply=apply)
                self.assertEqual(caught.exception.code, code, path)
                self.assertTrue(caught.exception.fix)
        self.assertEqual(file_hash(os.path.join(self.new_home, "state.json")), before)

    def test_any_other_file_is_pointed_at_the_export_command(self):
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, self.bundle_with(kind=None, exportVersion=1))
        self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
        self.assertIn("not an Etta export", caught.exception.message)
        self.assertIn("`export`", caught.exception.fix)

    def test_a_newer_data_format_is_refused(self):
        state = self.exported()["state"]
        state["schema_version"] = C.SCHEMA_VERSION + 1
        with self.assertRaises(EttaError) as caught:
            transfer.import_bundle(self.new_home, self.bundle_with(state=state, state_checksum=None), apply=True)
        self.assertEqual(caught.exception.code, "E_NEWER_SCHEMA")

    def test_an_older_data_format_is_refused_whole(self):
        # C375: every JSON export was written by a version whose data format this engine no
        # longer reads. It is refused in the dry run and when applied, and nothing is changed.
        state = self.exported()["state"]
        state["schema_version"] = C.SCHEMA_OLDEST_READ - 1
        path = self.bundle_with(state=state, state_checksum=None)
        before = file_hash(os.path.join(self.new_home, "state.json"))
        held = sorted(os.listdir(self.new_home))
        for apply in (False, True):
            with self.assertRaises(EttaError) as caught:
                transfer.import_bundle(self.new_home, path, apply=apply)
            self.assertEqual(caught.exception.code, "E_OLDER_SCHEMA")
            self.assertIn("earlier version of Etta", caught.exception.message)
            self.assertIn("This export file", caught.exception.say)
        self.assertEqual(file_hash(os.path.join(self.new_home, "state.json")), before)
        self.assertEqual(sorted(os.listdir(self.new_home)), held)

    def test_a_state_that_holds_the_wrong_kind_of_value_is_refused(self):
        # C346: with a matching checksum these imported, and the record then failed to open.
        before = file_hash(os.path.join(self.new_home, "state.json"))
        for section, key, value in (("settings", "daily_goal_minutes", "twenty"), ("xp", "total", "a lot"),
                                    ("settings", "utc_offset_minutes", 999999)):
            state = self.exported()["state"]
            state[section][key] = value
            path = self.bundle_with(state=state, state_checksum=None)
            for apply in (False, True):
                with self.assertRaises(EttaError) as caught:
                    transfer.import_bundle(self.new_home, path, apply=apply)
                self.assertEqual(caught.exception.code, "E_BAD_IMPORT")
                self.assertIn("%s.%s" % (section, key), caught.exception.message)
        self.assertEqual(file_hash(os.path.join(self.new_home, "state.json")), before)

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
    """The records a version 3 JSON export carried, beside the state, arrive where the engine reads them."""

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
        out = write_json_export(self.home, self.state, NOW)
        return out, self.path(*out["path"].split("/"))

    def test_the_import_says_what_the_file_carries(self):
        _, path = self.export()
        report = transfer.import_bundle(self.new_home, path)
        self.assertEqual(report["records"], {"quizzes": 2, "reports": 2, "lesson_notes": 1, "project_feedback": 3,
                                             "charts": 1, "history_events": 1})
        self.assertNotIn("left_out_at_export", report)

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

    def test_a_file_that_reached_the_old_size_limit_says_so_on_import(self):
        _, full_path = self.export()
        full = os.path.getsize(full_path)
        latest = len(transfer._compact(store.load_quiz_record(self.home, QUIZ_ID)))
        body = _state_body(self.state)
        limit = (len(transfer._compact(body)) + len(transfer._compact(store.checksum(body))) + 512
                 + latest + 40)
        self.assertLess(limit, full)
        with mock.patch.dict(V3_LIMITS, bundle_max_bytes=limit):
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

    def test_a_file_holding_the_state_alone_imports(self):
        with mock.patch.dict(V3_LIMITS, bundle_max_bytes=10):
            out, path = self.export()
        self.assertEqual(out["carried"], {"quizzes": 0, "reports": 0, "lesson_notes": 0, "project_feedback": 0,
                                          "charts": 0, "history_events": 0})
        self.assertEqual(out["left_out"], {"quizzes": 2, "lesson_notes": 1, "project_feedback": 3,
                                           "history_events": 1})
        report = transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        self.assertEqual(report["imported"]["concepts"], 2)

    def test_a_history_folded_into_a_summary_at_the_front_imports_whole(self):
        for n in range(4):
            self.update_row("alg_003", attempts=n + 1, mastery=0.5 + n / 10.0)
            self.save()
        with mock.patch.dict(V3_LIMITS, history_events_max=2):
            _, path = self.export()
        with open(path, encoding="utf-8") as handle:
            history = json.load(handle)["records"]["history"]
        self.assertEqual([(e["seq"], e["type"], bool(e.get("full"))) for e in history],
                         [(1, "history_summary", True), (2, "test_setup", False), (3, "test_setup", False)])
        transfer.import_bundle(self.new_home, path, apply=True, now=LATER)
        compact = [e for e in store.iter_events(self.new_home) if e.get("compact")]
        self.assertEqual([(e["seq"], e["type"], bool(e.get("full"))) for e in compact],
                         [(1, "history_summary", True), (2, "test_setup", False), (3, "test_setup", False)])
        self.assertEqual(fold_compact(compact),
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


if __name__ == "__main__":
    unittest.main()
