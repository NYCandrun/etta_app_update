"""Records written by a published version of Etta, and what the present engine does with them.

fixtures/record_1_14.json holds a learner's folder exactly as the engine of version 1.14.0
wrote it over a week and a half of study, and fixtures/record_1_14_export.zip the export
that folder's last command wrote (the fixture's "about" says what the learner did). The
other tests build their records with the present engine, so they cannot notice what a
change does to a record an earlier one wrote. These do.

Version 1.14.0 wrote data format 1. From version 1.15 the engine writes format 2 and reads
nothing older (C375: these tests once opened the folder, went on studying in it and
imported the export). So what is checked now is the refusal:

  - every command that opens the stored folder is refused with E_OLDER_SCHEMA, whose "say"
    tells the learner in plain words, and the folder is left exactly as it was, byte for
    byte and time for time;
  - nothing can be recorded, imported or started in that folder, and a new record in a new
    folder works beside it;
  - the stored export is refused the same way in the dry run of an import and when it is
    applied, and neither the export nor the new folder is changed.

Never edit the stored files. When a release changes what the engine writes, add a pair
made by that release and a test class for it here; the older pair stays.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import constants, store  # noqa: E402
from test_quizflow_support import answers_for, judgments_for, standard_quiz  # noqa: E402

FOLDER = os.path.join(_paths.FIXTURES_DIR, "record_1_14.json")
EXPORT = os.path.join(_paths.FIXTURES_DIR, "record_1_14_export.zip")


def stored():
    with open(FOLDER, encoding="utf-8") as handle:
        return json.load(handle)


class StoredCase(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.fixture = stored()
        self.tmp = tempfile.mkdtemp(prefix="etta-stored-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "learner")
        self.home = os.path.join(self.root, "Etta")
        for relpath, text in self.fixture["files"].items():
            path = os.path.join(self.home, *relpath.split("/"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
        self.clock = datetime.strptime(self.fixture["last_command_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc) + timedelta(days=1)
        self.files = 0
        saved = os.environ.get("ETTA_NOW")
        self.addCleanup(lambda: os.environ.pop("ETTA_NOW", None) if saved is None
                        else os.environ.__setitem__("ETTA_NOW", saved))

    def write(self, content):
        self.files += 1
        path = os.path.join(self.tmp, "f%03d.json" % self.files)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(content, handle, ensure_ascii=False)
        return path

    def call(self, *args, home=None, code=0):
        """One command, a minute after the last, through the function the script's main calls."""
        self.clock += timedelta(minutes=1)
        argv = ([] if home is False else ["--home", home or self.home]) \
            + ["--now", self.clock.strftime("%Y-%m-%dT%H:%M:%SZ")] + [str(arg) for arg in args]
        got, reply = etta.run(argv)
        self.assertEqual(got, code, "%s\n%s" % (" ".join(argv), json.dumps(reply, ensure_ascii=False)[:3000]))
        return reply

    def read(self, relpath, home=None):
        with open(os.path.join(home or self.home, *relpath.split("/")), encoding="utf-8", newline="") as handle:
            return handle.read()


class AFolderWrittenByVersion114(StoredCase):

    def test_the_fixture_is_what_it_says(self):
        self.assertEqual(self.fixture["engine_version"], "1.14.0")
        state = json.loads(self.fixture["files"]["state.json"])
        self.assertEqual(state["skill_version"], "1.14.0")
        self.assertEqual(state["xp"]["total"], self.fixture["xp"])
        for cid in self.fixture["lessons"]:
            self.assertGreaterEqual(state["concepts"][cid]["attempts"], 1, cid)
        self.assertEqual(state["projects"][self.fixture["project"]]["status"], "passed")
        for expected in ("etta.json", "state.json.bak", "dashboard.html", "PROGRESS.md",
                         "charts/two-lines.svg", "quizzes/2027-01/%s.json" % self.fixture["last_quiz"]):
            self.assertIn(expected, self.fixture["files"])
        self.assertFalse([name for name in self.fixture["files"] if name.startswith("exports/")])

    def folder_files(self, home=None):
        """{relative path: (bytes, modification time)} of every file in the folder."""
        files = {}
        home = home or self.home
        for folder, _dirs, names in os.walk(home):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, "rb") as handle:
                    files[os.path.relpath(path, home).replace(os.sep, "/")] = (handle.read(),
                                                                                os.stat(path).st_mtime_ns)
        return files

    def refused(self, *args, home=None):
        """One command refused because the record is in a data format this engine does not
        read. Returns the reply."""
        reply = self.call(*args, home=home, code=2)
        self.assertEqual(list(reply), ["ok", "code", "message", "fix", "say"], reply)
        self.assertEqual(reply["code"], "E_OLDER_SCHEMA", reply)
        self.assertIn("earlier version of Etta", reply["message"])
        self.assertIn("data format 1", reply["message"])
        self.assertIn("earlier version of Etta", reply["say"])
        self.assertIn("start a new record", reply["say"])
        self.assertNotIn("E_", reply["say"], "the words for the learner name no code")
        return reply

    def test_the_folder_is_refused_and_left_as_it_is(self):
        # C375: this test once required the folder to open, healthy, and to read back the
        # same. A record of data format 1 is now refused whole, with one plain message.
        self.assertEqual(json.loads(self.fixture["files"]["state.json"])["schema_version"], 1)
        before = self.folder_files()
        opened = self.refused("open", "--root", self.root, home=False)
        self.assertIn("This Etta folder", opened["message"])
        self.assertIn("keep it exactly as it is", opened["say"])
        self.assertIn("new record in a new folder", opened["say"])
        self.assertIn("init on a new, empty folder", opened["fix"])
        for command in (("open",), ("status",), ("session",), ("progress",), ("rebuild",), ("rebuild", "--apply"),
                        ("export",), ("dashboard",), ("quiz", "status"), ("quiz", "review", self.fixture["last_quiz"]),
                        ("project", "list"), ("badges",)):
            self.assertEqual(self.refused(*command)["say"], opened["say"], command)
        # doctor is the command to run when something is wrong: it answers, and says why.
        doctor = self.call("doctor")
        self.assertIs(doctor["healthy"], False)
        self.assertTrue(doctor["home"]["state"].startswith("E_OLDER_SCHEMA: "), doctor["home"])
        self.assertEqual(self.folder_files(), before, "a refusal changed the folder")

    def test_nothing_is_recorded_in_it_and_a_new_record_starts_beside_it(self):
        # C375: this test once had the learner go on in the folder (a correction, a lesson, a
        # quiz, an export). None of that is taken now, and none of it leaves a trace.
        before = self.folder_files()
        concept = self.fixture["lessons"][-1]
        wrong = self.fixture["last_quiz_wrong"]
        for command in (
                ("lesson", "start", concept),
                ("lesson", "done", concept),
                ("note", "--file", self.write("likes worked examples")),
                ("set", "daily_goal_minutes", 30),
                ("placement", "skip"),
                ("quiz", "new", concept, "--kind", "standard", "--file", self.write(standard_quiz("A later quiz"))),
                ("quiz", "amend", self.fixture["last_quiz"],
                 "--file", self.write({wrong: {"verdict": "correct", "basis": "key_error"}})),
                ("import", EXPORT), ("import", EXPORT, "--apply"),
                # Commands that never load the state are refused too: nothing is read from
                # the folder in part, and no file is written into it.
                ("chart", "--file", self.write({"type": "function", "expr": "x^2", "x": [-2, 2]}), "--name", "later"),
                ("init",), ("sync", "status")):
            self.refused(*command)
        self.assertEqual(self.folder_files(), before, "a refused command changed the folder")
        # The way on: a new record in a new folder, beside the one that is kept.
        fresh = os.path.join(self.root, "Etta 2")
        self.call("init", "--goal-minutes", 15, home=fresh)
        self.assertEqual(self.call("status", home=fresh)["gamification"]["xp"], 0)
        quiz = standard_quiz("A first quiz")
        self.call("placement", "skip", home=fresh)
        first = next(item["id"] for item in self.call("session", home=fresh)["queue"])
        self.call("lesson", "start", first, home=fresh)
        self.call("lesson", "done", first, home=fresh)
        # C325: the warning this quiz draws is accepted.
        self.call("quiz", "new", "--accept-warnings", first, "--kind", "standard", "--file", self.write(quiz),
                  home=fresh)
        self.call("quiz", "submit", "--file", self.write(answers_for(quiz)), home=fresh)
        recorded = self.call("quiz", "record", "--file", self.write(judgments_for(quiz)), home=fresh)
        self.assertEqual(recorded["score"]["correct"], recorded["score"]["total"])
        self.assertEqual(store.load(fresh)["schema_version"], constants.SCHEMA_VERSION)
        self.assertIs(self.call("doctor", home=fresh)["healthy"], True)
        self.assertEqual(self.folder_files(), before)

    def test_the_stored_export_is_refused_in_the_dry_run(self):
        # C375: this test once imported the export into a new folder, row for row.
        with open(EXPORT, "rb") as handle:
            export_before = (handle.read(), os.stat(EXPORT).st_mtime_ns)
        laptop = os.path.join(self.tmp, "laptop", "Etta")
        self.call("init", "--goal-minutes", 15, home=laptop)
        before = self.folder_files(laptop)
        dry = self.refused("import", EXPORT, home=laptop)
        self.assertIn(os.path.basename(EXPORT), dry["message"])
        self.assertIn("This export file", dry["say"])
        self.assertIn("keep the file as it is", dry["say"])
        self.assertEqual(self.refused("import", EXPORT, "--apply", home=laptop)["say"], dry["say"])
        self.assertEqual(self.folder_files(laptop), before, "a refused import changed the new folder")
        with open(EXPORT, "rb") as handle:
            self.assertEqual((handle.read(), os.stat(EXPORT).st_mtime_ns), export_before)
        # The new folder is still new, and still the learner's to use.
        status = self.call("status", home=laptop)
        self.assertEqual(status["gamification"]["xp"], 0)
        self.assertIs(self.call("doctor", home=laptop)["healthy"], True)


if __name__ == "__main__":
    unittest.main()
