"""Records written by a published version of Etta still open with the present engine.

fixtures/record_1_14.json holds a learner's folder exactly as the engine of version 1.14.0
wrote it over a week and a half of study, and fixtures/record_1_14_export.zip the export
that folder's last command wrote (the fixture's "about" says what the learner did). The
other tests build their records with the present engine, so they cannot notice when a
change stops it reading what an earlier one wrote. These do:

  - the stored folder is healthy as it stands, and a rebuild from its history gives the
    state it holds;
  - the learner goes on in it: a quiz recorded by 1.14.0 is read back and corrected, a new
    lesson and quiz are recorded, the pages and an export are written;
  - the stored export imports into a new folder with every row, and the files it carries
    arrive unchanged.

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
SECTIONS = ("settings", "learner", "onboarding", "concepts", "xp", "streak", "projects", "badges")
# What an export carries of a folder: everything but the safety copies of other days.
CARRIED = ("quizzes/", "lessons/", "charts/", "projects/", "history/")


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

    def test_the_folder_is_healthy_as_it_stands(self):
        before = self.fixture["files"]["state.json"]
        kept = json.loads(before)
        opened = self.call("open", "--root", self.root, home=False)
        self.assertEqual(opened["found"], 1)
        # C314: this test once required `open` to leave state.json as 1.14.0 wrote it. The
        # course has changed since 1.14.0 and its version went up with it, so the first
        # `open` now records that, once: one history line and the new number, and nothing of
        # the learner's. Every command after it still leaves the record as it is.
        current = {"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION}
        self.assertEqual(kept["curriculum"], {"id": constants.CURRICULUM_ID, "version": 4})
        self.assertEqual(opened["curriculum_upgrade"]["from"], kept["curriculum"])
        self.assertEqual(opened["curriculum_upgrade"]["to"], current)
        self.assertEqual(opened["curriculum_upgrade"]["concepts_kept"], len(kept["concepts"]))
        after_open = self.read("state.json")
        upgraded = json.loads(after_open)
        self.assertEqual(sorted(key for key in set(kept) | set(upgraded)
                                if kept.get(key) != upgraded.get(key)),
                         ["checksum", "curriculum", "seq", "updated_at"])
        self.assertEqual((upgraded["curriculum"], upgraded["seq"]), (current, kept["seq"] + 1))
        doctor = self.call("doctor")
        self.assertIs(doctor["healthy"], True, doctor)
        self.assertIs(self.call("rebuild")["identical"], True)
        self.assertNotIn("curriculum_upgrade", self.call("status"))
        self.call("session")
        self.call("progress")
        self.assertEqual(self.read("state.json"), after_open, "reading the record changed it")
        loaded = store.load(self.home)
        for section in SECTIONS:
            self.assertEqual(loaded[section], kept[section], section)

    def test_the_learner_goes_on(self):
        last, wrong = self.fixture["last_quiz"], self.fixture["last_quiz_wrong"]
        concept = self.fixture["lessons"][-1]
        # A quiz 1.14.0 recorded is read back, and corrected: the key was wrong about one answer.
        self.assertEqual(self.call("quiz", "review", last)["quiz_id"], last)
        before = store.row(store.load(self.home), concept)
        amended = self.call("quiz", "amend", last,
                            "--file", self.write({wrong: {"verdict": "correct", "basis": "key_error"}}))
        self.assertEqual(amended["score"]["correct"], amended["score"]["total"])
        after = store.row(store.load(self.home), concept)
        self.assertGreaterEqual(after["mastery"], before["mastery"])
        self.assertEqual(after["attempts"], before["attempts"])
        # The next lesson, and its quiz.
        fresh = next(item["id"] for item in self.call("session")["queue"]
                     if item["kind"] in ("new", "continue"))
        self.assertNotIn(fresh, self.fixture["lessons"])
        self.call("brief", fresh, "--for", "lesson")
        self.call("lesson", "start", fresh)
        self.call("lesson", "done", fresh)
        quiz = standard_quiz("A later quiz")
        # C325: the warning this quiz draws is accepted.
        self.call("quiz", "new", "--accept-warnings", fresh, "--kind", "standard", "--file", self.write(quiz))
        self.call("quiz", "submit", "--file", self.write(answers_for(quiz)))
        recorded = self.call("quiz", "record", "--file", self.write(judgments_for(quiz)))
        self.assertEqual(recorded["score"]["correct"], recorded["score"]["total"])
        self.assertEqual(store.row(store.load(self.home), fresh)["attempts"], 1)
        # The project 1.14.0 recorded is still passed, and the pages and an export are written.
        listing = self.call("project", "list")
        self.assertIn(self.fixture["project"], json.dumps(listing))
        self.assertEqual(store.load(self.home)["projects"][self.fixture["project"]]["status"], "passed")
        self.call("dashboard")
        exported = self.call("export")
        self.assertTrue(os.path.isfile(os.path.join(self.home, exported["path"])))
        self.assertIs(self.call("doctor")["healthy"], True)
        self.assertIs(self.call("rebuild")["identical"], True)

    def test_the_stored_export_imports_into_a_new_folder(self):
        laptop = os.path.join(self.tmp, "laptop", "Etta")
        self.call("init", "--goal-minutes", 15, home=laptop)
        self.assertIs(self.call("import", EXPORT, home=laptop)["applied"], False)
        self.assertIs(self.call("import", EXPORT, "--apply", home=laptop)["applied"], True)
        there, here = store.load(laptop), json.loads(self.fixture["files"]["state.json"])
        for section in SECTIONS:
            self.assertEqual(there[section], here[section], section)
        carried = [name for name in self.fixture["files"] if name.startswith(CARRIED)]
        self.assertGreater(len(carried), 25)
        for relpath in carried:
            self.assertEqual(self.read(relpath, laptop), self.fixture["files"][relpath], relpath)
        last = self.fixture["last_quiz"]
        self.assertEqual(self.call("quiz", "review", last, home=laptop)["quiz_id"], last)
        self.assertIs(self.call("doctor", home=laptop)["healthy"], True)
        self.assertIs(self.call("rebuild", home=laptop)["identical"], True)
        self.assertEqual(self.call("status", home=laptop)["gamification"]["xp"], self.fixture["xp"])


if __name__ == "__main__":
    unittest.main()
