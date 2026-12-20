"""Moving a learner's progress in and out of an Etta home.

export_bundle     one JSON file a learner can take to another device and carry on from:
                  the whole state plus the records that quiz review, amend, "teach me
                  again" and the dashboard's progress-over-time read (quiz records and
                  reports, lesson notes, project feedback, a summary of the history, the
                  charts they show), kept under a size bound.
import_bundle     restores such a file into a FRESH home (nothing learned there yet), so an
                  import can never overwrite progress. Bundles written before the records
                  were added (the state alone) still import.
import_astrolabe  carries progress over from the older desktop app (Astrolabe): its SQLite
                  database (astrolabe.db) or its JSON export.
import_etta       carries progress over from the newer desktop app (Etta): its SQLite
                  database or its JSON export, through data/import/etta_v1_map.json. That
                  app's concept ids name different topics from this curriculum's, even when
                  they look alike, so nothing is matched by id.

A desktop app's database is never opened in place: it is copied, with its -wal and -shm
companions so that changes not yet folded into the main file are seen, into a temporary
folder, opened read-only there, and the copy is deleted afterwards.

Every import is a dry run unless `apply` is true: it reports what would change and writes
nothing.
"""

import collections
import copy
import hashlib
import json
import math
import os
import re
import shutil
import tempfile

from . import clock, mastery, store
from . import constants as C
from .errors import EttaError

EXPORT_VERSION = 3          # 1 was the desktop app's own export; 2 carried the state alone
EXPORT_KIND = "skill-export"
EXPORTS_DIR = "exports"
BUNDLE_MAX_BYTES = 16 * 1024 * 1024        # an export stays under this; the state always goes in
BUNDLE_FILE_MAX_BYTES = 512 * 1024         # one note, report, record or chart larger than this stays behind
READ_MAX_BYTES = 64 * 1024 * 1024          # a JSON file to import may be at most this large
HISTORY_EVENTS_MAX = 10000                 # history summary events carried in an export
# What the history summary keeps of each concept row: enough to redraw progress over time.
COMPACT_ROW_FIELDS = ("mastery", "attempts", "seeded", "last_attempt", "completed_on")
SYNTHETIC_WINDOW_ROWS = 10  # answers invented to stand for an imported mastery score
UNKNOWN_IDS_SHOWN = 20
IMPORTS_KEPT = 20           # state["imports"]: one entry per applied import, newest last
ASTROLABE_ANSWERS_PER_QUIZ = 10   # the older app counted answers; an attempt here is one quiz
ASTROLABE_LEVEL_STEP = 100        # the older app's level N cost N * 100 XP
MAP_FILE = "etta_v1_map.json"
MISTAKE_Q_MAX_CHARS = 300
MISTAKE_A_MAX_CHARS = 160
NOT_RECORDED = "(not kept by the desktop app)"
PARTLY_MATCHED = "partly matched - test out instead"

ASTROLABE = "astrolabe"
ETTA_V1 = "etta-v1"
APP_NAMES = {ASTROLABE: "Astrolabe (the older desktop app)", ETTA_V1: "the Etta desktop app"}

# Top-level parts of an exported state that belong to the home it is imported into.
_HOME_OWN = ("schema_version", "skill_version", "curriculum", "created_at", "updated_at", "seq", "checksum")

_QUIZ_ID = re.compile(r"^q-\d{8}-\d{6}-[A-Za-z0-9_-]+$")
_SAFE = r"[A-Za-z0-9_.-]+"
_CARRIED_FILE = re.compile(r"^(lessons/(%s/)*%s\.md|quizzes/\d{4}-\d{2}/q-[A-Za-z0-9_-]+\.md"
                           r"|projects/%s/feedback-%s\.md|charts/%s\.svg)$" % (_SAFE, _SAFE, _SAFE, _SAFE, _SAFE))
_CHART_REF = re.compile(r"charts/[A-Za-z0-9_.-]+\.svg")
_SQLITE_MAGIC = b"SQLite format 3\x00"

_ASTROLABE_COLUMNS = ("id", "mastery_score", "ease_factor", "interval_days", "next_review",
                      "last_correct", "attempt_count", "streak_correct")
_CAMEL = {"masteryScore": "mastery_score", "easeFactor": "ease_factor", "intervalDays": "interval_days",
          "nextReview": "next_review", "lastCorrect": "last_correct", "attemptCount": "attempt_count",
          "streakCorrect": "streak_correct"}


# --- export ------------------------------------------------------------------------------

def export_bundle(home, state, now):
    """Write exports/etta-export-<local date>.json. Returns what went in and what stayed behind.

    {"path", "dirty", "bytes", "carried": {...counts}, "left_out": {...counts}, "not_carried": text,
     "pending_quiz": quiz id (only when a quiz in progress was left out)}
    The state always goes in. The records follow in order of need, while they fit in
    BUNDLE_MAX_BYTES: the record of each concept's latest quiz (amend and briefs read it),
    lesson notes, the history summary, project feedback, the reports of those quizzes,
    older quiz records with their reports (newest first), then the charts they show.
    """
    body = _state_body(state)
    room = [BUNDLE_MAX_BYTES - len(_compact(body)) - len(_compact(store.checksum(body))) - 512]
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
        elif rel not in files and fits(len(_compact(rel)) + len(_compact(text)) + 2, kind):
            files[rel] = text

    def add_quiz(quiz_id):
        record = _read_quiz_record(home, recorded[quiz_id])
        if record is None:
            left["quizzes"] += 1
            return False
        size = len(_compact(record))
        if size > BUNDLE_FILE_MAX_BYTES:
            left["quizzes"] += 1
            return False
        if fits(size + 1, "quizzes"):
            quizzes.append(record)
            return True
        return False

    recorded = _recorded_quizzes(home)                       # {quiz_id: relpath}, newest first
    latest = set(row.get("last_quiz") for row in _as_dict(state.get("concepts")).values()
                 if isinstance(row, dict))
    first = [qid for qid in recorded if qid in latest]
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
    bundle = {"app": "Etta", "kind": EXPORT_KIND, "export_version": EXPORT_VERSION,
              "exported_at": clock.iso(now), "state": body, "state_checksum": store.checksum(body),
              "records": records, "records_checksum": _digest(records),
              "left_out": {key: value for key, value in sorted(left.items()) if value}}
    date = clock.today(state.get("settings"), now).isoformat()
    text = json.dumps(bundle, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    path = store.write_text(home, "%s/etta-export-%s.json" % (EXPORTS_DIR, date), text)
    out = {"path": path, "dirty": [path], "bytes": len(text.encode("utf-8")),
           "carried": _record_counts(records), "left_out": bundle["left_out"],
           "not_carried": "Files the learner added to project folders, and any quiz still in progress, "
                          "stay here; copy a project folder by hand if it is needed elsewhere."}
    pending = store.read_pending(home)
    if pending and pending.get("quiz_id"):
        out["pending_quiz"] = pending["quiz_id"]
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
            if name.endswith(".json") and _QUIZ_ID.match(stem):
                found[stem] = "%s/%s/%s" % (store.QUIZZES_DIR, month, name)
    return collections.OrderedDict(sorted(found.items(), key=lambda item: item[0][2:], reverse=True))


def _read_quiz_record(home, rel):
    path = os.path.join(home, *rel.split("/"))
    try:
        if os.path.getsize(path) > BUNDLE_FILE_MAX_BYTES * 4:
            return None
        with open(path, "rb") as handle:
            record = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) and _QUIZ_ID.match(str(record.get("quiz_id"))) else None


def _report_path(record_rel):
    return record_rel[:-len(".json")] + ".md"


def _carried_text(home, rel):
    """A learner-facing text file's content, or None when it is missing, too large or not UTF-8."""
    path = os.path.join(home, *rel.split("/"))
    try:
        if os.path.getsize(path) > BUNDLE_FILE_MAX_BYTES:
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
            if name.endswith(suffix) and _is_carried_file(rel):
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
            if _is_carried_file(rel):
                found.append(rel)
    return found


def _is_carried_file(rel):
    """True for a relative path an export may carry: a lesson note, quiz report, project
    feedback or chart, with no hidden, "." or ".." part."""
    return (isinstance(rel, str) and bool(_CARRIED_FILE.match(rel))
            and not any(part.startswith(".") for part in rel.split("/")))


def _feedback_order(name):
    """feedback-<date>.md, then feedback-<date>-<n>.md for later reviews the same day."""
    stem = name[len("feedback-"):-len(".md")]
    attempt = stem[11:]
    return (stem[:10], int(attempt) if attempt.isdigit() else 0)


def _chart_refs(quizzes, files):
    """Chart files named in the carried quiz records and notes, in order of first mention."""
    seen = []
    texts = [_compact(record).decode("utf-8") for record in quizzes] + [
        text for rel, text in sorted(files.items()) if rel.endswith(".md")]
    for text in texts:
        for match in _CHART_REF.findall(text):
            if match not in seen:
                seen.append(match)
    return seen


def _history_summary(home, room):
    """The history as a short series for progress over time: (events oldest first, events left out).

    Only events that changed a concept's summary fields (COMPACT_ROW_FIELDS) are kept, each
    with just those fields, and numbered 1, 2, ... in order. When there are more than
    HISTORY_EVENTS_MAX, or they do not fit in the room left, the oldest are folded into one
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
        if len(kept) > HISTORY_EVENTS_MAX:
            last_cut = drop_front()
            dropped += 1

    sizes = collections.deque(len(_compact(event)) + 1 for event in kept)
    summary_bound = len(_compact(running)) + 200      # the folded rows can be no larger than this
    total = sum(sizes)
    while kept and total + (summary_bound if (dropped or total > room[0]) else 0) > room[0]:
        last_cut = drop_front()
        total -= sizes.popleft()
        dropped += 1
    events = list(kept)
    if dropped and last_cut is not None:
        head = {"at": last_cut.get("at"), "date": last_cut.get("date"), "type": "history_summary",
                "patch": {"concepts": cut}, "compact": True, "full": True}
        if len(_compact(head)) + total <= room[0]:
            events.insert(0, head)
    for number, event in enumerate(events, 1):
        event["seq"] = number
    room[0] -= sum(len(_compact(event)) + 1 for event in events)
    return events, dropped


def _compact_row(row):
    if not isinstance(row, dict):
        return None
    out = {}
    for key in COMPACT_ROW_FIELDS:
        value = row.get(key)
        if value is None or value == store.ROW_DEFAULTS.get(key):
            continue
        out[key] = value
    return out or None


def _compact_changes(running, event):
    """The summary rows this event changes ({cid: row or None}); also applies them to `running`."""
    rows = _as_dict(_as_dict(event.get("patch")).get("concepts"))
    changes = {}
    if event.get("full"):
        after = {}
        for cid, row in rows.items():
            summary = _compact_row(row)
            if summary:
                after[cid] = summary
        for cid in set(running) | set(after):
            if running.get(cid) != after.get(cid):
                changes[cid] = after.get(cid)
    else:
        for cid, row in rows.items():
            summary = _compact_row(row)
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


def _record_counts(records):
    files = records.get("files") or {}
    return {"quizzes": len(records.get("quizzes") or []),
            "reports": sum(1 for rel in files if rel.startswith("quizzes/")),
            "lesson_notes": sum(1 for rel in files if rel.startswith("lessons/")),
            "project_feedback": sum(1 for rel in files if rel.startswith("projects/")),
            "charts": sum(1 for rel in files if rel.startswith("charts/")),
            "history_events": len(records.get("history") or [])}


# --- import of an Etta export ----------------------------------------------------------------

def import_bundle(home, path, apply=False, now=None, cur=None):
    """Restore an export file into this home. A dry run unless `apply` is true.

    Applying needs a fresh home: nothing learned there yet (onboarding not done, no concept
    rows, no XP, no projects); otherwise E_HOME_NOT_EMPTY. Concept rows the curriculum does
    not know are kept (a newer skill may know them) and listed. The records that came with
    the bundle (quiz records and reports, lesson notes, project feedback, charts) are written
    to their usual places, and the history summary to archive/history.jsonl.
    """
    from . import curriculum   # only needed here; keeps export usable on its own

    now = now or clock.now()
    cur = cur or curriculum.default()
    bundle = _read_bundle(path)
    incoming = bundle["state"]
    state = store.load(home)

    rows = _as_dict(incoming.get("concepts"))
    kept_rows = {cid: row for cid, row in rows.items() if isinstance(row, dict)}
    unknown = sorted(cid for cid in kept_rows if not cur.has(cid))
    malformed = sorted(cid for cid in rows if cid not in kept_rows)
    records, rejected = _bundle_records(bundle)

    fresh = _is_fresh(state)
    report = {
        "applied": False,
        "can_apply": fresh,
        "exported_at": bundle.get("exported_at"),
        "would_import": _bundle_counts(incoming, kept_rows),
        "records": _record_counts(records),
        "unknown_ids": unknown[:UNKNOWN_IDS_SHOWN],
        "unknown_count": len(unknown),
    }
    if unknown:
        report["unknown_note"] = ("Rows for concepts this version of the curriculum does not have are "
                                  "kept unused; a newer version of the skill will use them.")
    if malformed or rejected:
        report["damaged_entries"] = len(malformed) + rejected
    if bundle.get("left_out"):
        report["left_out_at_export"] = bundle["left_out"]
    if not fresh:
        report["blocked"] = ("This Etta folder already holds a learner's progress, "
                             "so the export cannot be applied here.")
    if not apply:
        return report
    if not fresh:
        raise EttaError("E_HOME_NOT_EMPTY", report["blocked"],
                        "Run init on a new, empty folder and import into that. Nothing was changed.")

    # The records go first: if writing them fails, the home is still fresh and the
    # import can simply be repeated.
    dirty = _write_records(home, records)

    for section, value in incoming.items():
        if section.startswith("_") or section in _HOME_OWN:
            continue
        if section == "concepts":
            state["concepts"] = copy.deepcopy(kept_rows)
        elif isinstance(value, dict) and isinstance(state.get(section), dict):
            # Keys this version knows keep their defaults when the export lacks them.
            merged = dict(state[section])
            merged.update(copy.deepcopy(value))
            state[section] = merged
        else:
            state[section] = copy.deepcopy(value)
    if clock.parse_iso(incoming.get("created_at")) is not None:
        state["created_at"] = incoming["created_at"]   # the learner's history started then, not today
    # The time between the export and this import is not study time.
    activity = state.setdefault("activity", {})
    activity["last_event_at"] = None
    activity["last_event_kind"] = None
    today = clock.today(state.get("settings"), now)
    _note_import(state, EXPORT_KIND, today, path, len(kept_rows), 0)

    payload = {"source": EXPORT_KIND, "file": os.path.basename(str(path)),
               "exported_at": bundle.get("exported_at"), "concepts": len(kept_rows),
               "unknown_concepts": len(unknown), "records": report["records"]}
    saved = store.commit(home, state, "import", payload, now)
    report.update({"applied": True, "imported": report.pop("would_import"),
                   "seq": saved["seq"], "dirty": dirty + [p for p in saved["dirty"] if p not in dirty],
                   "removed": saved["removed"]})
    report.pop("can_apply")
    return report


def _is_fresh(state):
    """Nothing has been learned in this home yet, so restoring a bundle loses nothing."""
    return (not _as_dict(state.get("onboarding")).get("complete")
            and not _as_dict(state.get("concepts"))
            and not int(_as_dict(state.get("xp")).get("total") or 0)
            and not _as_dict(state.get("projects"))
            and not state.get("badges") and not state.get("milestones"))


def _read_bundle(path):
    fix = "Use a file written by Etta's `export` command (exports/etta-export-<date>.json)."
    bundle = _read_json_file(path, fix)
    app = _json_app(bundle)
    if app in (ASTROLABE, ETTA_V1):
        raise EttaError("E_BAD_IMPORT",
                        "%s is an export from %s, not from this skill; it does not hold enough to "
                        "restore a learner here." % (path, APP_NAMES[app]),
                        "Bring that progress in with `%s %s` instead. Nothing was changed."
                        % ("import-astrolabe" if app == ASTROLABE else "import-etta", path))
    if app != EXPORT_KIND or bundle.get("app") != "Etta":
        raise EttaError("E_BAD_IMPORT", "%s is not an Etta export." % path, fix)
    version = bundle.get("export_version")
    state = bundle.get("state")
    newer_data = isinstance(state, dict) and isinstance(state.get("schema_version"), int) \
        and state["schema_version"] > C.SCHEMA_VERSION
    if (isinstance(version, int) and version > EXPORT_VERSION) or newer_data:
        raise EttaError("E_NEWER_SCHEMA", "%s was written by a newer version of the skill." % path,
                        "Update the Etta tutor skill, then import again. Nothing was changed.")
    if not isinstance(state, dict) or not isinstance(state.get("concepts"), dict):
        raise EttaError("E_BAD_IMPORT", "%s holds no learner state." % path, fix)
    damaged = EttaError("E_BAD_IMPORT",
                        "%s has been changed or damaged since it was exported (its checksum does not match)." % path,
                        "Use another export file, or the Etta folder's own backups. Nothing was changed.")
    expected = bundle.get("state_checksum")
    if expected is not None and expected != store.checksum(state):
        raise damaged
    records = bundle.get("records")
    if records is not None:
        if not isinstance(records, dict):
            raise damaged
        expected = bundle.get("records_checksum")
        if expected is not None and expected != _digest(records):
            raise damaged
    return bundle


def _bundle_records(bundle):
    """The bundle's records that are safe to write: ({"quizzes","files","history"}, entries rejected)."""
    records = _as_dict(bundle.get("records"))
    rejected = 0
    quizzes = []
    for record in records.get("quizzes") or []:
        if isinstance(record, dict) and _QUIZ_ID.match(str(record.get("quiz_id"))):
            quizzes.append(record)
        else:
            rejected += 1
    files = {}
    for rel, text in sorted(_as_dict(records.get("files")).items()):
        if _is_carried_file(rel) and isinstance(text, str) and len(text) <= BUNDLE_FILE_MAX_BYTES:
            files[rel] = text
        else:
            rejected += 1
    history = []
    for event in (records.get("history") or [])[-HISTORY_EVENTS_MAX:]:
        cleaned = _clean_summary_event(event)
        if cleaned is None:
            rejected += 1
        else:
            history.append(cleaned)
    history.sort(key=lambda event: event["seq"])
    return {"quizzes": quizzes, "files": files, "history": history}, rejected


def _clean_summary_event(event):
    """A history summary event as it may be written to archive/history.jsonl, or None."""
    if not isinstance(event, dict) or type(event.get("seq")) is not int:
        return None
    if clock.parse_date(event.get("date")) is None:
        return None
    rows = _as_dict(event.get("patch")).get("concepts")
    if not isinstance(rows, dict):
        return None
    cleaned = {"seq": event["seq"], "date": str(event["date"])[:10], "at": event.get("at"),
               "type": str(event.get("type") or "event")[:40], "compact": True,
               "patch": {"concepts": {str(cid): _compact_row(row) for cid, row in rows.items()}}}
    if event.get("full"):
        cleaned["full"] = True
    return cleaned


def _write_records(home, records):
    """Write a bundle's records into the home. Returns the relative paths written."""
    dirty = []
    for record in records["quizzes"]:
        dirty.extend(store.save_quiz_record(home, record))
    for rel, text in sorted(records["files"].items()):
        dirty.append(store.write_text(home, rel, text))
    if records["history"]:
        dirty.extend(store.write_archive(home, records["history"]))
    return dirty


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
    """Carry progress over from Astrolabe's database or JSON export. A dry run unless `apply`.

    A concept comes over when the curriculum knows its id, the old app recorded at least one
    answer, and this learner has not already attempted it here. The old app counted answers
    where this skill counts quizzes, so attempts = max(1, ceil(answers / 10)) and the streak
    is capped one below EASY_STREAK. XP comes over times LEVEL_STEP // 100 (a level here costs
    that much more, so the learner's level is the same), and the day streak with it; XP is
    carried by the first import from the app only.
    """
    source = _read_astrolabe(db_path)
    today = clock.today(state.get("settings"), now)

    incoming = {}
    unknown, untouched, kept = [], 0, []
    for old in source["rows"]:
        cid = str(old.get("id"))
        if not cur.has(cid):
            unknown.append(cid)
        elif _whole(old.get("attempt_count"), 0) <= 0:
            untouched += 1
        elif store.row(state, cid)["attempts"] > 0:
            kept.append(cid)   # what the learner did here is newer than the old app's record
        else:
            incoming[cid] = _carried_fields(old)

    unknown.sort()
    settings = source["settings"]
    xp_in_app = max(0, _whole(_setting_text(settings, "total_xp"), 0))
    factor = C.LEVEL_STEP // ASTROLABE_LEVEL_STEP
    xp_again = _imported_before(state, ASTROLABE)
    xp_carried = 0 if xp_again else xp_in_app * factor
    streak = _astrolabe_streak(settings)

    report = {
        "applied": False,
        "source": source["kind"],
        "rows_read": len(source["rows"]),
        "would_import": len(incoming),
        "completed": sum(1 for fields in incoming.values() if fields["mastery"] >= C.GATE),
        "due_for_review": sum(1 for fields in incoming.values()
                              if fields["due"] is None or fields["due"] <= today.isoformat()),
        "skipped_untouched": untouched,
        "kept_existing": len(kept),
        "unknown_ids": unknown[:UNKNOWN_IDS_SHOWN],
        "unknown_count": len(unknown),
        "xp": {"in_app": xp_in_app, "carried": xp_carried, "factor": factor},
        "streak": streak,
        "not_carried": "Quiz history and lesson text stay in the old app.",
    }
    if xp_again:
        report["xp"]["note"] = "XP from this app was carried by an earlier import, so it is not added again."
    report["summary"] = _astrolabe_summary(report, applied=False)
    if not apply:
        return report

    for cid, fields in incoming.items():
        row = store.row(state, cid)
        row.update(fields)
        store.set_row(state, cid, row)
    xp = state.setdefault("xp", {})
    xp["total"] = int(xp.get("total") or 0) + xp_carried   # not in xp.by_day: it was not earned today
    if streak:
        _merge_streak(state, streak)
    finished_onboarding = _finish_onboarding(state, bool(incoming), today, "astrolabe-import")
    _note_import(state, ASTROLABE, today, db_path, len(incoming), xp_carried)
    badges = _check_badges(state, cur, today)

    payload = {"source": ASTROLABE, "file": os.path.basename(str(db_path)),
               "concepts": len(incoming), "kept_existing": len(kept), "unknown_concepts": len(unknown),
               "xp": xp_carried}
    saved = store.commit(home, state, "import", payload, now)
    report.update({"applied": True, "imported": report.pop("would_import"),
                   "onboarding_completed": finished_onboarding, "badges": badges,
                   "seq": saved["seq"], "dirty": saved["dirty"], "removed": saved["removed"]})
    report["summary"] = _astrolabe_summary(report, applied=True)
    return report


def _carried_fields(old):
    """The row fields taken from one Astrolabe concept row, clamped to legal values."""
    mastery_score = min(1.0, max(0.0, _number(old.get("mastery_score"), 0.0)))
    answers = max(0, _whole(old.get("attempt_count"), 0))
    return {
        "mastery": mastery_score,
        "ease": min(C.EASE_MAX, max(C.EASE_MIN, _number(old.get("ease_factor"), C.EASE_DEFAULT))),
        "interval": min(C.INTERVAL_MAX, max(C.INTERVAL_MIN, _whole(old.get("interval_days"), C.INTERVAL_MIN))),
        "due": _date_text(old.get("next_review")),
        "last_correct": _date_text(old.get("last_correct")),
        "attempts": max(1, int(math.ceil(answers / float(ASTROLABE_ANSWERS_PER_QUIZ)))),
        "streak": min(C.EASY_STREAK - 1, max(0, _whole(old.get("streak_correct"), 0))),
        "window": _synthetic_window(mastery_score),
    }


def _synthetic_window(mastery_score):
    """The engine recomputes mastery from the answer window at the next quiz, so an imported
    score is also written as a window of plain answers that starts it near there."""
    n_correct = int(math.floor(SYNTHETIC_WINDOW_ROWS * mastery_score + 0.5))
    return [0] * (SYNTHETIC_WINDOW_ROWS - n_correct) + [1] * n_correct


def _astrolabe_streak(settings):
    current = _whole(_setting_text(settings, "current_streak_days"), 0)
    longest = _whole(_setting_text(settings, "longest_streak_days"), 0)
    last = _date_text(_setting_text(settings, "last_active_date"))
    if current <= 0 and longest <= 0 and last is None:
        return None
    return {"current": max(0, current), "longest": max(0, longest, current), "last_active": last}


def _astrolabe_summary(report, applied):
    verb = "Carried" if applied else "Would carry"
    n = report["imported"] if applied else report["would_import"]
    parts = ["progress on %d concept%s (%d completed)" % (n, "" if n == 1 else "s", report["completed"])]
    xp = report["xp"]
    if xp["carried"]:
        parts.append("%d XP (%d in Astrolabe; a level here costs %d times as much, so the level is the same)"
                     % (xp["carried"], xp["in_app"], xp["factor"]))
    if report["streak"]:
        parts.append("the day streak (%d days, longest %d, last studied %s)"
                     % (report["streak"]["current"], report["streak"]["longest"],
                        report["streak"]["last_active"] or "unknown"))
    text = "%s %s from Astrolabe." % (verb, _join(parts))
    if report["kept_existing"]:
        text += " %d concept%s already practised here keep%s this record." % (
            report["kept_existing"], "" if report["kept_existing"] == 1 else "s",
            "s" if report["kept_existing"] == 1 else "")
    return text + " " + report["not_carried"]


# --- import from the newer desktop app (Etta) ----------------------------------------------

def import_etta(home, state, cur, path, now, apply=False, map_path=None):
    """Carry standing over from the Etta desktop app's database or JSON export. A dry run unless `apply`.

    Each of the app's concepts is looked up in the import map (its ids are not this
    curriculum's). A "same" or "added" row carries the app concept's standing to its plugin
    concept(s); a "covered" row only when it names exactly one plugin concept, because
    "these concepts teach that topic" does not mean that knowing the topic shows mastery of
    all of them: those are listed as partly matched, to test out of instead. Standing is only
    written to a concept with no attempts here; when several app concepts reach one plugin
    concept, the lowest mastery wins. Concepts the app placed (no attempts, mastery at the
    gate) come over as placed, unverified. XP, the day streak, study minutes and the pace
    settings come over too (XP by the first import from the app only).
    """
    mapping = _read_etta_map(cur, map_path)
    profile = _as_dict(state.get("settings")).get("engine_profile") or C.DEFAULT_PROFILE
    source = _read_etta_v1(path, state.get("settings"))
    today = clock.today(state.get("settings"), now)
    plan = _plan_etta(state, cur, mapping, source, today, profile)

    xp_again = _imported_before(state, ETTA_V1)
    xp_carried = 0 if xp_again else source["xp"]
    settings_change = _pace_changes(state, source["settings"])
    minutes = {day: n for day, n in source["minutes"].items()
               if day not in _as_dict(_as_dict(state.get("activity")).get("seconds"))}
    credit = plan["credit"]
    report = {
        "applied": False,
        "source": source["kind"],
        "file": os.path.basename(str(path)),
        "concepts_in_app": len(source["concepts"]),
        "counts": plan["counts"],
        "would_credit": _credit_counts(credit, today),
        "partly_matched": plan["partly"][:UNKNOWN_IDS_SHOWN],
        "unmapped_ids": plan["unmapped"][:UNKNOWN_IDS_SHOWN],
        "skipped_ids": plan["skipped"][:UNKNOWN_IDS_SHOWN],
        "xp": {"in_app": source["xp"], "carried": xp_carried},
        "streak": source["streak"],
        "settings": settings_change,
        "study_days": len(minutes),
        "not_carried": "Quiz questions and lesson text stay in the app; the most recent wrong answers "
                       "come over as mistakes to work on.",
    }
    if xp_again:
        report["xp"]["note"] = "XP from this app was carried by an earlier import, so it is not added again."
    report["summary"] = _etta_summary(report, applied=False)
    if not apply:
        return report

    for cid, fields in credit.items():
        row = store.row(state, cid)
        if fields.get("mistakes"):
            fields = dict(fields, mistakes=_merge_mistakes(fields["mistakes"], row.get("mistakes")))
        row.update(fields)
        store.set_row(state, cid, row)
    xp = state.setdefault("xp", {})
    xp["total"] = int(xp.get("total") or 0) + xp_carried   # not in xp.by_day: it was not earned today
    if source["streak"]:
        _merge_streak(state, source["streak"])
    for key, change in settings_change.items():
        state.setdefault("settings", {})[key] = change["to"]
    seconds = state.setdefault("activity", {}).setdefault("seconds", {})
    for day, n in minutes.items():
        seconds[day] = n * 60
    finished_onboarding = _finish_onboarding(state, bool(credit), today, "etta-import")
    _note_import(state, ETTA_V1, today, path, len(credit), xp_carried)
    badges = _check_badges(state, cur, today)

    payload = {"source": ETTA_V1, "file": os.path.basename(str(path)), "concepts": len(credit),
               "counts": plan["counts"], "xp": xp_carried}
    saved = store.commit(home, state, "import", payload, now)
    report.update({"applied": True, "credited": report.pop("would_credit"),
                   "onboarding_completed": finished_onboarding, "badges": badges,
                   "seq": saved["seq"], "dirty": saved["dirty"], "removed": saved["removed"]})
    report["summary"] = _etta_summary(report, applied=True)
    return report


def _plan_etta(state, cur, mapping, source, today, profile):
    """Which plugin concepts get which standing, and how every app concept was counted."""
    counts = collections.OrderedDict((key, 0) for key in
                                     ("mapped", "unmapped", "partly_matched", "skipped", "not_started"))
    partly, unmapped = [], []
    offers = collections.OrderedDict()    # plugin id -> [(mastery, rank, app id, fields)]
    reaching = {}                         # app id -> its plugin targets
    for concept in source["concepts"]:
        nid = str(concept.get("id"))
        standing = _etta_standing(concept, source["answers"].get(nid), today, profile)
        if standing is None:
            counts["not_started"] += 1
            continue
        entry = mapping.get(nid)
        targets = [pid for pid in (entry or {}).get("plugin_ids") or [] if cur.has(pid)]
        match = (entry or {}).get("match")
        if entry is None or match not in ("same", "added", "covered") or not targets:
            counts["unmapped"] += 1
            unmapped.append(nid)
            continue
        if match == "covered" and len(entry["plugin_ids"]) != 1:
            counts["partly_matched"] += 1
            partly.append({"id": nid, "title": entry.get("title") or concept.get("title"),
                           "mastery": round(standing["mastery"], 2),
                           "plugin": [{"id": pid, "title": cur.meta(pid)["title"]} for pid in targets],
                           "advice": PARTLY_MATCHED})
            continue
        rank = 0 if not standing.get("seeded") else 1     # on equal mastery, real answers beat a placement
        reaching[nid] = targets
        for pid in targets:
            offers.setdefault(pid, []).append((standing["mastery"], rank, nid, standing))

    credit, open_targets = collections.OrderedDict(), set()
    for pid, offered in offers.items():
        row = store.row(state, pid)
        if row["attempts"] > 0:
            continue                      # the learner's own work here wins
        best = min(offered, key=lambda offer: offer[:3])     # the lowest mastery wins
        if best[3].get("seeded") and row["seeded"]:
            continue                      # already placed here; nothing new to say
        open_targets.add(pid)
        credit[pid] = copy.deepcopy(best[3])
    skipped = []
    for nid, targets in reaching.items():
        if any(pid in open_targets for pid in targets):
            counts["mapped"] += 1
        else:
            counts["skipped"] += 1
            skipped.append(nid)
    return {"credit": credit, "counts": dict(counts), "partly": partly, "unmapped": unmapped,
            "skipped": skipped}


def _etta_standing(concept, answers, today, profile):
    """The row fields an app concept's record stands for, or None when it was never started."""
    attempts = _whole(concept.get("attempt_count"), 0)
    app_mastery = min(1.0, max(0.0, _number(concept.get("mastery_score"), 0.0)))
    if attempts <= 0:
        if app_mastery < C.GATE:
            return None
        # Placed by the app's placement check: known, but never quizzed.
        return {"seeded": True, "mastery": app_mastery,
                "due": _date_text(concept.get("next_review"))
                or clock.add_days(today, C.SEED_REVIEW_DAYS).isoformat(),
                "last_correct": _date_text(concept.get("last_correct")) or today.isoformat()}
    window = list(answers["window"]) if answers else []
    if window:
        # The same answers the app scored, read the way this skill reads them.
        score = mastery.composite(window, profile)
    else:
        score, window = app_mastery, _synthetic_window(app_mastery)
    fields = {
        "mastery": score,
        "ease": min(C.EASE_MAX, max(C.EASE_MIN, _number(concept.get("ease_factor"), C.EASE_DEFAULT))),
        "interval": min(C.INTERVAL_MAX, max(C.INTERVAL_MIN, _whole(concept.get("interval_days"), C.INTERVAL_MIN))),
        "due": _date_text(concept.get("next_review")),
        "last_correct": _date_text(concept.get("last_correct")),
        "last_attempt": answers["last_date"] if answers else None,
        "attempts": attempts,
        "streak": max(0, _whole(concept.get("streak_correct"), 0)),
        "window": window,
    }
    if answers and answers["mistakes"]:
        fields["mistakes"] = list(reversed(answers["mistakes"]))     # newest first
    return fields


def _credit_counts(credit, today):
    attempted = [f for f in credit.values() if not f.get("seeded")]
    return {"concepts": len(credit), "attempted": len(attempted), "placed": len(credit) - len(attempted),
            "completed": sum(1 for f in attempted if f["mastery"] >= C.GATE),
            "due_for_review": sum(1 for f in attempted
                                  if f["due"] is None or f["due"] <= today.isoformat())}


def _merge_mistakes(new, old):
    merged = list(new) + [m for m in (old or []) if m not in new]
    merged.sort(key=lambda m: str(m.get("date") or ""), reverse=True)
    return merged[:C.MISTAKES_KEPT]


def _pace_changes(state, settings):
    """{setting: {"from", "to"}} for the app's pace settings that are valid here and differ."""
    current = _as_dict(state.get("settings"))
    changes = {}
    goal = _whole(_setting_text(settings, "daily_goal_minutes"), 0)
    if goal in C.GOAL_CHOICES and goal != current.get("daily_goal_minutes"):
        changes["daily_goal_minutes"] = {"from": current.get("daily_goal_minutes"), "to": goal}
    low, high = C.NEW_PER_SESSION_RANGE
    per = _whole(_setting_text(settings, "new_concepts_per_session"), 0)
    if low <= per <= high and per != current.get("new_concepts_per_session"):
        changes["new_concepts_per_session"] = {"from": current.get("new_concepts_per_session"), "to": per}
    return changes


def _etta_summary(report, applied):
    verb = "Carried" if applied else "Would carry"
    counts = report["credited"] if applied else report["would_credit"]
    parts = ["standing on %d concept%s (%d practised, %d placed; %d completed)"
             % (counts["concepts"], "" if counts["concepts"] == 1 else "s", counts["attempted"],
                counts["placed"], counts["completed"])]
    if report["xp"]["carried"]:
        parts.append("%d XP" % report["xp"]["carried"])
    if report["streak"]:
        parts.append("the day streak (%d days, last studied %s)"
                     % (report["streak"]["current"], report["streak"]["last_active"] or "unknown"))
    if report["settings"]:
        parts.append("the pace settings")
    if report["study_days"]:
        parts.append("study time on %d day%s" % (report["study_days"], "" if report["study_days"] == 1 else "s"))
    text = "%s %s from the Etta desktop app." % (verb, _join(parts))
    counts = report["counts"]
    if counts["partly_matched"]:
        text += (" %d topic%s only partly match%s this course: test out of %s instead."
                 % (counts["partly_matched"], "" if counts["partly_matched"] == 1 else "s",
                    "es" if counts["partly_matched"] == 1 else "", "it" if counts["partly_matched"] == 1
                    else "them"))
    if counts["skipped"]:
        text += " %d already practised here keep%s this record." % (
            counts["skipped"], "s" if counts["skipped"] == 1 else "")
    if counts["unmapped"]:
        text += " %d could not be matched to this course." % counts["unmapped"]
    return text


def _read_etta_map(cur, map_path=None):
    """The import map {app id: {"title", "match", "plugin_ids"}} from data/import/."""
    if map_path is None:
        map_path = cur.import_map_path()
    fix = ("The skill's data/import/%s is missing or damaged: reinstall or update the Etta skill, "
           "then import again. Nothing was changed." % MAP_FILE)
    if not os.path.isfile(map_path):
        raise EttaError("E_NO_IMPORT_MAP", "The map from the Etta desktop app's concepts to this course "
                        "is not installed (%s)." % map_path, fix)
    try:
        with open(map_path, "rb") as handle:
            mapping = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        mapping = None
    if not isinstance(mapping, dict) or not all(
            isinstance(entry, dict) and isinstance(entry.get("plugin_ids"), list) for entry in mapping.values()):
        raise EttaError("E_NO_IMPORT_MAP", "The import map %s cannot be read." % map_path, fix)
    return mapping


# --- reading the desktop apps' data ------------------------------------------------------------

def _read_astrolabe(path):
    """{"kind": "database"|"export", "rows": [concept rows, snake_case], "settings": {key: text}}."""
    fix = "Point at the older app's database file (astrolabe.db) or its JSON export. Nothing was changed."
    if _is_sqlite(path, fix):
        return _with_database_copy(path, fix, ASTROLABE, _astrolabe_from_database)
    doc = _read_json_file(path, fix)
    app = _json_app(doc)
    if app != ASTROLABE:
        raise _wrong_app(path, app, ASTROLABE, fix)
    rows = []
    for item in doc.get("concepts") or []:
        if isinstance(item, dict) and item.get("id") is not None:
            rows.append(dict({_CAMEL.get(key, key): value for key, value in item.items()}))
    return {"kind": "export", "rows": rows, "settings": _settings_map(doc.get("settings"))}


def _astrolabe_from_database(conn, tables):
    rows = [dict(zip(_ASTROLABE_COLUMNS, values)) for values in conn.execute(
        "SELECT %s FROM concepts ORDER BY id" % ", ".join(_ASTROLABE_COLUMNS))]
    settings = {}
    if "settings" in tables:
        settings = {str(key): value for key, value in conn.execute("SELECT key, value FROM settings")}
    return {"kind": "database", "rows": rows, "settings": settings}


def _read_etta_v1(path, learner_settings):
    """The Etta desktop app's data, reduced to what an import uses:
    {"kind", "concepts": [rows, snake_case], "answers": {app id: {"window", "mistakes", "last_date"}},
     "xp": total, "streak": {...} or None, "minutes": {date: minutes}, "settings": {key: text}}.
    Answers are folded as they are read, so only the newest WINDOW per concept is held.
    """
    fix = "Point at the Etta desktop app's database file or its JSON export. Nothing was changed."
    folder = _AnswerFolder(learner_settings)
    if _is_sqlite(path, fix):
        data = _with_database_copy(path, fix, ETTA_V1,
                                   lambda conn, tables: _etta_from_database(conn, tables, folder))
    else:
        doc = _read_json_file(path, fix)
        app = _json_app(doc)
        if app != ETTA_V1:
            raise _wrong_app(path, app, ETTA_V1, fix)
        data = _etta_from_export(doc, folder)
    data["answers"] = folder.result()
    if data["streak"] is None:
        data["streak"] = _streak_from_days(data.pop("active_days"))
    else:
        data.pop("active_days")
    return data


def _etta_from_database(conn, tables, folder):
    concepts = [dict(zip(_ASTROLABE_COLUMNS, values)) for values in conn.execute(
        "SELECT %s FROM concepts ORDER BY id" % ", ".join(_ASTROLABE_COLUMNS))]
    if "quiz_answers" in tables:
        for values in conn.execute("SELECT concept_id, is_correct, is_transfer, prompt, user_answer, "
                                   "error_pattern_detected, created_at FROM quiz_answers ORDER BY id"):
            folder.add(*values)
    xp, settings, minutes = 0, {}, {}
    if "xp_events" in tables:
        xp = _whole(conn.execute("SELECT COALESCE(SUM(amount), 0) FROM xp_events").fetchone()[0], 0)
    if "settings" in tables:
        settings = {str(key): value for key, value in conn.execute("SELECT key, value FROM settings")}
    if "session_minutes" in tables:
        minutes = _minutes_by_day(conn.execute("SELECT date, minutes FROM session_minutes"))
    streak = _etta_stored_streak(settings.get("__streak_state"))
    active = set(clock.parse_date(day) for day in minutes)
    if streak is None and "xp_events" in tables:
        for (stamp,) in conn.execute("SELECT created_at FROM xp_events"):
            active.add(folder.local_date(stamp))
    return {"kind": "database", "concepts": concepts, "xp": max(0, xp), "settings": settings,
            "minutes": minutes, "streak": streak, "active_days": active}


def _etta_from_export(doc, folder):
    concepts = []
    for item in doc.get("concepts") or []:
        if isinstance(item, dict) and item.get("id") is not None:
            concepts.append({_CAMEL.get(key, key): value for key, value in item.items()})
    for answer in doc.get("quizAnswers") or []:
        if isinstance(answer, dict):
            folder.add(answer.get("conceptId"), answer.get("isCorrect"), answer.get("isTransfer"),
                       answer.get("prompt"), answer.get("userAnswer"), answer.get("errorPatternDetected"),
                       answer.get("createdAt"))
    events = [event for event in doc.get("xpEvents") or [] if isinstance(event, dict)]
    xp = sum(max(0, _whole(event.get("amount"), 0)) for event in events)
    minutes = _minutes_by_day((item.get("date"), item.get("minutes"))
                              for item in doc.get("sessionMinutes") or [] if isinstance(item, dict))
    active = set(clock.parse_date(day) for day in minutes)
    for event in events:
        active.add(folder.local_date(event.get("createdAt")))
    # The app leaves its streak out of exports; it is worked out from the days with study.
    return {"kind": "export", "concepts": concepts, "xp": xp, "minutes": minutes, "streak": None,
            "settings": _settings_map(doc.get("settings")), "active_days": active}


class _AnswerFolder:
    """Keeps, per app concept, the newest WINDOW answers as window entries and the newest
    wrong answers as mistakes, so that years of answers never sit in memory at once."""

    def __init__(self, learner_settings):
        self.settings = learner_settings
        self.by_concept = {}

    def local_date(self, stamp):
        moment = clock.parse_iso(stamp) if isinstance(stamp, str) else None
        if moment is not None:
            return clock.today(self.settings, moment)
        return clock.parse_date(stamp) if isinstance(stamp, str) else None

    def add(self, concept_id, correct, transfer, prompt, answer, pattern, created_at):
        if concept_id is None:
            return
        slot = self.by_concept.get(concept_id)
        if slot is None:
            slot = self.by_concept[concept_id] = {
                "window": collections.deque(maxlen=C.WINDOW),
                "mistakes": collections.deque(maxlen=C.MISTAKES_KEPT), "last_date": None}
        right, moved = bool(_whole(correct, 0)), bool(_whole(transfer, 0))
        slot["window"].append(mastery.entry(right, moved))
        day = self.local_date(created_at)
        if day is not None:
            slot["last_date"] = max(slot["last_date"] or day.isoformat(), day.isoformat())
        if not right:
            slot["mistakes"].append({
                "date": day.isoformat() if day else None,
                "q": _clip(prompt, MISTAKE_Q_MAX_CHARS) or "(question not kept)",
                "a": _clip(answer, MISTAKE_A_MAX_CHARS) or "(blank)",
                "correct": NOT_RECORDED,
                "pattern": _clip(pattern, C.ERROR_PATTERN_MAX_CHARS),
                "note": None,
                "transfer": moved})

    def result(self):
        return {str(cid): {"window": list(slot["window"]), "mistakes": list(slot["mistakes"]),
                           "last_date": slot["last_date"]}
                for cid, slot in self.by_concept.items()}


def _etta_stored_streak(text):
    """The app's own streak record (settings key __streak_state), or None."""
    try:
        stored = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        stored = None
    if not isinstance(stored, dict):
        return None
    current = max(0, _whole(stored.get("current_streak"), 0))
    longest = max(current, _whole(stored.get("longest_streak"), 0))
    last = _date_text(stored.get("last_active_date"))
    if current == 0 and longest == 0 and last is None:
        return None
    return {"current": current, "longest": longest, "last_active": last}


def _streak_from_days(days):
    """{"current", "longest", "last_active"} from a set of dates with study, or None."""
    ordered = sorted(day for day in days if day is not None)
    if not ordered:
        return None
    longest = run = 1
    for before, after in zip(ordered, ordered[1:]):
        run = run + 1 if (after - before).days == 1 else 1
        longest = max(longest, run)
    return {"current": run, "longest": longest, "last_active": ordered[-1].isoformat()}


def _minutes_by_day(pairs):
    out = {}
    for day, minutes in pairs:
        parsed = clock.parse_date(day) if isinstance(day, str) else None
        amount = _whole(minutes, 0)
        if parsed is not None and amount > 0:
            out[parsed.isoformat()] = out.get(parsed.isoformat(), 0) + amount
    return out


def _is_sqlite(path, fix):
    """True for an SQLite file, False for anything else that exists; E_BAD_IMPORT when there is no file."""
    if not os.path.isfile(str(path)):
        raise EttaError("E_BAD_IMPORT", "There is no file at %s." % path, fix)
    try:
        with open(path, "rb") as handle:
            return handle.read(len(_SQLITE_MAGIC)) == _SQLITE_MAGIC
    except OSError as exc:
        raise EttaError("E_BAD_IMPORT", "Cannot read %s: %s" % (path, exc), fix)


def _with_database_copy(db_path, fix, expected, read):
    """Run read(connection, table names) on a read-only temporary copy of an app database.

    The copy takes the -wal and -shm companions too: while the app is open (or after it
    stopped abruptly) recent changes live only there. Nothing is written beside the
    learner's own file, and the copy is removed afterwards.
    """
    try:
        import sqlite3
    except ImportError:
        raise EttaError("E_NO_SQLITE", "This Python has no sqlite3 module, so the app's database cannot be read.",
                        "Run the import where Python includes sqlite3 (most installs do), or use the "
                        "app's JSON export instead of its database.")
    folder = tempfile.mkdtemp(prefix="etta-import-")
    try:
        copy_path = os.path.join(folder, "app.db")
        shutil.copyfile(db_path, copy_path)
        for suffix in ("-wal", "-shm"):
            if os.path.isfile(str(db_path) + suffix):
                shutil.copyfile(str(db_path) + suffix, copy_path + suffix)
        try:
            conn = _open_copy(sqlite3, copy_path)
            try:
                tables = set(name for (name,) in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"))
                app = _database_app(conn, tables)
                if app is None or (app != expected and not (expected == ASTROLABE and app == "unknown")):
                    raise _wrong_app(db_path, app, expected, fix)
                return read(conn, tables)
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise EttaError("E_BAD_IMPORT", "%s is not a database %s can read (%s)."
                            % (db_path, APP_NAMES[expected], exc), fix)
    except OSError as exc:
        raise EttaError("E_BAD_IMPORT", "Cannot copy %s to read it: %s" % (db_path, exc), fix)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _open_copy(sqlite3, copy_path):
    """Open the private copy read-only; if SQLite needs to tidy it first (a journal left by a
    crash), open the copy, and only the copy, for writing."""
    conn = sqlite3.connect("file:%s?mode=ro" % _uri_path(copy_path), uri=True)
    try:
        conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
        return conn
    except sqlite3.OperationalError:
        conn.close()
        return sqlite3.connect("file:%s?mode=rw" % _uri_path(copy_path), uri=True)


def _database_app(conn, tables):
    """Which app wrote this database: ETTA_V1, ASTROLABE, "unknown" (a bare concepts table) or None."""
    if "concepts" not in tables:
        return None
    columns = set()
    if "quiz_answers" in tables:
        columns = set(row[1] for row in conn.execute("PRAGMA table_info(quiz_answers)"))
    newer = "session_minutes" in tables or "is_transfer" in columns
    older = bool({"lesson_views", "curriculum_rewards"} & tables) or "session_id" in columns
    if newer and not older:
        return ETTA_V1
    if older and not newer:
        return ASTROLABE
    return "unknown"


def _json_app(doc):
    """Which program wrote a JSON document: EXPORT_KIND, ETTA_V1, ASTROLABE or None."""
    if not isinstance(doc, dict):
        return None
    if doc.get("kind") == EXPORT_KIND:
        return EXPORT_KIND
    if doc.get("app") == "Etta" and "exportVersion" in doc:
        return ETTA_V1
    if doc.get("app") is None and isinstance(doc.get("concepts"), list):
        return ASTROLABE
    return None


def _wrong_app(path, found, expected, fix):
    commands = {ASTROLABE: "import-astrolabe", ETTA_V1: "import-etta", EXPORT_KIND: "import"}
    names = {ASTROLABE: "Astrolabe (the older desktop app)", ETTA_V1: "the Etta desktop app",
             EXPORT_KIND: "this skill's own export"}
    if found in commands:
        return EttaError("E_BAD_IMPORT", "%s comes from %s, not from %s." % (path, names[found], names[expected]),
                         "Bring it in with `%s %s` instead. Nothing was changed." % (commands[found], path))
    if found == "unknown":
        return EttaError("E_BAD_IMPORT", "%s does not show which desktop app wrote it." % path, fix)
    return EttaError("E_BAD_IMPORT", "%s is not data from %s." % (path, names[expected]), fix)


def _read_json_file(path, fix):
    try:
        if os.path.getsize(path) > READ_MAX_BYTES:
            raise EttaError("E_BAD_IMPORT", "%s is larger than this import reads (%d MB)."
                            % (path, READ_MAX_BYTES // (1024 * 1024)), fix)
        with open(path, "rb") as handle:
            doc = json.loads(handle.read().decode("utf-8-sig"))
        # Text that could not be saved again (half of a surrogate pair) means a damaged file.
        json.dumps(doc, ensure_ascii=False).encode("utf-8")
    except OSError as exc:
        raise EttaError("E_BAD_IMPORT", "Cannot read %s: %s" % (path, exc), fix)
    except (ValueError, RecursionError):
        raise EttaError("E_BAD_IMPORT", "%s is not a JSON file, or it is damaged." % path, fix)
    return doc


def _settings_map(value):
    """App settings as {key: text}: the older export lists {"key","value"} pairs, the newer one is a map."""
    if isinstance(value, dict):
        return {str(key): item for key, item in value.items()}
    out = {}
    for item in value or []:
        if isinstance(item, dict) and "key" in item:
            out[str(item["key"])] = item.get("value")
    return out


def _setting_text(settings, key):
    value = settings.get(key)
    if isinstance(value, str):
        value = value.strip().strip('"')
    return value


def _uri_path(path):
    """The path as it must be written inside a sqlite "file:" URI."""
    from urllib.parse import quote
    path = os.path.abspath(path).replace(os.sep, "/")
    if not path.startswith("/"):
        path = "/" + path   # Windows: C:/... becomes /C:/...
    return quote(path)


# --- applying an import's side effects -----------------------------------------------------------

def _merge_streak(state, incoming):
    """Take the other app's day streak when it is the more recent one; longest is the larger."""
    streak = state.setdefault("streak", {"current": 0, "longest": 0, "last_active": None})
    mine, theirs = streak.get("last_active"), incoming.get("last_active")
    if theirs and (not mine or theirs > mine):
        streak["current"] = int(incoming.get("current") or 0)
        streak["last_active"] = theirs
    elif theirs and theirs == mine:
        streak["current"] = max(int(streak.get("current") or 0), int(incoming.get("current") or 0))
    streak["longest"] = max(int(streak.get("longest") or 0), int(incoming.get("longest") or 0),
                            int(streak.get("current") or 0))


def _finish_onboarding(state, anything, today, source):
    """Real progress replaces the placement check. Returns True when onboarding was completed here."""
    onboarding = state.setdefault("onboarding", {})
    if not anything or onboarding.get("complete"):
        return False
    onboarding["complete"] = True
    onboarding["placement"] = {"date": today.isoformat(), "correct": 0, "total": 0, "passed": [],
                               "rung": 0, "seeded": 0, "skipped": True, "source": source}
    return True


def _note_import(state, source, today, path, concepts, xp):
    imports = state.setdefault("imports", [])
    imports.append({"source": source, "date": today.isoformat(), "file": os.path.basename(str(path)),
                    "concepts": concepts, "xp": xp})
    del imports[:-IMPORTS_KEPT]


def _imported_before(state, source):
    """True when an earlier import from this app already carried its XP."""
    return any(isinstance(item, dict) and item.get("source") == source and item.get("xp")
               for item in state.get("imports") or [])


def _check_badges(state, cur, today):
    """Badges the import earned (stored in state["badges"]; the new ones are returned)."""
    from . import gamify
    profile = _as_dict(state.get("settings")).get("engine_profile") or C.DEFAULT_PROFILE
    return gamify.check_badges(state, cur, today, profile, event="import")


# --- small helpers --------------------------------------------------------------------------

def _compact(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_compact(value)).hexdigest()


def _clip(text, limit):
    if text is None:
        return None
    text = " ".join(str(text).split())
    if not text:
        return None
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "\u2026"


def _join(parts):
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _number(value, default):
    """A finite float from a database cell, or `default`."""
    if isinstance(value, bool):
        return float(value)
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
