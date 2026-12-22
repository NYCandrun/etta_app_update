"""Export and import: a record carried into new folders, and every file an import refuses."""

import copy
import json
import zipfile

from lockkit import oldexport, zipkit
from lockkit.play import SECOND_TZ, scenario
from lockkit.quizkit import standard

from ._common import PROJECT_DRAFT, study_day, test_out_of, uneven
from .s50_views import PARABOLA


def fresh(t, name, init=True):
    """A new, empty learner's folder (the import's target)."""
    t.use(name)
    if init:
        t.ok("init", "--utc-offset", 0)
    return t.home


def look(t):
    for words in (("status",), ("progress",), ("mistakes",), ("badges",), ("project", "list"), ("doctor",), ("rebuild",)):
        t.ok(*words)


def a_studied_folder(t, name="Old", days=4):
    """A learner with some days of study, lesson notes, a chart, a project review and a quiz
    left in progress. Returns the folder."""
    t.begin(name, profile={"name": "Omar", "goal": "astrophysics", "target": "astrophysics"})
    learner = uneven("Omar")
    test_out_of(t, "algebra")
    for n in range(0, days):
        study_day(t, learner, n, hour=16, views=False)
    done = t.ok("lesson", "done", "trig_001", "--notes-file",
                t.write("# Angles\n\nA full turn is $2\\pi$ radians.\n", "notes.md"))
    t.notes_path = done.get("notes_path", "lessons/none.md")
    t.ok("chart", "--file", t.write(PARABOLA), "--name", "parabola")
    t.ok("note", "--file", t.write("Prefers short sessions in the evening.", "note.txt"))
    listing = t.ok("project", "list")
    open_now = [item["id"] for item in listing.get("projects") or [] if item.get("status") == "available"]
    if open_now:
        t.ok("project", "record", open_now[0], "--file", t.write(PROJECT_DRAFT))
    t.put(t.inside("projects", "my-own-work.txt"), "A file the learner put in the folder.\n")
    return t.home


@scenario("transfer: a record exported and imported into new folders", also_tz=(SECOND_TZ,))
def export_and_import(t):
    """A studied folder is exported twice (the second time with a quiz in progress), and the
    export is imported, first as a dry run and then for real, into new folders: an empty one,
    one that holds a quiz in progress, one with a file in the way, and one already used. The
    one-file JSON exports of versions 2 and 3, which were imported the same way until 1.15,
    are offered to the same folders and refused in each: nothing but a zip is read."""
    old = a_studied_folder(t)
    first = t.ok("export")
    quiz = standard(t.new_sheet())
    t.ok("quiz", "new", "trig_001", "--kind", "standard", "--file", t.write(quiz))
    t.ok("quiz", "save", "--file", t.write({"answers": {"q1": "a"}}))
    second = t.ok("export")                                                 # the same day: written over
    t.ok("status")
    t.ok("doctor")
    export_path = t.inside(*second.get("path", "exports/none.zip").split("/"))
    carried = t.copy(export_path, t.box.path("carried", "etta-export.zip"), "the learner copied the export out of the folder")
    json3 = t.put(t.box.path("carried", "etta-export-2031-03-03.json"), oldexport.text(oldexport.build(old, t.now_text())))
    json2 = t.put(t.box.path("carried", "version-2.json"), oldexport.text(oldexport.build(old, t.now_text(), version=2)))
    as_json = t.copy(carried, t.box.path("carried", "zip-named.json"))
    as_zip = t.copy(json3, t.box.path("carried", "json-named.zip"))

    # An empty new folder: dry run, apply, and the record as it arrived.
    fresh(t, "New")
    t.ok("import", carried)
    t.ok("status")                                                          # the dry run changed nothing
    t.ok("import", carried, "--apply")
    look(t)
    t.ok("quiz", "status")                                                  # the quiz in progress came too
    t.ok("quiz", "submit", "--file", t.write({"answers": {}}), "--blank-rest")
    t.ok("quiz", "record")
    t.ok("export")                                                          # an export of an imported record
    t.ok("import", carried)                                                 # now blocked: something was learned here
    t.refused("E_HOME_NOT_EMPTY", "import", carried, "--apply")
    t.refused("E_BAD_IMPORT", "import", json3, "--apply")                   # refused for what it is, used folder or not
    t.wait(days=1)
    t.ok("session")
    t.ok("set", "tz", "Europe/London")
    t.ok("status")

    # A new folder that holds a placement quiz in progress: the import says it would discard it.
    fresh(t, "Placing")
    probes = t.ok("placement", "probes")
    t.ok("import", carried)
    t.ok("import", as_json, "--apply")                                      # told by its first bytes, not its name
    look(t)

    # A new folder with a lesson note of the learner's own in the way.
    fresh(t, "In the way")
    t.put(t.inside(*t.notes_path.split("/")), "My own notes, which differ.\n")
    t.ok("import", carried)
    t.refused("E_HOME_NOT_EMPTY", "import", carried, "--apply")
    t.refused("E_BAD_IMPORT", "import", json3)
    t.refused("E_BAD_IMPORT", "import", json3, "--apply")
    t.ok("status")

    # The one-file JSON exports: refused in a dry run and when applied, and each new folder
    # is left as new as it was, so the zip still imports there.
    fresh(t, "From version 3")
    t.refused("E_BAD_IMPORT", "import", json3)
    t.refused("E_BAD_IMPORT", "import", json3, "--apply")
    look(t)
    fresh(t, "From version 2")
    t.refused("E_BAD_IMPORT", "import", json2)
    t.refused("E_BAD_IMPORT", "import", json2, "--apply")
    look(t)
    fresh(t, "Named zip")
    t.refused("E_BAD_IMPORT", "import", as_zip, "--apply")                  # told by its first bytes, not its name
    t.ok("status")
    t.ok("import", carried, "--apply")
    t.ok("status")

    # Not a folder to import into.
    t.use("Nowhere")
    t.refused("E_NO_HOME", "import", carried)
    t.refused("E_NO_HOME", "import", carried, "--apply")
    t.refused("E_NO_HOME", "export")
    t.refused("E_NO_HOME", "import", carried, home=False)
    t.use("New")
    t.refused("E_USAGE", "import")
    t.refused("E_USAGE", "export", "--format", "json")


def json_exports(good):
    """(what it is, the refusal's code, the file's text) for each file that is not a zip: a
    one-file JSON export as it was once imported, and the faulty ones that drew a refusal of
    their own until 1.15. None is read now, so each gets the same answer."""
    def changed(**fields):
        bundle = copy.deepcopy(good)
        bundle.update(fields)
        return oldexport.text(bundle)

    newer_state = copy.deepcopy(good)
    newer_state["state"]["schema_version"] = 3
    older_state = copy.deepcopy(good)
    older_state["state"]["schema_version"] = 1
    state_changed = copy.deepcopy(good)
    state_changed["state"]["xp"] = {"total": 999999}
    records_changed = copy.deepcopy(good)
    records_changed["records"]["files"]["lessons/extra.md"] = "added after the export"
    no_rows = copy.deepcopy(good)
    no_rows["state"]["concepts"] = []
    return [
        ("a whole export of version 3", "E_BAD_IMPORT", oldexport.text(good)),
        ("an empty file", "E_BAD_IMPORT", ""),
        ("plain words", "E_BAD_IMPORT", "this is my export\n"),
        ("JSON that is cut short", "E_BAD_IMPORT", oldexport.text(good)[:400]),
        ("a JSON list", "E_BAD_IMPORT", "[1, 2, 3]"),
        ("another program's file", "E_BAD_IMPORT", changed(app="Other")),
        ("another kind of file", "E_BAD_IMPORT", changed(kind="backup")),
        ("no state", "E_BAD_IMPORT", changed(state=None)),
        ("a state without concept rows", "E_BAD_IMPORT", oldexport.text(no_rows)),
        ("a state changed after export", "E_BAD_IMPORT", oldexport.text(state_changed)),
        ("records changed after export", "E_BAD_IMPORT", oldexport.text(records_changed)),
        ("records that are a list", "E_BAD_IMPORT", changed(records=[])),
        ("an export version from the future", "E_BAD_IMPORT", changed(export_version=9)),
        ("a data format from the future", "E_BAD_IMPORT", oldexport.text(oldexport.sealed(newer_state))),
        ("the data format of an earlier version", "E_BAD_IMPORT", oldexport.text(oldexport.sealed(older_state))),
    ]


def zip_exports(t, good_path):
    """(what is wrong, the refusal's code, the path of the faulty zip) for each faulty zip."""
    out = []

    def make(what, code, change=None, **options):
        manifest, members = zipkit.read(good_path)
        if change is not None:
            changed = change(manifest, members)
            manifest = manifest if changed is None else changed
        path = t.box.path("faulty", "zip%02d.zip" % (len(out) + 1))
        t.make_parent(path)
        if options.pop("no_manifest", False):
            manifest = None
        zipkit.write(path, manifest, members, **options)
        t.did("the scenario wrote a faulty export, %s: %s" % (t.box.rel(path), what))
        out.append((what, code, path))

    def state_of(members):
        return json.loads(members["state.json"].decode("utf-8"))

    def newer_state(manifest, members):
        state = state_of(members)
        state["schema_version"] = 3
        zipkit.set_member(manifest, members, "state.json", oldexport.state_text(state).encode("utf-8"))

    def older_state(manifest, members):
        state = state_of(members)
        state["schema_version"] = 1
        zipkit.set_member(manifest, members, "state.json", oldexport.state_text(state).encode("utf-8"))

    def newer_marker(manifest, members):
        marker = json.loads(members["etta.json"].decode("utf-8"))
        marker["schema_version"] = 7
        zipkit.set_member(manifest, members, "etta.json", json.dumps(marker).encode("utf-8"))

    def other_learner(manifest, members):
        manifest["learner"]["created_at"] = "2020-01-01T00:00:00Z"

    def no_state(manifest, members):
        for name in ("state.json", "state.json.bak"):
            if name in members:
                del members[name]
        manifest["files"] = [item for item in manifest["files"] if item["path"] not in ("state.json", "state.json.bak")]

    def state_damaged(manifest, members):
        for name in ("state.json", "state.json.bak"):
            if name in members:
                zipkit.set_member(manifest, members, name, members[name][:200])

    def listed_twice(manifest, members):
        manifest["files"].append(dict(zipkit.entry(manifest, "etta.json")))

    def file_and_folder(manifest, members):
        zipkit.set_member(manifest, members, "lessons", b"a file where a folder is")

    make("a member changed after export", "E_BAD_IMPORT",
         lambda manifest, members: zipkit.set_member(manifest, members, "PROGRESS.md", b"changed\n", listed=False))
    make("a member changed, same size", "E_BAD_IMPORT",
         lambda manifest, members: members.__setitem__("etta.json", members["etta.json"][:-2] + b" \n"))
    make("a member the list does not name", "E_BAD_IMPORT",
         lambda manifest, members: zipkit.set_member(manifest, members, "lessons/extra.md", b"extra\n", listed=False))
    make("a listed member that is missing", "E_BAD_IMPORT", lambda manifest, members: members.pop("PROGRESS.md"))
    make("a member held twice", "E_BAD_IMPORT", twice="PROGRESS.md")
    make("the list of contents not first", "E_BAD_IMPORT", first="etta.json")
    make("no list of contents", "E_BAD_IMPORT", no_manifest=True)
    make("a list of contents that is not JSON", "E_BAD_IMPORT", lambda manifest, members: b"{not json")
    make("a list of contents from another program", "E_BAD_IMPORT", lambda manifest, members: dict(manifest, app="Other"))
    make("an older zip version", "E_BAD_IMPORT", lambda manifest, members: dict(manifest, export_version=3))
    make("a version that is text", "E_BAD_IMPORT", lambda manifest, members: dict(manifest, export_version="4"))
    make("a zip version from the future", "E_NEWER_SCHEMA", lambda manifest, members: dict(manifest, export_version=5))
    make("a data format from the future", "E_NEWER_SCHEMA", newer_state)
    make("a marker from the future", "E_NEWER_SCHEMA", newer_marker)
    make("the data format of an earlier version", "E_OLDER_SCHEMA", older_state)
    make("no list of files", "E_BAD_IMPORT", lambda manifest, members: dict(manifest, files="all of them"))
    make("an entry that is not a file", "E_BAD_IMPORT",
         lambda manifest, members: manifest["files"].append("PROGRESS.md"))
    make("a path that climbs out", "E_BAD_IMPORT",
         lambda manifest, members: zipkit.set_member(manifest, members, "../outside.txt", b"x"))
    make("an absolute path", "E_BAD_IMPORT",
         lambda manifest, members: zipkit.set_member(manifest, members, "/etc/outside.txt", b"x"))
    make("a hidden sync file", "E_BAD_IMPORT",
         lambda manifest, members: zipkit.set_member(manifest, members, ".etta-sync/link.json", b"{}"))
    make("a backup file", "E_BAD_IMPORT",
         lambda manifest, members: zipkit.set_member(manifest, members, "backups/state-2031-03-01.json", b"{}"))
    make("its own list as a file", "E_BAD_IMPORT",
         lambda manifest, members: manifest["files"].append(dict(zipkit.entry(manifest, "etta.json"), path="etta-export.json")))
    make("a file listed twice", "E_BAD_IMPORT", listed_twice)
    make("a file and a folder of one name", "E_BAD_IMPORT", file_and_folder)
    make("an entry without a size", "E_BAD_IMPORT",
         lambda manifest, members: zipkit.entry(manifest, "etta.json").pop("size"))
    make("an entry with a short SHA-256", "E_BAD_IMPORT",
         lambda manifest, members: zipkit.entry(manifest, "etta.json").update(sha256="abc123"))
    make("an entry without a time", "E_BAD_IMPORT",
         lambda manifest, members: zipkit.entry(manifest, "etta.json").update(mtime_ns="yesterday"))
    make("an entry with the wrong size", "E_BAD_IMPORT",
         lambda manifest, members: zipkit.entry(manifest, "etta.json").update(size=3))
    make("an entry larger than an import takes", "E_BAD_IMPORT",
         lambda manifest, members: zipkit.entry(manifest, "etta.json").update(size=10 ** 11))
    make("a locked member", "E_BAD_IMPORT", flags={"PROGRESS.md": 0x1})
    make("another form of compression", "E_BAD_IMPORT", methods={"PROGRESS.md": zipfile.ZIP_BZIP2})
    make("a stored member (allowed)", None, methods={"PROGRESS.md": zipfile.ZIP_STORED})
    make("no state", "E_BAD_IMPORT", no_state)
    make("a damaged state", "E_BAD_IMPORT", state_damaged)
    make("another learner's state", "E_BAD_IMPORT", other_learner)
    make("put together again unchanged (allowed)", None)
    return out


@scenario("transfer: imports that are refused")
def imports_refused(t):
    """Every faulty export file, as a dry run and with --apply, into a new folder that stays
    empty; and exports of folders that are not whole."""
    old = a_studied_folder(t, days=2)
    made = t.ok("export")
    good_zip = t.copy(t.inside(*made.get("path", "exports/none.zip").split("/")), t.box.path("carried", "good.zip"))
    good_json = oldexport.build(old, t.now_text())
    fresh(t, "New")
    for number, (what, code, text) in enumerate(json_exports(good_json), 1):
        path = t.put(t.box.path("faulty", "json%02d.json" % number), text, note="the scenario wrote a file that is not a zip: " + what)
        t.refused(code, "import", path)
        t.refused(code, "import", path, "--apply")
    for what, code, path in zip_exports(t, good_zip):
        if code is None:
            t.ok("import", path)
            continue
        t.refused(code, "import", path)
        t.refused(code, "import", path, "--apply")
    whole = t.read(good_zip, binary=True)
    cut = t.put(t.box.path("faulty", "cut-short.zip"), whole[:len(whole) // 2])
    t.refused("E_BAD_IMPORT", "import", cut)
    start_only = t.put(t.box.path("faulty", "start-only.zip"), b"PK\x03\x04 and then nothing a zip holds")
    t.refused("E_BAD_IMPORT", "import", start_only, "--apply")
    t.refused("E_BAD_IMPORT", "import", t.box.path("faulty", "nowhere.zip"))
    t.refused("E_BAD_IMPORT", "import", t.box.path("faulty"))                 # a folder
    t.ok("status")                                                          # the new folder is still empty
    t.ok("doctor")
    t.ok("import", good_zip, "--apply")
    t.ok("status")

    # Exports of folders that are not whole.
    t.use("Old")
    quizzes = t.inside("quizzes")
    t.remove(quizzes, "the scenario removed the quizzes folder (as in a working copy)")
    t.ok("export")
    t.ok("doctor")
    history = t.inside("history")
    names = t.listdir(history)
    if names:
        t.remove(history + "/" + names[0], "the scenario removed the first day of history")
    t.ok("export")
    t.put(t.inside("projects", "big-file.bin"), b"0123456789abcdef" * 40000, note="the scenario wrote a 640 KB file")
    t.put(t.inside("projects", "back\\slash.txt"), "a name with a backslash\n")
    t.link("../outside.txt", t.inside("projects", "a-link.txt"))
    out = t.ok("export")
    t.ok("import", t.inside(*out.get("path", "exports/none.zip").split("/")), home=t.folder("New"))
    fresh(t, "Partial")
    t.ok("import", t.folder("Old") + "/" + out.get("path", "exports/none.zip"))
    t.ok("import", t.folder("Old") + "/" + out.get("path", "exports/none.zip"), "--apply")
    look(t)
