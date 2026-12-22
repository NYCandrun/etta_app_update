"""Folders that are damaged, out of date or in the way: what open, status, doctor, rebuild and
the next saved change do with each."""

import datetime
import json
import os
import shutil

from lockkit import oldexport
from lockkit.play import scenario
from lockkit.quizkit import choices

from ._common import steady, study_day
from .s50_views import PARABOLA


def master(t, days=3):
    """A folder with a few days of study in it, to be copied and damaged. Returns its path."""
    t.begin("Master", profile={"name": "Pia"})
    learner = steady("Pia")
    for n in range(0, days):
        study_day(t, learner, n, hour=16, views=False)
    t.ok("status")
    return t.home


def copy_of(t, source, name):
    """A copy of the master folder under another name, made the current folder."""
    t.copy(source, t.folder(name), "the scenario copied the master folder to %s" % name)
    return t.use(name)


def look(t, change=True):
    """What a tutor would run on a folder that may be damaged; then one saved change and a
    second look, to see what the save repaired."""
    root = os.path.dirname(t.home)
    t.run("open", "--root", root, home=False)
    t.run("status")
    t.run("doctor")
    t.run("session")
    t.run("rebuild")
    if change:
        t.run("note", "--file", t.write("Checked the folder today.", "checked.txt"))
        t.run("status")
        t.run("doctor")
        t.run("rebuild")


def history_files(t):
    found = []
    for folder, folders, names in os.walk(t.inside("history")):
        folders.sort()
        found += [os.path.join(folder, name) for name in sorted(names) if name.endswith(".jsonl")]
    return found


def backup_files(t):
    return [t.inside("backups", name) for name in t.listdir(t.inside("backups"))]


@scenario("damage: the state file missing or damaged")
def state_missing_or_damaged(t):
    """state.json missing, cut short, changed by hand or empty, with fewer and fewer other
    copies left to recover from: its .bak, the daily backups, the history, nothing."""
    source = master(t)

    copy_of(t, source, "No state")
    t.remove(t.inside("state.json"))
    look(t)

    copy_of(t, source, "Cut short")
    whole = t.read(t.inside("state.json"))
    t.put(t.inside("state.json"), whole[:len(whole) // 2], note="the scenario cut state.json in half")
    look(t)

    copy_of(t, source, "Edited by hand")
    t.change_json(t.inside("state.json"), lambda state: state["xp"].update(total=99999),
                  "the scenario changed the XP in state.json without its checksum")
    look(t)

    copy_of(t, source, "Empty state")
    t.put(t.inside("state.json"), "", note="the scenario emptied state.json")
    t.put(t.inside("state.json.bak"), "[]", note="the scenario wrote a list into state.json.bak")
    look(t)

    copy_of(t, source, "Backups only")
    t.remove(t.inside("state.json"))
    t.remove(t.inside("state.json.bak"))
    look(t)

    copy_of(t, source, "Oldest backup only")
    t.remove(t.inside("state.json"))
    t.remove(t.inside("state.json.bak"))
    for path in backup_files(t)[1:]:
        t.remove(path)
    look(t)

    copy_of(t, source, "History only")
    t.remove(t.inside("state.json"))
    t.remove(t.inside("state.json.bak"))
    t.remove(t.inside("backups"))
    look(t)

    copy_of(t, source, "Nothing left")
    for name in ("state.json", "state.json.bak", "backups", "history"):
        t.remove(t.inside(name))
    look(t)
    t.run("init", "--utc-offset", 0)                                        # never over what is left of a record
    t.run("rebuild", "--apply")
    t.run("export")

    copy_of(t, source, "History without its start")
    for name in ("state.json", "state.json.bak", "backups"):
        t.remove(t.inside(name))
    t.remove(history_files(t)[0])
    look(t)
    t.run("init", "--utc-offset", 0)


@scenario("damage: the marker, the history and the versions")
def marker_history_versions(t):
    """The marker file missing or from a newer version; a state in a newer data format and in
    one from an earlier version; holes, repeats and unreadable lines in the history; a
    snapshot older than the history; and records from another curriculum."""
    source = master(t)

    copy_of(t, source, "No marker")
    t.remove(t.inside("etta.json"))
    look(t)

    copy_of(t, source, "No marker, no state")
    t.remove(t.inside("etta.json"))
    t.remove(t.inside("state.json"))
    look(t)

    copy_of(t, source, "Marker only")
    for name in t.listdir(t.home):
        if name != "etta.json":
            t.remove(t.inside(name))
    look(t)

    copy_of(t, source, "Marker is not JSON")
    t.put(t.inside("etta.json"), "this is not a marker\n")
    look(t)

    copy_of(t, source, "Newer marker")
    t.change_json(t.inside("etta.json"), lambda marker: marker.update(schema_version=3),
                  "the scenario set the marker's data format to 3")
    look(t)
    t.run("export")
    t.run("quiz", "status")

    copy_of(t, source, "Newer state")
    state = t.read_json(t.inside("state.json"))
    state["schema_version"] = 3
    t.put(t.inside("state.json"), oldexport.state_text(state), note="the scenario set the state's data format to 3")
    look(t)

    copy_of(t, source, "Older state")
    for name in ("state.json", "state.json.bak"):
        state = t.read_json(t.inside(name))
        state["schema_version"] = 1
        t.put(t.inside(name), oldexport.state_text(state), note="the scenario set the data format of %s to 1" % name)
    look(t)
    t.run("init", "--utc-offset", 0)                                        # never over a record that is kept
    t.run("export")
    t.run("quiz", "status")

    copy_of(t, source, "Hole in the history")
    days = history_files(t)
    t.remove(days[1] if len(days) > 2 else days[0], "the scenario removed a middle day of the history")
    look(t, change=False)
    t.run("rebuild", "--apply")
    look(t)

    copy_of(t, source, "Snapshot behind")
    backups = backup_files(t)
    old = t.read(backups[0])
    for name in ("state.json", "state.json.bak"):
        t.put(t.inside(name), old, note="the scenario put the oldest backup in place of %s" % name,
              mtime=t.clock - datetime.timedelta(days=5))
    look(t)

    copy_of(t, source, "Snapshot behind a hole")
    backups = backup_files(t)
    old = t.read(backups[0])
    for name in ("state.json", "state.json.bak"):
        t.put(t.inside(name), old, note="the scenario put the oldest backup in place of %s" % name,
              mtime=t.clock - datetime.timedelta(days=5))
    for path in backups:
        t.remove(path)
    days = history_files(t)
    t.remove(days[1] if len(days) > 2 else days[0], "the scenario removed a middle day of the history")
    look(t, change=False)
    t.run("rebuild", "--apply")
    look(t)

    copy_of(t, source, "Lines repeated and unreadable")
    last = history_files(t)[-1]
    lines = t.read(last).splitlines()
    t.put(last, "\n".join(lines + [lines[-1], "{this line was cut sho", "", "[1, 2, 3]", "\"words\""]) + "\n",
          note="the scenario repeated the last history line and added lines that cannot be read")
    look(t)

    copy_of(t, source, "Rebuild differs")
    state = t.read_json(t.inside("state.json"))
    state["xp"]["total"] += 500
    state["learner"]["name"] = "Someone else"
    first_row = sorted(state["concepts"])[0]
    state["concepts"][first_row]["mastery"] = 0.123
    for name in ("state.json", "state.json.bak"):
        t.put(t.inside(name), oldexport.state_text(state), note="the scenario wrote a %s that differs from the history" % name)
    t.ok("rebuild")
    t.ok("status")
    t.ok("rebuild", "--apply")
    t.ok("rebuild")
    t.ok("status")
    t.ok("doctor")

    copy_of(t, source, "Older curriculum")
    state = t.read_json(t.inside("state.json"))
    state["curriculum"] = {"id": "astrolabe-421", "version": 3}
    state["concepts"]["old_concept_007"] = dict(state["concepts"][first_row])
    for name in ("state.json", "state.json.bak"):
        t.put(t.inside(name), oldexport.state_text(state), note="the scenario wrote a %s from an older curriculum" % name)
    look(t)
    t.ok("progress")
    t.ok("dashboard")
    t.ok("export")

    copy_of(t, source, "Newer curriculum")
    state = t.read_json(t.inside("state.json"))
    state["curriculum"] = {"id": "etta-unified", "version": 9}
    state["concepts"]["future_001"] = dict(state["concepts"][first_row])
    for name in ("state.json", "state.json.bak"):
        t.put(t.inside(name), oldexport.state_text(state), note="the scenario wrote a %s from a newer curriculum" % name)
    look(t)


@scenario("damage: locks, leftovers and things in the way")
def locks_leftovers_in_the_way(t):
    """A lock file left by a command that was cut short (old) and one that is fresh; leftover
    temporary files; a folder where a file belongs and a file where a folder belongs; quiz
    records that are missing or unreadable; and paths that are not an Etta folder at all."""
    source = master(t)

    copy_of(t, source, "Old lock")
    t.put(t.inside(".etta-lock"), "4242 0011223344556677\n", note="the scenario left a lock file from long ago")
    t.ok("status")
    t.ok("doctor")
    t.ok("note", "--file", t.write("Saved past an abandoned lock.", "lock.txt"))
    t.ok("status")

    copy_of(t, source, "Fresh lock")
    t.put(t.inside(".etta-lock"), "999 8899aabbccddeeff\n", note="the scenario made a lock file as another command would")
    t.box.live.add(t.box.rel(t.inside(".etta-lock")))
    t.ok("status")                                                          # reading needs no lock
    t.ok("doctor")
    t.refused("E_BUSY", "note", "--file", t.write("Not saved while the lock is held.", "busy.txt"))
    t.refused("E_BUSY", "set", "route", "direct")
    t.refused("E_BUSY", "lesson", "start", "alg_001")
    quiz_file = t.write(choices(t.new_sheet(), 5, transfers=1))
    t.run("quiz", "new", "alg_001", "--kind", "review", "--file", quiz_file)
    t.run("export")
    t.run("dashboard")
    t.box.live.discard(t.box.rel(t.inside(".etta-lock")))
    t.remove(t.inside(".etta-lock"), "the other command finished: its lock file is gone")
    t.ok("note", "--file", t.write("Saved once the lock was gone.", "free.txt"))
    t.ok("status")

    copy_of(t, source, "Leftovers")
    t.put(t.inside("state.json.4242-0a1b2c3d.tmp"), "{\"half\": \"written\"", note="the scenario left a temporary file")
    t.put(t.inside("history", "2031-03", "2031-03-03.jsonl.77-ffeeddcc.tmp"), "{}\n")
    t.put(t.inside(".etta-probe.tmp"), "probe\n")
    t.put(t.inside("quizzes", "notes-of-my-own.txt"), "A file the learner put here.\n")
    look(t)
    t.ok("export")

    copy_of(t, source, "Things in the way")
    for name in ("dashboard.html", "PROGRESS.md"):
        t.remove(t.inside(name))
        t.make_folder(t.box.rel(t.inside(name)))
    t.run("dashboard")
    t.run("status")
    t.run("note", "--file", t.write("A change while the views cannot be written.", "views.txt"))
    t.run("doctor")
    t.remove(t.inside("lessons"))
    t.put(t.inside("lessons"), "a file where the lessons folder belongs\n")
    t.run("lesson", "done", "alg_001", "--notes-file", t.write("# Notes\n", "notes.md"))
    t.remove(t.inside("charts"))
    t.put(t.inside("charts"), "a file where the charts folder belongs\n")
    t.run("chart", "--file", t.write({"funcs": [{"expr": "x"}]}), "--name", "line")
    t.run("status")

    copy_of(t, source, "Backup in the way")
    t.remove(t.inside("state.json.bak"))
    t.make_folder(t.box.rel(t.inside("state.json.bak")))
    t.run("note", "--file", t.write("A change while the .bak cannot be written.", "bak.txt"))
    t.run("status")
    t.run("doctor")

    copy_of(t, source, "Quiz records gone")
    records = []
    for folder, folders, names in os.walk(t.inside("quizzes")):
        folders.sort()
        records += [os.path.join(folder, name) for name in sorted(names) if name.endswith(".json")]
    newest = records[-1]
    quiz_id = os.path.basename(newest)[:-len(".json")]
    t.put(newest, "{cut short", note="the scenario damaged the newest quiz record")
    t.run("quiz", "review", quiz_id)
    t.run("quiz", "amend", quiz_id, "--file", t.write({"q1": {"verdict": "correct", "basis": "key_error"}}))
    t.remove(records[0])
    t.run("quiz", "review", os.path.basename(records[0])[:-len(".json")])
    t.run("mistakes")
    t.run("brief", "alg_001", "--for", "review")
    t.run("doctor")
    t.run("export")
    t.run("dashboard")

    copy_of(t, source, "Pending quiz oddities")
    t.put(t.inside("pending", "quiz.json"), "[]", note="the scenario wrote a list as the pending quiz")
    t.run("status")
    t.run("quiz", "status")
    t.run("doctor")
    t.run("quiz", "discard")
    t.put(t.inside("pending", "quiz.json"), json.dumps({"quiz_id": "q-20310303-150000-alg_001"}),
          note="the scenario wrote a pending quiz with nothing in it but an id")
    t.run("status")
    t.run("quiz", "status")
    t.run("quiz", "submit", "--file", t.write({"answers": {"q1": "a"}}))
    t.run("quiz", "discard")

    # Paths that are not an Etta folder.
    nowhere = t.box.path("Nowhere", "Etta")
    for words in (("status",), ("doctor",), ("session",), ("rebuild",), ("export",), ("quiz", "status"), ("dashboard",)):
        t.run(*words, home=nowhere)
    a_file = t.put(t.box.path("a-file"), "not a folder\n")
    t.run("status", home=a_file)
    t.run("doctor", home=a_file)
    t.run("open", "--root", a_file, home=False)
    empty = t.make_folder("Empty", "Etta")
    t.run("status", home=empty)
    t.run("doctor", home=empty)
    t.run("open", "--root", t.box.path("Empty"), home=False)
    t.run("status", home=False)
    t.run("doctor", home=False)
    t.run("selfcheck", home=False)
    t.run("selfcheck", home=source)


def skill_copy(t, name):
    """A copy of the whole skill folder inside the sandbox, to be damaged. Returns the copy's
    scripts folder. The copy is recorded by what differs from the original: the engine's own
    code and data are the thing under test, not something to record."""
    skill = os.path.dirname(t.box.scripts)
    target = t.box.path("skills", name)
    shutil.copytree(skill, target, ignore=shutil.ignore_patterns("__pycache__"))
    for folder, folders, names in os.walk(target):
        # The permissions of the engine's files belong to the checkout, not to the engine.
        os.chmod(folder, 0o755)
        for found in names:
            os.chmod(os.path.join(folder, found), 0o644)
    t.did("the scenario copied the skill folder to skills/%s" % name)
    t.box.copies[t.box.rel(target)] = skill
    return os.path.join(target, "scripts")


@scenario("damage: the skill's own data")
def skill_data_damaged(t):
    """The curriculum and placement data of the skill missing or damaged (in a copy of the
    skill folder), and a learner's folder used with it."""
    source = master(t, days=1)
    views = (("status",), ("session",), ("doctor",), ("selfcheck",), ("curriculum", "validate"), ("placement", "probes"),
             ("outline", "algebra"), ("concept", "alg_001"), ("search", "energy"), ("progress",))

    whole = skill_copy(t, "whole")
    for words in views:
        t.ok(*words, scripts=whole)                                         # the copy works as the original does

    cases = (
        ("no-index", lambda data: t.remove(os.path.join(data, "curriculum", "index.json"))),
        ("index-not-json", lambda data: t.put(os.path.join(data, "curriculum", "index.json"), "{not json")),
        ("no-algebra", lambda data: t.remove(os.path.join(data, "curriculum", "algebra.json"))),
        ("algebra-cut-short", lambda data: t.put(os.path.join(data, "curriculum", "algebra.json"),
                                                 t.read(os.path.join(data, "curriculum", "algebra.json"))[:5000])),
        ("no-curriculum", lambda data: t.remove(os.path.join(data, "curriculum"))),
        ("no-placement", lambda data: t.remove(os.path.join(data, "placement.json"))),
        ("placement-not-json", lambda data: t.put(os.path.join(data, "placement.json"), "[1, 2")),
        ("placement-empty", lambda data: t.put(os.path.join(data, "placement.json"), "{}")),
    )
    for name, damage in cases:
        scripts = skill_copy(t, name)
        damage(os.path.join(os.path.dirname(scripts), "data"))
        for words in views:
            t.run(*words, scripts=scripts)
        t.run("init", "--utc-offset", 0, home=t.box.path("made-with-" + name, "Etta"), scripts=scripts)
        t.run("placement", "skip", home=t.box.path("made-with-" + name, "Etta"), scripts=scripts)


@scenario("damage: folders replaced by links that lead outside")
def links_that_lead_outside(t):
    """A folder inside the Etta folder that has been replaced by a link to a place outside it:
    the engine refuses to write through the link, and says so."""
    source = master(t, days=1)
    for name in ("lessons", "charts", "quizzes", "exports", "history", ".etta-sync", "projects"):
        copy_of(t, source, "Linked " + name.strip("."))
        outside = t.make_folder("outside", name.strip("."))
        inside = t.inside(name)
        if os.path.lexists(inside):
            t.copy(inside, os.path.join(outside, "moved"), "the scenario moved the folder %s outside" % name)
            t.remove(inside, "and removed it from the Etta folder")
        t.link(outside, inside)
        look(t, change=False)
        t.run("lesson", "start", "alg_003")
        t.run("lesson", "done", "alg_003", "--notes-file", t.write("# Notes\n\nWritten through a link.\n", "linked.md"))
        t.run("chart", "--file", t.write(PARABOLA), "--name", "linked")
        t.run("quiz", "new", "alg_003", "--kind", "standard", "--file", t.write(choices(t.new_sheet(), 10, transfers=2)))
        t.run("quiz", "status")
        t.run("quiz", "discard")
        t.run("export")
        t.run("sync", "status")
        t.run("sync", "page")
        t.run("sync", "sitting-file")
        t.run("sync", "link", "--slug", "5f0c2a1e-0000-4000-8000-00000000e77a", "--new", carry=False)
        t.run("sync", "next", "--start", "--surface", "code", carry=False)
        t.run("doctor")
        t.run("status")
