"""Projects: larger pieces of work that apply several concepts at once.

A project opens when every concept it requires is completed. The learner does
the work in their own time and puts the files in projects/<id>/ (or attaches
them in chat); the tutor reads the work and reports a score out of 100 with
written feedback, which `record` saves.

A project never changes what the engine believes about a concept: mastery,
answer windows and review schedules are left alone. (The older desktop app
scored a project as one quiz answer, and a scoring bug then failed every
submission.) What a project can add is XP, once, on the first pass, and
"patterns to watch" on the concepts where the work showed a weakness.

`record` validates the whole result before changing anything (a list that is
too long is refused; a text that is too long is saved cut, and the reply's
"warnings" names it), checks that no
other command has saved meanwhile (so that a review that is going to be refused
leaves no files), writes the feedback file and the evaluation file beside it,
then saves the state in one commit. Each project keeps a short journal of its submissions
(state["projects"][pid]["submissions"], newest first): date, score, "pass" or
"revise", a headline (the first strength), the feedback file's name and a digest of the
result (result_digest), which is how the same result, sent again, is known for the review
already saved, in a folder that holds the project's files or not.

Every review gets its own pair of files, named for its date (with a number
after it when that date is already taken), and never writes over an earlier
review's. The evaluation file (projects/<pid>/evaluation-<date>.json) keeps the result
exactly as it was recorded, after cleaning, in the form `record` accepts. The
feedback file is for the learner to read; the evaluation file is what lets the
shared learner record replay a project record made on another device
(read_evaluation), and the project_record event names it under "evaluation".

What this module must never do: change a concept's mastery, answer window or review
schedule; write over the files of an earlier review; write, change or remove what the
tutor put in a project's folder (GIVEN.md and the given- files); or give a project's XP
a second time.

Invariants a reviewer should hold it to (all of them in `record`):
  - the whole result is checked before anything is changed (_checked_result);
  - a result that is the newest review's own, sent again, is answered with that review
    ("already_recorded") and changes nothing (_same_as_newest); never during a replay;
  - store.refuse_if_stale comes before the review's two files are written;
  - the two files are written before the state is committed, and the commit is the
    last change made; when the save fails before its line reaches the history, the
    files this review wrote are removed again (_take_back), so "nothing was saved" is
    true of them too and the review, sent again, takes the same names;
  - a list over its limit is refused; a text over its limit is saved cut and named in
    the reply's "warnings" (_cut_to_fit measures what _checked_result will cut).

Reading order: listing and the functions after it (what is open); brief; record, then
the texts it writes (_feedback_text, _evaluation_text) and read_evaluation; then
_checked_result with the functions that check one part of a result each; the small
helpers at the end.
"""

import hashlib
import json
import math
import os

from . import clock, grading, partkeys, session, store
from . import constants as C
from .errors import EttaError

PROJECTS_DIR = partkeys.PROJECTS_DIR
BRIEF_FILE = "BRIEF.md"
GIVEN_FILE = "GIVEN.md"     # the tutor's note on what a brief says the learner is given (references/extras.md)
GIVEN_PREFIX = "given-"     # each data file that note names: given-<name>.csv
GIVEN_SHOWN = 20            # given files `brief` names at most
EVALUATION_KIND = "project-evaluation"   # the "kind" an evaluation file declares
EVALUATION_FORMAT = 1                    # its format number; rises only for a change older readers would misread
MISSING_SHOWN = 3           # titles of unfinished required concepts listed per project
LIST_MAX_ITEMS = 12         # strengths / improvements / corrections / files a result may carry, each
NEXT_STEPS_MAX = 3          # next steps a result may carry
HEADLINE_MAX_CHARS = 160    # the submission journal's headline (the first strength)
LINE_MAX_CHARS = 400        # one strength or improvement
SUMMARY_MAX_CHARS = 2000
SCORE_SHOWN_MAX_CHARS = 24       # a score longer than this is named by its length in a refusal
FILE_NAME_MAX_CHARS = 120

RESULT_FIX = ('Send {"score": 0-100, "summary": "...", "strengths": ["..."], "improvements": ["..."], '
              '"next_steps": ["at most 3"], "corrections": [{"where": "...", "wrong": "...", "right": "..."}], '
              '"patterns": [{"concept_id": "alg_045", "pattern": "short_label", "note": "..."}], '
              '"files": ["names only"]}, with at most %d entries in each of strengths, improvements, '
              'corrections and files (the summary within %d characters and each entry within %d characters, '
              'since longer text is saved cut), and record again. Nothing was saved.'
              % (LIST_MAX_ITEMS, SUMMARY_MAX_CHARS, LINE_MAX_CHARS))
PASS, REVISE = "pass", "revise"     # a submission's status in the journal


# --- what is open ------------------------------------------------------------------

def listing(state, cur, today):
    """Every project with its status for this learner, in curriculum order.

    status: "passed"    a recorded attempt reached the passing score (stays passed)
            "submitted" recorded, not passed yet
            "available" every required concept is completed
            "locked"    otherwise
    `missing` names up to MISSING_SHOWN required concepts that are not completed;
    `n_missing` is how many there are in all. `n_to_learn` is the honest size of the road:
    those required concepts plus every prerequisite under them that is not held yet, each
    counted once, so it is never smaller than `n_missing`.
    """
    records = _records(state)
    entries = cur.projects()
    required = []
    for entry in entries.values():
        required.extend(cid for cid in entry["req"] if cid not in required)
    found = session.statuses(state, cur, today, ids=required)
    held = {}                                   # concept id -> held, shared by every project
    out = []
    for pid, entry in entries.items():
        missing = [cid for cid in entry["req"] if found[cid]["status"] != "completed"]
        to_learn = _to_learn(state, cur, missing, held, today)
        record = records.get(pid)
        if record is None:
            status = "locked" if missing else "available"
        else:
            status = "passed" if record.get("status") == "passed" else "submitted"
        item = {"id": pid, "title": entry["t"], "domain": entry["d"], "status": status,
                "missing": [cur.meta(cid)["title"] for cid in missing[:MISSING_SHOWN]],
                "n_missing": len(missing), "n_to_learn": len(to_learn), "n_required": len(entry["req"])}
        if record is not None:
            item["score"] = record.get("score")
            item["date"] = record.get("date")
            item["attempts"] = record.get("attempts")
        out.append(item)
    return out


def _to_learn(state, cur, missing, held, today):
    """The concepts still between the learner and a project: the required concepts not
    completed (`missing`) and every prerequisite under them that is not held yet.

    `held` remembers session.held for each concept asked about, so that projects sharing
    prerequisites ask once; it is filled in here.
    """
    to_learn = set(missing)
    for cid in missing:
        for pre in cur.ancestors(cid):
            if pre not in to_learn:
                if pre not in held:
                    held[pre] = session.held(state, cur, pre, today)
                if not held[pre]:
                    to_learn.add(pre)
    return to_learn


def available(state, cur, today):
    """Projects the learner can work on now: all required concepts completed, not yet passed."""
    return [item for item in listing(state, cur, today)
            if item["status"] != "passed" and item["n_missing"] == 0]


def available_ids(state, cur, today):
    """The ids of `available` projects, as a set: take it before a change, give it to unlocked_by."""
    return set(item["id"] for item in available(state, cur, today))


def unlocked_by(before, state, cur, today):
    """Projects open now that were not open before a change: [{"id", "title"}] in curriculum order.

    `before` is the set (or list) of project ids available before the change
    (available_ids), or the state as it stood then.
    """
    if isinstance(before, dict):
        before = available_ids(before, cur, today)
    before = set(before or ())
    return [{"id": item["id"], "title": item["title"]} for item in available(state, cur, today)
            if item["id"] not in before]


# --- the brief -----------------------------------------------------------------------

def brief(home, state, cur, pid, now):
    """Write projects/<pid>/BRIEF.md and return the project's details for the tutor.

    "given" names what the tutor made for this project in an earlier sitting (GIVEN_FILE and
    the given- data files in the project's folder), so that it is used, not made a second time
    over the files the learner is working from. The engine never writes or changes those files.
    """
    project = cur.project(pid)
    today = clock.today(state.get("settings"), now)
    item = _listed(state, cur, pid, today)
    _refuse_locked(cur, project, item)

    folder = "%s/%s" % (PROJECTS_DIR, pid)
    required = [{"id": cid, "title": cur.meta(cid)["title"]} for cid in project["required_concepts"]]
    path = store.write_text(home, folder + "/" + BRIEF_FILE,
                            _brief_text(cur, project, required, folder, today))
    return {"id": pid, "title": project["title"], "domain": project["domain"],
            "description": project["description"],
            "learning_objectives": project["learning_objectives"],
            "required_concepts": required, "status": item["status"],
            "pass_score": C.PROJECT_PASS_SCORE,
            "folder": folder, "brief_path": path, "given": _given_files(home, folder), "dirty": [path]}


def _given_files(home, folder):
    """Paths (relative to home) of the given material already in a project's folder, the note first."""
    try:
        names = os.listdir(os.path.join(home, *folder.split("/")))
    except OSError:
        return []
    found = sorted((name for name in names
                    if (name == GIVEN_FILE or name.lower().startswith(GIVEN_PREFIX))
                    and os.path.isfile(os.path.join(home, *(folder.split("/") + [name])))),
                   key=lambda name: (name != GIVEN_FILE, name))
    return ["%s/%s" % (folder, name) for name in found[:GIVEN_SHOWN]]


def _brief_text(cur, project, required, folder, today):
    """The text of BRIEF.md: the task, what the work should show, the concepts it draws on, how
    to submit and how it is assessed."""
    lines = ["# Project: %s" % project["title"], "",
             "%s · project %s · brief written %s"
             % (_domain_name(cur, project["domain"]), project["id"], today.isoformat()), "",
             "## The task", "", project["description"], "",
             "## What your work should show", ""]
    lines += ["- " + text for text in project["learning_objectives"]]
    lines += ["", "## Concepts it draws on", ""]
    lines += ["- %s (%s)" % (concept["title"], concept["id"]) for concept in required]
    lines += ["", "## How to submit", "",
              "Put your work in this folder (`%s/` inside your Etta folder) or attach the files in the chat, "
              "then tell Etta it is ready to review. Any format is fine: a typed write-up, a photo of "
              "handwritten pages, a PDF, a spreadsheet, code." % folder,
              "",
              "If the task speaks of data, a table, a catalog, measurements or a formula that is supplied or "
              "given to you, ask Etta for it before you start. Etta saves it in this folder with a note, "
              "`%s`, that lists the files, the formulas and the constants to use. Supplied data are simulated "
              "from the model the project is about; they are not real measurements." % GIVEN_FILE,
              "", "## How it is assessed", "",
              "Etta reads your work against the points above and gives a score out of 100 with written "
              "feedback, saved in this folder. %d or more is a pass. You can revise and resubmit as often "
              "as you like. A project never changes your concept mastery or your review schedule."
              % C.PROJECT_PASS_SCORE, ""]
    return "\n".join(lines)


# --- recording an evaluation ------------------------------------------------------------

def record(home, state, cur, pid, result, now):
    """Save the tutor's evaluation of a project submission.

    Writes projects/<pid>/feedback-<date>.md (with the corrections and next
    steps when given) and, beside it, projects/<pid>/evaluation-<date>.json (the
    cleaned result, for a replay), adds the submission to the project's journal, gives
    PROJECT_XP on the first pass, adds the named patterns to those concepts'
    mistakes and checks badges. Mastery, windows and schedules are never touched.
    """
    from . import gamify   # imported here so listing/brief work without it

    project = cur.project(pid)
    today = clock.today(state.get("settings"), now)
    _refuse_locked(cur, project, _listed(state, cur, pid, today))
    cut = _cut_to_fit(result)
    result = _checked_result(cur, result)
    date = today.isoformat()

    previous = _records(state).get(pid) or {}
    saved_earlier = _same_as_newest(home, pid, previous, result)
    if saved_earlier:
        return _already_recorded(project, previous, result, saved_earlier, cut)
    attempts = int(previous.get("attempts") or 0) + 1
    passed_now = result["score"] >= C.PROJECT_PASS_SCORE
    passed = passed_now or previous.get("status") == "passed"
    best = max(result["score"], int(previous.get("score") or 0))

    # E_BUSY before the review's two files are written, not after: files left by a refused
    # save would take the date's name, and the repeated review would be saved under another.
    store.refuse_if_stale(home, state)
    stem = _free_stem(home, pid, previous, date, attempts)
    name = "feedback-%s.md" % stem
    evaluation_name = "evaluation-%s.json" % stem
    folder = "%s/%s" % (PROJECTS_DIR, pid)
    feedback_path = store.write_text(home, "%s/%s" % (folder, name),
                                     _feedback_text(cur, project, result, date, attempts, passed_now))
    try:
        evaluation_path = store.write_text(home, "%s/%s" % (folder, evaluation_name),
                                           _evaluation_text(pid, date, attempts, name, result))
    except EttaError:
        _take_back(home, [feedback_path])
        raise

    for entry in result["patterns"]:
        _add_mistake(state, entry, project["title"], name, date)

    submission = _journal_entry(result, date, passed_now, name)
    journal = [entry for entry in previous.get("submissions") or [] if isinstance(entry, dict)]
    state.setdefault("projects", {})[pid] = {
        "status": "passed" if passed else "submitted",
        "score": best, "date": date, "attempts": attempts,
        "submissions": ([submission] + journal)[:C.SUBMISSIONS_KEPT]}

    xp_state = state.setdefault("xp", {})
    level_before = gamify.level(xp_state.get("total", 0))
    xp = []
    rewarded = xp_state.setdefault("projects", [])
    if passed_now and pid not in rewarded:
        given = gamify.award(state, C.PROJECT_XP, "Project passed: %s" % project["title"], today)
        rewarded.append(pid)
        if given:
            xp.append(given)
    gamify.touch_streak(state, today)
    level_after = gamify.level(xp_state.get("total", 0))
    badges = gamify.check_badges(state, cur, today, event={"type": "project", "project": pid})

    payload = {"project": pid, "score": result["score"], "passed": passed_now, "attempt": attempts,
               "patterns": [{"concept_id": p["concept_id"], "pattern": p["pattern"]} for p in result["patterns"]],
               "files": result["files"], "evaluation": evaluation_name}
    if badges:
        payload["badges"] = [badge["id"] for badge in badges]
    try:
        saved = store.commit(home, state, "project_record", payload, now)
    except EttaError:
        # A save that never reached the history leaves no page behind: sent again, the review
        # then takes the same names. One that did reach it is recorded, and keeps its files.
        if not _in_history(home, pid, evaluation_name):
            _take_back(home, [feedback_path, evaluation_path])
        raise

    out = {"project": {"id": pid, "title": project["title"]},
           "score": result["score"], "passed": passed_now, "pass_score": C.PROJECT_PASS_SCORE,
           "status": state["projects"][pid]["status"], "attempts": attempts,
           "xp": xp, "feedback_path": feedback_path, "evaluation_path": evaluation_path,
           "patterns_recorded": len(result["patterns"]),
           "say": _say(result["score"], passed_now, xp),
           "dirty": [feedback_path, evaluation_path] + saved["dirty"]}
    if level_after != level_before:
        out["level"] = level_after
    if badges:
        out["badges"] = badges
    if cut:
        out["warnings"] = [_cut_warning(cut)]
    return out


def _same_as_newest(home, pid, previous, result):
    """The feedback file's name of the project's newest review when `result` (checked and
    cleaned) is that review's own result; else None. The journal entry says so by the digest
    it keeps of its result (result_digest), saved with the review, so the answer is the same
    in a folder that does not hold the project's files (a working copy, or a folder imported
    from an export of one). An entry without a digest (a review saved before 1.16) is known
    by its evaluation file, where the folder holds it.

    A review whose save failed after its line reached the history is recorded all the same,
    and the tutor, told that the save failed, sends it again; so does a tutor that kept a
    result to record in a later sitting when it had been recorded after all. Counting that
    as another attempt would put the same review in the journal twice. Only the newest
    review is compared, and never during a replay: there the same result from another
    device is that device's own review."""
    if store.replaying() is not None:
        return None
    journal = [entry for entry in previous.get("submissions") or [] if isinstance(entry, dict)]
    name = journal[0].get("feedback") if journal else None
    if not isinstance(name, str) or not (name.startswith("feedback-") and name.endswith(".md")):
        return None
    digest = journal[0].get("digest")
    if isinstance(digest, str) and digest:
        return name if digest == result_digest(result) else None
    kept = read_evaluation(home, pid, "evaluation-%s.json" % name[len("feedback-"):-len(".md")])
    return name if kept is not None and kept == result else None


def result_digest(result):
    """The SHA-256, as hex text, of a result as _checked_result cleaned it: what a journal
    entry keeps under "digest", and what says that a result sent again is that review's own."""
    text = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _already_recorded(project, previous, result, feedback_name, cut):
    """record's reply for a review that is in the record already (_same_as_newest): the saved
    review's score, files and attempt number, no XP, nothing written, and "already_recorded"."""
    pid = project["id"]
    folder = "%s/%s" % (PROJECTS_DIR, pid)
    passed = result["score"] >= C.PROJECT_PASS_SCORE
    out = {"project": {"id": pid, "title": project["title"]},
           "score": result["score"], "passed": passed, "pass_score": C.PROJECT_PASS_SCORE,
           "status": previous.get("status"), "attempts": int(previous.get("attempts") or 0),
           "xp": [], "feedback_path": "%s/%s" % (folder, feedback_name),
           "evaluation_path": "%s/evaluation-%s.json" % (folder, feedback_name[len("feedback-"):-len(".md")]),
           "patterns_recorded": len(result["patterns"]),
           "say": "This review is already in the record, saved earlier: %s Nothing was recorded a second time."
                  % _say(result["score"], passed, []),
           "dirty": [], "already_recorded": True}
    if cut:
        out["warnings"] = [_cut_warning(cut)]
    return out


def _in_history(home, pid, evaluation_name):
    """Whether the newest day file of the history holds a project_record event of this project
    that names this evaluation file: the review's save got as far as its history line."""
    paths = store.history_paths(home)
    return any(event.get("type") == "project_record" and isinstance(event.get("payload"), dict)
               and event["payload"].get("project") == pid and event["payload"].get("evaluation") == evaluation_name
               for event in (store.events_in(paths[-1]) if paths else []))


def _take_back(home, paths):
    """Remove the files a review wrote before its save failed. Best effort: the failure that
    is reported is the save's own, and a file that cannot be removed only stays."""
    for path in paths:
        try:
            store.remove_file(home, path)
        except EttaError:
            pass


def _journal_entry(result, date, passed_now, feedback_name):
    """One line of a project's journal: the date, score, "pass" or "revise", the feedback
    file's name, when the review named a strength, the first one as the headline, and the
    digest of the result (result_digest), by which the same result sent again is known."""
    submission = {"date": date, "score": result["score"], "status": PASS if passed_now else REVISE,
                  "feedback": feedback_name}
    if result["strengths"]:
        submission["headline"] = _clip(result["strengths"][0], HEADLINE_MAX_CHARS)
    submission["digest"] = result_digest(result)
    return submission


def _cut_warning(cut):
    """The reply's warning that names the texts saved cut (`cut` is what _cut_to_fit found)."""
    return ("Cut to fit, each ending in an ellipsis in the saved feedback: %s. The summary keeps %d characters "
            "and every other entry %d characters. Give the learner the rest of each in the chat; do not record "
            "again for this, since that would count as another review."
            % (", ".join(cut), SUMMARY_MAX_CHARS, LINE_MAX_CHARS))


def _free_stem(home, pid, previous, date, attempt):
    """What follows "feedback-" and "evaluation-" in the names of this review's files.

    The date alone, or "<date>-<attempt>" (counting on from there if need be) when the date
    alone is taken, so that a review never writes over an earlier one's files. The date is
    taken when the review before this one has it (a second review on the same day), when the
    journal names a feedback file with it, or when such a file is in the project's folder:
    the learner's date can come round again after a change of time zone, and a folder can
    hold reviews that an older copy of the record does not know.
    """
    folder = os.path.join(home, PROJECTS_DIR, pid)
    named = set(entry.get("feedback") for entry in previous.get("submissions") or []
                if isinstance(entry, dict))
    stem, number = date, attempt
    while (previous.get("date") == stem or "feedback-%s.md" % stem in named
           or os.path.lexists(os.path.join(folder, "feedback-%s.md" % stem))
           or os.path.lexists(os.path.join(folder, "evaluation-%s.json" % stem))):
        stem = "%s-%d" % (date, number)
        number += 1
    return stem


def _say(score, passed, xp):
    """One or two sentences for the learner: the score, whether it is a pass, and the XP given."""
    if not passed:
        return ("%d out of 100 - not a pass yet (%d needed). Revise with the feedback and resubmit "
                "whenever you like; your concept progress is unchanged." % (score, C.PROJECT_PASS_SCORE))
    text = "%d out of 100 - a pass (%d needed)." % (score, C.PROJECT_PASS_SCORE)
    if xp:
        text += " +%d XP." % sum(item["amount"] for item in xp)
    return text


def _feedback_text(cur, project, result, date, attempt, passed):
    """The text of the feedback file. A section appears only when the result has something for it."""
    verdict = "Passed" if passed else "Not passed yet"
    lines = ["# Feedback: %s" % project["title"], "",
             "%s · attempt %d" % (date, attempt), "",
             "**Score: %d out of 100 - %s** (passing score %d)" % (result["score"], verdict, C.PROJECT_PASS_SCORE),
             "", "## Summary", "", result["summary"], ""]
    for heading, items in (("Strengths", result["strengths"]), ("To improve", result["improvements"])):
        if items:
            lines += ["## " + heading, ""] + ["- " + text for text in items] + [""]
    if result["corrections"]:
        lines += ["## Corrections", ""]
        for fix in result["corrections"]:
            line = "- "
            if fix["where"]:
                line += "**%s:** " % fix["where"]
            line += "you wrote %s; it should be %s" % (fix["wrong"], fix["right"])
            lines.append(line)
        lines.append("")
    if result["next_steps"]:
        lines += ["## Next steps", ""]
        lines += ["%d. %s" % (n, text) for n, text in enumerate(result["next_steps"], 1)] + [""]
    if result["patterns"]:
        lines += ["## Patterns to watch", ""]
        for entry in result["patterns"]:
            line = "- %s: %s" % (cur.meta(entry["concept_id"])["title"], entry["pattern"])
            if entry["note"]:
                line += " - " + entry["note"]
            lines.append(line)
        lines.append("")
    required = project.get("required_concepts") or []
    if required:
        lines += ["## Earlier concepts this project used", ""]
        lines += ["- %s" % cur.meta(cid)["title"] for cid in required if cur.has(cid)] + [""]
    if result["files"]:
        lines += ["## Files reviewed", ""] + ["- " + name for name in result["files"]] + [""]
    if not passed:
        lines += ["You can revise and resubmit as often as you like.", ""]
    return "\n".join(lines)


def _evaluation_text(pid, date, attempt, feedback_name, result):
    """The evaluation file: the cleaned result under "result", with what it belongs to."""
    body = {"app": "Etta", "kind": EVALUATION_KIND, "format": EVALUATION_FORMAT,
            "project": pid, "date": date, "attempt": attempt, "feedback": feedback_name,
            "result": result}
    return json.dumps(body, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def read_evaluation(folder, pid, name):
    """The result kept in <folder>/projects/<pid>/<name> by an earlier `record`, or None.

    `folder` is an Etta home, or any folder holding a copy of its projects/ files (a
    sitting set aside for replay). `name` is the file name a project_record event
    names under "evaluation". The result is in the form `record` accepts, so recording
    it again gives the same feedback, journal entry and patterns. None when the file is
    missing or unreadable, is not an Etta project evaluation for this project, or has a
    newer format than this skill reads (a project record from before evaluation files
    existed has none).
    """
    if not _plain_name(pid) or not _plain_name(name) or not str(name).endswith(".json"):
        return None
    path = os.path.join(folder, PROJECTS_DIR, pid, name)
    try:
        with open(path, "rb") as handle:
            body = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(body, dict) or body.get("app") != "Etta" or body.get("kind") != EVALUATION_KIND:
        return None
    version = body.get("format")
    if not isinstance(version, int) or isinstance(version, bool) or not 1 <= version <= EVALUATION_FORMAT:
        return None
    if body.get("project") != pid or not isinstance(body.get("result"), dict):
        return None
    return body["result"]


def _plain_name(text):
    """A single file or folder name: text with no separator, not hidden, not "." or ".."."""
    return (isinstance(text, str) and bool(text) and "/" not in text and "\\" not in text
            and not text.startswith("."))


def _add_mistake(state, entry, project_title, feedback_name, date):
    """Put one project pattern at the front of the concept's mistakes. Only `mistakes` changes."""
    row = store.row(state, entry["concept_id"])
    mistake = {"date": date,
               "q": _clip("Project: " + project_title, C.MISTAKE_Q_MAX_CHARS),
               "a": "(project work)",
               "correct": _clip("(see %s)" % feedback_name, C.MISTAKE_ANSWER_MAX_CHARS),
               "pattern": entry["pattern"],
               "note": entry["note"] or None}
    row["mistakes"] = store.merge_mistakes([mistake], row["mistakes"])
    store.set_row(state, entry["concept_id"], row)


# --- checking the tutor's result ---------------------------------------------------------

def _checked_result(cur, result):
    """A cleaned copy of `result`, or E_BAD_RESULT listing everything wrong with it.

    Each part is checked by its own function below, in the order the problems are listed:
    score, summary, the three lists of plain strings, next steps, corrections, patterns.
    """
    if not isinstance(result, dict):
        raise EttaError("E_BAD_RESULT", "The project result must be a JSON object.", RESULT_FIX)
    problems = []

    score = _checked_score(result.get("score"), problems)

    summary = _one_paragraph(result.get("summary"), SUMMARY_MAX_CHARS)
    if not summary:
        problems.append("summary is missing: say in a few sentences how the work did")

    strengths, improvements, files = _checked_lists(result, problems)
    next_steps = _checked_next_steps(result.get("next_steps"), problems)
    corrections = _checked_corrections(result.get("corrections"), problems)
    patterns = _checked_patterns(cur, result.get("patterns"), problems)

    if problems:
        raise EttaError("E_BAD_RESULT", "The project result has problems: " + "; ".join(problems) + ".", RESULT_FIX)
    return {"score": score, "summary": summary, "strengths": strengths,
            "improvements": improvements, "next_steps": next_steps, "corrections": corrections,
            "patterns": patterns, "files": files}


def _checked_score(score, problems):
    """The score as a whole number of points out of 100, rounded half up (0 when it is not
    a usable number, which is added to `problems`)."""
    if isinstance(score, bool) or not isinstance(score, (int, float)) \
            or (isinstance(score, float) and not math.isfinite(score)):
        problems.append("score must be a number from 0 to 100")
        score = 0
    elif not 0 <= score <= 100:
        # A whole number of a thousand digits is a number too, and no float can hold it:
        # it is named by its length, and nothing is rounded from it (C127).
        shown = repr(score) if len(repr(score)) <= SCORE_SHOWN_MAX_CHARS else "of %d digits" % len(str(abs(score)))
        problems.append("score %s is outside 0 to 100" % shown)
        score = 0
    elif 0 < score < 1:
        # The older app mixed up 0-1 and 0-100 scores; refuse the ambiguous case.
        problems.append("score %r looks like a fraction; give points out of 100 (82, not 0.82)" % (score,))
    return int(math.floor(score + 0.5))


def _checked_lists(result, problems):
    """(strengths, improvements, files) of a result, cleaned. Each must be a list of
    strings (or absent); file entries keep only the file's name."""
    lists = {}
    for key in ("strengths", "improvements", "files"):
        value = result.get(key)
        if value is None:
            value = []
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            problems.append("%s must be a list of strings" % key)
            value = []
        lists[key] = value
    strengths = _lines(lists["strengths"], LINE_MAX_CHARS)
    improvements = _lines(lists["improvements"], LINE_MAX_CHARS)
    # File names only, never where they sit on the learner's computer.
    files = _lines([os.path.basename(name.replace("\\", "/").rstrip("/")) for name in lists["files"]],
                   FILE_NAME_MAX_CHARS)
    # A list over its limit is refused, not cut: what the learner reads must be all that was said.
    for key, items in (("strengths", strengths), ("improvements", improvements), ("files", files)):
        if len(items) > LIST_MAX_ITEMS:
            problems.append(_too_many(key, len(items)))
    return strengths, improvements, files


def _checked_next_steps(raw_steps, problems):
    """The next steps, cleaned: at most NEXT_STEPS_MAX strings ([] when absent or refused)."""
    next_steps = []
    if raw_steps is not None:
        if not isinstance(raw_steps, list) or not all(isinstance(item, str) for item in raw_steps):
            problems.append("next_steps must be a list of strings")
        else:
            next_steps = _lines(raw_steps, LINE_MAX_CHARS)
            if len(next_steps) > NEXT_STEPS_MAX:
                problems.append("next_steps has %d entries; give at most %d" % (len(next_steps), NEXT_STEPS_MAX))
    return next_steps


def _checked_corrections(raw_fixes, problems):
    """The corrections, cleaned: [{"where", "wrong", "right"}], each needing both what was
    wrong and what is right. The limit counts the entries as sent, the refused ones too."""
    corrections = []
    if raw_fixes is None:
        raw_fixes = []
    if not isinstance(raw_fixes, list):
        problems.append("corrections must be a list")
        raw_fixes = []
    for n, entry in enumerate(raw_fixes, 1):
        if not isinstance(entry, dict) or not all(entry.get(key) is None or isinstance(entry.get(key), str)
                                                  for key in ("where", "wrong", "right")):
            problems.append('corrections[%d] must be {"where", "wrong", "right"} (text)' % n)
            continue
        fix = {key: _clip(" ".join(str(entry.get(key) or "").split()), LINE_MAX_CHARS)
               for key in ("where", "wrong", "right")}
        if not fix["wrong"] or not fix["right"]:
            problems.append("corrections[%d] needs both what was wrong and what is right" % n)
            continue
        corrections.append(fix)
    if len(raw_fixes) > LIST_MAX_ITEMS:
        problems.append(_too_many("corrections", len(raw_fixes)))
    return corrections


def _checked_patterns(cur, raw_patterns, problems):
    """The patterns to watch, cleaned: [{"concept_id", "pattern", "note"}], each naming a
    concept of this curriculum and a label that grading.sanitize_pattern accepts."""
    patterns = []
    if raw_patterns is None:
        raw_patterns = []
    if not isinstance(raw_patterns, list):
        problems.append("patterns must be a list")
        raw_patterns = []
    for n, entry in enumerate(raw_patterns, 1):
        if not isinstance(entry, dict):
            problems.append("patterns[%d] must be an object" % n)
            continue
        cid = entry.get("concept_id")
        label = grading.sanitize_pattern(entry.get("pattern"))
        if not cur.has(cid):
            problems.append("patterns[%d]: there is no concept %r" % (n, cid))
        if label is None:
            problems.append("patterns[%d]: pattern is empty" % n)
        patterns.append({"concept_id": cid, "pattern": label,
                         "note": _clip(_one_paragraph(entry.get("note"), C.MISTAKE_NOTE_MAX_CHARS),
                                       C.MISTAKE_NOTE_MAX_CHARS)})
    return patterns


def _cut_to_fit(result):
    """The names of the texts of a result that are longer than the feedback keeps (the summary
    over SUMMARY_MAX_CHARS, a strength, improvement, next step or part of a correction over
    LINE_MAX_CHARS), as "summary", "strengths[2]", "corrections[1].wrong": `record` saves them
    cut, and says so in its reply instead of cutting without a word. Measured as they are
    cleaned in _checked_result; anything of the wrong type is that function's to refuse."""
    if not isinstance(result, dict):
        return []
    cut = []
    if len(_one_paragraph(result.get("summary"), None)) > SUMMARY_MAX_CHARS:
        cut.append("summary")
    for key in ("strengths", "improvements", "next_steps"):
        items = result.get(key) if isinstance(result.get(key), list) else []
        kept = [" ".join(item.split()) for item in items if isinstance(item, str) and item.split()]
        cut.extend("%s[%d]" % (key, n) for n, item in enumerate(kept, 1) if len(item) > LINE_MAX_CHARS)
    fixes = result.get("corrections") if isinstance(result.get("corrections"), list) else []
    for n, entry in enumerate(fixes, 1):
        if isinstance(entry, dict):
            cut.extend("corrections[%d].%s" % (n, key) for key in ("where", "wrong", "right")
                       if isinstance(entry.get(key), str) and len(" ".join(entry[key].split())) > LINE_MAX_CHARS)
    return cut


def _one_paragraph(text, limit):
    """Text with runs of spaces collapsed and blank lines removed, clipped to `limit` (not
    clipped when `limit` is None)."""
    if not isinstance(text, str):
        return ""
    lines = [" ".join(line.split()) for line in text.splitlines()]
    whole = "\n".join(line for line in lines if line)
    return whole if limit is None else _clip(whole, limit)


def _lines(items, limit):
    """`items` with spaces collapsed, each clipped to `limit`, the empty ones left out."""
    cleaned = [_clip(" ".join(item.split()), limit) for item in items]
    return [item for item in cleaned if item]


def _too_many(key, count):
    """The problem for a list with more than LIST_MAX_ITEMS entries, with what to do about it."""
    fix = ("name the main ones and say in the summary how many more you read" if key == "files"
           else "merge related ones, or put the rest in the summary")
    return "%s has %d entries; give at most %d (%s)" % (key, count, LIST_MAX_ITEMS, fix)


def _clip(text, limit):
    """`text` cut to `limit` characters, ending in an ellipsis when something was cut."""
    text = text or ""
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


# --- small helpers -------------------------------------------------------------------------

def _records(state):
    """{project id: record} from the state, without anything that is not a record."""
    records = state.get("projects")
    return {pid: rec for pid, rec in records.items() if isinstance(rec, dict)} if isinstance(records, dict) else {}


def _listed(state, cur, pid, today):
    """The project's entry in `listing`, or E_UNKNOWN_PROJECT."""
    for item in listing(state, cur, today):
        if item["id"] == pid:
            return item
    raise EttaError("E_UNKNOWN_PROJECT", "There is no project with id %r." % (pid,),
                    "List the projects with: project list.")


def _refuse_locked(cur, project, item):
    """E_PROJECT_LOCKED, naming the concepts still to complete, when `item` is locked."""
    if item["status"] != "locked":
        return
    names = ", ".join(item["missing"])
    more = item["n_missing"] - len(item["missing"])
    if more > 0:
        names += " and %d more" % more
    raise EttaError("E_PROJECT_LOCKED",
                    '"%s" opens once these concepts are completed: %s.' % (project["title"], names),
                    "Work on those concepts first; `project list` shows which projects are open.")


def _domain_name(cur, domain):
    """The subject's display name (made from its key for a subject the curriculum does not list)."""
    for entry in cur.domains():
        if entry["domain"] == domain:
            return entry["display_name"]
    return str(domain).replace("_", " ").title()
