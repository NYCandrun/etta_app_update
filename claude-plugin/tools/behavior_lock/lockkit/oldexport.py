"""A JSON export file as Etta wrote it while it was being developed (export versions 2 and 3).

The engine writes a zip and reads nothing else: from 1.15 it refuses one of these files
whole, where it used to import it. The scenarios need such files to play that refusal. This
module makes one from a learner's folder with nothing but the standard library: it reads the
folder's files and never calls into the engine. (state_text, the text of a state file with
its checksum, serves the scenarios that damage a folder or a zip too.)
"""

import hashlib
import json
import os
import re

QUIZ_ID = re.compile(r"^q-\d{8}-\d{6}-[A-Za-z0-9_-]+$")


def _compact(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read(path):
    with open(path, "rb") as handle:
        return handle.read().decode("utf-8")


def _files_under(home, top, suffix):
    found = []
    for folder, folders, names in os.walk(os.path.join(home, top)):
        folders.sort()
        for name in sorted(names):
            if name.endswith(suffix):
                found.append(os.path.relpath(os.path.join(folder, name), home).replace(os.sep, "/"))
    return found


def _history(home):
    """One short event for each change in the history that touched a concept, numbered from 1."""
    events = []
    for rel in _files_under(home, "history", ".jsonl"):
        for line in _read(os.path.join(home, rel)).splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            rows = (event.get("patch") or {}).get("concepts") or {}
            if rows:
                events.append({"seq": len(events) + 1, "date": event.get("date"), "at": event.get("at"),
                               "type": event.get("type"), "patch": {"concepts": rows}})
    return events


def build(home, exported_at, version=3):
    """The export of the folder `home` as a dictionary. Version 2 carries the state only;
    version 3 adds the records (quiz records and reports, lesson notes, project feedback,
    charts and a short history)."""
    state = json.loads(_read(os.path.join(home, "state.json")))
    state.pop("checksum", None)
    bundle = {"app": "Etta", "kind": "skill-export", "export_version": version, "exported_at": exported_at,
              "state": state, "state_checksum": _sha256(_compact(state))}
    if version < 3:
        return bundle
    quizzes = []
    files = {}
    for rel in _files_under(home, "quizzes", ".json"):
        record = json.loads(_read(os.path.join(home, rel)))
        if isinstance(record, dict) and QUIZ_ID.match(str(record.get("quiz_id"))):
            quizzes.append(record)
    for top, suffix in (("lessons", ".md"), ("quizzes", ".md"), ("projects", ".md"), ("charts", ".svg")):
        for rel in _files_under(home, top, suffix):
            if top != "projects" or os.path.basename(rel).startswith("feedback-"):
                files[rel] = _read(os.path.join(home, rel))
    records = {"quizzes": quizzes, "files": files, "history": _history(home)}
    bundle.update({"records": records, "records_checksum": _sha256(_compact(records)), "left_out": {}})
    return bundle


def text(bundle):
    """The file's text for a bundle, as those versions wrote it."""
    return _compact(bundle) + "\n"


def sealed(bundle):
    """The bundle with its checksums worked out again, after a scenario changed it on purpose."""
    bundle = dict(bundle)
    state = dict(bundle["state"])
    state.pop("checksum", None)
    bundle["state_checksum"] = _sha256(_compact(state))
    if isinstance(bundle.get("records"), dict):
        bundle["records_checksum"] = _sha256(_compact(bundle["records"]))
    return bundle


def state_text(state):
    """The text of a state.json for `state`, with the checksum a state file carries."""
    state = dict(state)
    state.pop("checksum", None)
    state["checksum"] = _sha256(_compact(state))
    return json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
