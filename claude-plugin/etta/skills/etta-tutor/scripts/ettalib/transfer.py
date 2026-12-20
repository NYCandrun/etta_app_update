"""Moving a learner's progress in and out of an Etta home.

export_bundle     one JSON file a learner can take to another device and carry on from:
                  the whole state plus the records that quiz review, amend, "teach me
                  again" and the dashboard's progress-over-time read (quiz records and
                  reports, lesson notes, project feedback, a summary of the history, the
                  charts they show), kept under a size bound.
import_bundle     restores such a file into a FRESH home (nothing learned there yet), so an
                  import can never overwrite progress. Bundles written before the records
                  were added (the state alone) still import.
Every import is a dry run unless `apply` is true: it reports what would change and writes
nothing.
"""

import collections
import copy
import hashlib
import json
import os
import re

from . import clock, store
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
UNKNOWN_IDS_SHOWN = 20
IMPORTS_KEPT = 20           # state["imports"]: one entry per applied import, newest last

# Top-level parts of an exported state that belong to the home it is imported into.
_HOME_OWN = ("schema_version", "skill_version", "curriculum", "created_at", "updated_at", "seq", "checksum")

_QUIZ_ID = re.compile(r"^q-\d{8}-\d{6}-[A-Za-z0-9_-]+$")
_SAFE = r"[A-Za-z0-9_.-]+"
_CARRIED_FILE = re.compile(r"^(lessons/(%s/)*%s\.md|quizzes/\d{4}-\d{2}/q-[A-Za-z0-9_-]+\.md"
                           r"|projects/%s/feedback-%s\.md|charts/%s\.svg)$" % (_SAFE, _SAFE, _SAFE, _SAFE, _SAFE))
_CHART_REF = re.compile(r"charts/[A-Za-z0-9_.-]+\.svg")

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
    # What the state names but this folder does not hold (a working copy made without
    # quizzes/ and history/): counted, so the export never claims to be whole.
    left["missing_quiz_records"] += sum(1 for qid in latest
                                        if isinstance(qid, str) and _QUIZ_ID.match(qid) and qid not in recorded)
    left["missing_history_events"] += _missing_own_events(home, state)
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
    if left["missing_quiz_records"] or left["missing_history_events"]:
        out["warnings"] = ["This folder lacks %d quiz record(s) and %d history event(s) the record refers "
                           "to, so the export is incomplete. If this is a working copy, copy the learner's "
                           "quizzes/ and history/ folders into it and export again, or export where the "
                           "learner's whole folder is reachable." % (left["missing_quiz_records"],
                                                                      left["missing_history_events"])]
    return out


def _missing_own_events(home, state):
    """How many of this home's own changes (seq 1 to the state's seq) have no line in its history."""
    last = int(state.get("seq") or 0)
    held = set()
    for path in store.history_paths(home):
        for event in store.events_in(path):
            if 1 <= event["seq"] <= last:
                held.add(event["seq"])
    return last - len(held)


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
    if not isinstance(bundle, dict) or bundle.get("kind") != EXPORT_KIND or bundle.get("app") != "Etta":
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


# --- reading files ---------------------------------------------------------------------------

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


def _note_import(state, source, today, path, concepts, xp):
    imports = state.setdefault("imports", [])
    imports.append({"source": source, "date": today.isoformat(), "file": os.path.basename(str(path)),
                    "concepts": concepts, "xp": xp})
    del imports[:-IMPORTS_KEPT]


# --- small helpers --------------------------------------------------------------------------

def _compact(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(value):
    return hashlib.sha256(_compact(value)).hexdigest()


def _as_dict(value):
    return value if isinstance(value, dict) else {}
