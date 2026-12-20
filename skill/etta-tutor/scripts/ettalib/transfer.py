"""Moving a learner's progress in and out of an Etta home.

export_bundle     one JSON file holding the whole learner state: a backup the
                  learner can keep anywhere and restore into a new folder.
import_bundle     restores such a file into a FRESH home (nothing learned there
                  yet), so an import can never overwrite progress.
import_astrolabe  carries concept progress over from the older desktop app's
                  SQLite database (astrolabe.db). Only a temporary copy of the
                  database is opened, read-only.

Both imports are dry runs unless `apply` is true: they report what would
change and write nothing.
"""

import json
import math
import os
import shutil
import tempfile

from . import clock, store
from . import constants as C
from .errors import EttaError

EXPORT_VERSION = 2          # 1 was the desktop app's own export, which cannot be restored
EXPORT_KIND = "skill-export"
EXPORTS_DIR = "exports"
SYNTHETIC_WINDOW_ROWS = 10  # answers invented to stand for an imported mastery score
UNKNOWN_IDS_SHOWN = 20

# Sections of the state an export carries over. Everything else (seq, versions,
# timestamps) belongs to the home being imported into.
_SECTIONS = ("settings", "learner", "onboarding", "concepts", "xp", "streak", "activity", "projects")

_ASTROLABE_QUERY = ("SELECT id, mastery_score, ease_factor, interval_days, next_review, "
                    "last_correct, attempt_count, streak_correct FROM concepts ORDER BY id")


# --- export ----------------------------------------------------------------------------

def export_bundle(home, state, now):
    """Write exports/etta-export-<local date>.json. Returns {"path", "dirty"}."""
    body = {key: value for key, value in state.items() if not key.startswith("_")}
    body.pop("checksum", None)
    bundle = {"app": "Etta", "kind": EXPORT_KIND, "export_version": EXPORT_VERSION,
              "exported_at": clock.iso(now), "state": body,
              "state_checksum": store.checksum(body)}
    date = clock.today(state.get("settings"), now).isoformat()
    text = json.dumps(bundle, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    path = store.write_text(home, "%s/etta-export-%s.json" % (EXPORTS_DIR, date), text)
    return {"path": path, "dirty": [path]}


# --- import of an Etta export ----------------------------------------------------------

def import_bundle(home, path, apply=False, now=None, cur=None):
    """Restore an export file into this home. A dry run unless `apply` is true.

    Applying needs a fresh home (just initialised: seq 0, onboarding not done);
    otherwise E_HOME_NOT_EMPTY. Concept ids the curriculum does not know are
    left out and reported.
    """
    from . import curriculum   # only needed here; keeps export usable on its own

    now = now or clock.now()
    cur = cur or curriculum.default()
    bundle = _read_bundle(path)
    incoming = bundle["state"]
    state = store.load(home)

    rows = incoming.get("concepts") if isinstance(incoming.get("concepts"), dict) else {}
    known = {cid: row for cid, row in rows.items() if cur.has(cid) and isinstance(row, dict)}
    unknown = sorted(cid for cid in rows if cid not in known)

    fresh = int(state.get("seq") or 0) == 0 and not _as_dict(state.get("onboarding")).get("complete")
    report = {
        "applied": False,
        "can_apply": fresh,
        "exported_at": bundle.get("exported_at"),
        "would_import": _bundle_counts(incoming, known),
        "unknown_ids": unknown[:UNKNOWN_IDS_SHOWN],
        "unknown_count": len(unknown),
    }
    if not fresh:
        report["blocked"] = ("This Etta folder already holds a learner's progress, "
                             "so the export cannot be applied here.")
    if not apply:
        return report
    if not fresh:
        raise EttaError("E_HOME_NOT_EMPTY", report["blocked"],
                        "Run init on a new, empty folder and import into that. Nothing was changed.")

    for section in _SECTIONS:
        value = incoming.get(section)
        if section == "concepts":
            state["concepts"] = json.loads(json.dumps(known))
        elif isinstance(value, dict):
            # Keys this version knows keep their defaults when the export lacks them.
            merged = dict(_as_dict(state.get(section)))
            merged.update(json.loads(json.dumps(value)))
            state[section] = merged
    if clock.parse_iso(incoming.get("created_at")) is not None:
        state["created_at"] = incoming["created_at"]   # the learner's history started then, not today
    # The time between the export and this import is not study time.
    activity = state.setdefault("activity", {})
    activity["last_event_at"] = None
    activity["last_event_kind"] = None

    payload = {"source": EXPORT_KIND, "file": os.path.basename(str(path)),
               "exported_at": bundle.get("exported_at"), "concepts": len(known),
               "unknown_concepts": len(unknown)}
    saved = store.commit(home, state, "import", payload, now)
    report.update({"applied": True, "imported": report.pop("would_import"),
                   "seq": saved["seq"], "dirty": saved["dirty"]})
    report.pop("can_apply")
    return report


def _read_bundle(path):
    fix = "Use a file written by Etta's `export` command (exports/etta-export-<date>.json)."
    try:
        with open(path, "rb") as handle:
            bundle = json.loads(handle.read().decode("utf-8"))
        # Text that could not be saved again (half of a surrogate pair) means a damaged file.
        json.dumps(bundle, ensure_ascii=False).encode("utf-8")
    except OSError as exc:
        raise EttaError("E_BAD_IMPORT", "Cannot read %s: %s" % (path, exc), fix)
    except (ValueError, RecursionError):
        raise EttaError("E_BAD_IMPORT", "%s is not a JSON file, or it is damaged." % path, fix)
    if not isinstance(bundle, dict) or bundle.get("app") != "Etta":
        raise EttaError("E_BAD_IMPORT", "%s is not an Etta export." % path, fix)
    if bundle.get("kind") != EXPORT_KIND:
        raise EttaError("E_BAD_IMPORT",
                        "%s is an export from the Etta desktop app, not from this skill; "
                        "it does not hold enough to restore a learner." % path,
                        fix + " Progress from the older Astrolabe app comes in with `import-astrolabe`.")
    version = bundle.get("export_version")
    state = bundle.get("state")
    newer_data = isinstance(state, dict) and isinstance(state.get("schema_version"), int) \
        and state["schema_version"] > C.SCHEMA_VERSION
    if (isinstance(version, int) and version > EXPORT_VERSION) or newer_data:
        raise EttaError("E_NEWER_SCHEMA", "%s was written by a newer version of the skill." % path,
                        "Update the Etta tutor skill, then import again. Nothing was changed.")
    if not isinstance(state, dict) or not isinstance(state.get("concepts"), dict):
        raise EttaError("E_BAD_IMPORT", "%s holds no learner state." % path, fix)
    expected = bundle.get("state_checksum")
    if expected is not None and expected != store.checksum(state):
        raise EttaError("E_BAD_IMPORT",
                        "%s has been changed or damaged since it was exported (its checksum does not match)." % path,
                        "Use another export file, or the Etta folder's own backups. Nothing was changed.")
    return bundle


def _bundle_counts(incoming, rows):
    onboarding = _as_dict(incoming.get("onboarding"))
    return {
        "learner": _as_dict(incoming.get("learner")).get("name"),
        "concepts": len(rows),
        "attempted": sum(1 for row in rows.values() if row.get("attempts")),
        "placed": sum(1 for row in rows.values() if row.get("seeded") and not row.get("attempts")),
        "xp": _as_dict(incoming.get("xp")).get("total", 0),
        "streak_days": _as_dict(incoming.get("streak")).get("current", 0),
        "projects": len(_as_dict(incoming.get("projects"))),
        "study_days": len(_as_dict(_as_dict(incoming.get("activity")).get("seconds"))),
        "onboarding_complete": bool(onboarding.get("complete")),
    }


# --- import from the older desktop app (Astrolabe) ---------------------------------------

def import_astrolabe(home, state, cur, db_path, now, apply=False):
    """Carry concept progress over from an Astrolabe database. A dry run unless `apply`.

    A concept comes over when the curriculum knows its id, the old app recorded
    at least one attempt, and this learner has not already attempted it here.
    The old app's XP and streak are not carried: they were counted differently.
    """
    old_rows = _read_astrolabe(db_path)
    today = clock.today(state.get("settings"), now)

    incoming = {}
    unknown, untouched, kept = [], 0, []
    for old in old_rows:
        cid = old["id"]
        if not cur.has(cid):
            unknown.append(str(cid))
        elif _whole(old["attempt_count"], 0) <= 0:
            untouched += 1
        elif store.row(state, cid)["attempts"] > 0:
            kept.append(cid)   # what the learner did here is newer than the old app's record
        else:
            incoming[cid] = _carried_fields(old)

    report = {
        "applied": False,
        "rows_in_database": len(old_rows),
        "would_import": len(incoming),
        "completed": sum(1 for fields in incoming.values() if fields["mastery"] >= C.GATE),
        "due_for_review": sum(1 for fields in incoming.values()
                              if fields["due"] is None or fields["due"] <= today.isoformat()),
        "skipped_untouched": untouched,
        "kept_existing": len(kept),
        "unknown_ids": unknown[:UNKNOWN_IDS_SHOWN],
        "unknown_count": len(unknown),
        "not_carried": "XP, streak and quiz history stay in the old app.",
    }
    if not apply:
        return report

    for cid, fields in incoming.items():
        row = store.row(state, cid)
        row.update(fields)
        store.set_row(state, cid, row)
    onboarding = state.setdefault("onboarding", {})
    finished_onboarding = bool(incoming) and not onboarding.get("complete")
    if finished_onboarding:
        # Real progress replaces the placement check.
        onboarding["complete"] = True
        onboarding["placement"] = {"date": today.isoformat(), "correct": 0, "total": 0, "passed": [],
                                   "rung": 0, "seeded": 0, "skipped": True, "source": "astrolabe-import"}

    payload = {"source": "astrolabe", "file": os.path.basename(str(db_path)),
               "concepts": len(incoming), "kept_existing": len(kept), "unknown_concepts": len(unknown)}
    saved = store.commit(home, state, "import", payload, now)
    report.update({"applied": True, "imported": report.pop("would_import"),
                   "onboarding_completed": finished_onboarding,
                   "seq": saved["seq"], "dirty": saved["dirty"]})
    return report


def _carried_fields(old):
    """The row fields taken from one Astrolabe concept row, clamped to legal values."""
    mastery = min(1.0, max(0.0, _number(old["mastery_score"], 0.0)))
    # The engine recomputes mastery from the answer window at the next quiz, so
    # the imported score is also written as a window that starts it near there.
    n_correct = int(math.floor(SYNTHETIC_WINDOW_ROWS * mastery + 0.5))
    return {
        "mastery": mastery,
        "ease": min(C.EASE_MAX, max(C.EASE_MIN, _number(old["ease_factor"], C.EASE_DEFAULT))),
        "interval": min(C.INTERVAL_MAX, max(C.INTERVAL_MIN, _whole(old["interval_days"], C.INTERVAL_MIN))),
        "due": _date_text(old["next_review"]),
        "last_correct": _date_text(old["last_correct"]),
        "attempts": _whole(old["attempt_count"], 0),
        "streak": max(0, _whole(old["streak_correct"], 0)),
        "window": [0] * (SYNTHETIC_WINDOW_ROWS - n_correct) + [1] * n_correct,
    }


def _read_astrolabe(db_path):
    """Every row of the old app's `concepts` table, read from a temporary copy."""
    try:
        import sqlite3
    except ImportError:
        raise EttaError("E_NO_SQLITE", "This Python has no sqlite3 module, so the old database cannot be read.",
                        "Run the import where Python includes sqlite3 (most installs do), "
                        "or ask the learner to re-enter where they were with the placement check.")
    fix = "Point at the older app's database file, astrolabe.db. Nothing was changed."
    if not os.path.isfile(db_path):
        raise EttaError("E_BAD_IMPORT", "There is no database file at %s." % db_path, fix)

    folder = tempfile.mkdtemp(prefix="etta-import-")
    try:
        copy = os.path.join(folder, "astrolabe.db")
        shutil.copyfile(db_path, copy)
        # The old app ran SQLite in WAL mode: recent changes may still sit in the side files.
        for suffix in ("-wal", "-shm"):
            if os.path.isfile(str(db_path) + suffix):
                shutil.copyfile(str(db_path) + suffix, copy + suffix)
        try:
            conn = sqlite3.connect("file:%s?mode=ro" % _uri_path(copy), uri=True)
            try:
                conn.row_factory = sqlite3.Row
                return [dict(row) for row in conn.execute(_ASTROLABE_QUERY)]
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise EttaError("E_BAD_IMPORT", "%s is not an Astrolabe database (%s)." % (db_path, exc), fix)
    except OSError as exc:
        raise EttaError("E_BAD_IMPORT", "Cannot copy %s to read it: %s" % (db_path, exc), fix)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _uri_path(path):
    """The path as it must be written inside a sqlite "file:" URI."""
    from urllib.parse import quote
    path = os.path.abspath(path).replace(os.sep, "/")
    if not path.startswith("/"):
        path = "/" + path   # Windows: C:/... becomes /C:/...
    return quote(path)


# --- small helpers --------------------------------------------------------------------------

def _number(value, default):
    """A finite float from a database cell, or `default`."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _whole(value, default):
    return int(_number(value, default))


def _date_text(value):
    """'YYYY-MM-DD' from a date or timestamp cell; None when missing or unreadable."""
    parsed = clock.parse_date(value) if isinstance(value, str) else None
    return parsed.isoformat() if parsed else None


def _as_dict(value):
    return value if isinstance(value, dict) else {}
