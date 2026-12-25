"""Records written by a published version of Etta, and what the present engine does with them.

Each published version that changed what the engine writes has a pair here: a learner's
folder exactly as that version's engine wrote it over a week and a half of study
(fixtures/record_<version>.json; its "about" says what the learner did and how the pair was
made), and the export that folder's last command wrote (fixtures/record_<version>_export.zip).
The other tests build their records with the present engine, so they cannot notice what a
change does to a record an earlier one wrote. These do.

Version 1.14.0 wrote data format 1 (record_1_14). From version 1.15 the engine writes format
2 and reads nothing older (C375: these tests once opened the folder, went on studying in it
and imported the export). So what is checked for that pair is the refusal:

  - every command that opens the stored folder is refused with E_OLDER_SCHEMA, whose "say"
    tells the learner in plain words, and the folder is left exactly as it was, byte for
    byte and time for time;
  - nothing can be recorded, imported or started in that folder, and a new record in a new
    folder works beside it;
  - the stored export is refused the same way in the dry run of an import and when it is
    applied, and neither the export nor the new folder is changed.

Version 1.15.0 wrote data format 2 (record_1_15), which the present engine reads, so that
pair is the record a learner holds today, and what is checked is that it stays theirs
(C435). Its folder holds every kind of quiz but a milestone, a quiz corrected three ways
(the key was wrong; a question left out of the count; a label put right), a project reviewed
twice, and a quiz begun and never handed in:

  - what it holds fits what the present engine declares a record, an event and a quiz to
    hold (ettalib/shape.py, ettalib/typed.py), and every event carries the origin a replay
    knows it by;
  - the folder opens, every command that reads it answers from it and writes nothing,
    doctor says healthy and a rebuild from the history finds no difference; the record the
    engine loads is the stored one, section for section and row for row;
  - only the two progress pages and a new export are written, each by the command that asks
    for it, and everything else stays as it was, byte for byte and time for time;
  - the learner goes on: the quiz in progress is finished with the answers the earlier
    engine saved, a lesson is taught, an earlier quiz is corrected, and the history only
    grows, each new event numbered and given its origin as the stored ones were;
  - the stored export passes the dry run of an import and is applied into a new folder,
    where the record is the stored one row for row and its files byte for byte, the quiz in
    progress with them, and from where it is exported again, complete;
  - no test changes either stored file.

Never edit the stored files. When a release changes what the engine writes, add a pair
made by that release and a test class for it here; the older pair stays.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta, timezone

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import constants, shape, store  # noqa: E402
from test_quizflow_support import answers_for, judgments_for, standard_quiz  # noqa: E402
from test_typed_support import quiz_problems  # noqa: E402

FOLDER = os.path.join(_paths.FIXTURES_DIR, "record_1_14.json")
EXPORT = os.path.join(_paths.FIXTURES_DIR, "record_1_14_export.zip")
FOLDER_115 = os.path.join(_paths.FIXTURES_DIR, "record_1_15.json")
EXPORT_115 = os.path.join(_paths.FIXTURES_DIR, "record_1_15_export.zip")


def stored(path=FOLDER):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


class StoredCase(unittest.TestCase):
    maxDiff = None
    folder = FOLDER          # the stored folder a class opens

    def setUp(self):
        self.fixture = stored(self.folder)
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


class AFolderWrittenByVersion115(StoredCase):
    """C435: the pair version 1.15.0 wrote, in data format 2, which the present engine reads.
    A test here that fails says that a change took something from a record learners hold,
    or that the engine's own account of what a record holds leaves something of it out."""

    folder = FOLDER_115

    def setUp(self):
        super().setUp()
        self.kept = self.stored_files()

    def tearDown(self):
        # Whatever a test did, the two stored files end as they began.
        self.assertEqual(self.stored_files(), self.kept, "a test changed a stored file")

    @staticmethod
    def stored_files():
        """[(bytes, modification time)] of the stored folder and the stored export."""
        out = []
        for path in (FOLDER_115, EXPORT_115):
            with open(path, "rb") as handle:
                out.append((handle.read(), os.stat(path).st_mtime_ns))
        return out

    # --- what the stored pair holds ---

    def stored_state(self):
        return json.loads(self.fixture["files"]["state.json"])

    def stored_events(self):
        """The events of the stored history, oldest first."""
        files = self.fixture["files"]
        return [json.loads(line) for name in sorted(files) if name.startswith("history/")
                for line in files[name].splitlines()]

    def stored_record(self, quiz_id):
        return json.loads(self.fixture["files"][self.quiz_file(quiz_id)])

    @staticmethod
    def quiz_file(quiz_id):
        """The record file of a quiz: its id holds the day it was written."""
        return "quizzes/%s-%s/%s.json" % (quiz_id[2:6], quiz_id[6:8], quiz_id)

    def rest_of_the_record(self):
        """{relative path: text} of the stored files that are the record itself, apart from
        the state: the history, the quizzes with their figures, the quiz in progress, the
        lesson pages, the charts and the projects. Not among them are the state and its
        safety copies, which every save writes again, and the two progress pages, which are
        made from the record."""
        return {name: text for name, text in self.fixture["files"].items()
                if name.split("/")[0] in ("history", "quizzes", "pending", "lessons", "charts", "projects")}

    def words(self, text):
        """A file of the learner's or the tutor's own words: plain text, not JSON."""
        self.files += 1
        path = os.path.join(self.tmp, "f%03d.md" % self.files)
        with open(path, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        return path

    # --- what a folder holds now ---

    def loaded(self, home=None):
        """The record as the present engine loads it, without its working keys."""
        return {key: value for key, value in store.load(home or self.home).items() if not key.startswith("_")}

    def events(self, home=None):
        """The events of a folder's history as it is now, oldest first."""
        out = []
        for folder, _dirs, names in sorted(os.walk(os.path.join(home or self.home, "history"))):
            for name in sorted(names):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    out.extend(json.loads(line) for line in handle if line.strip())
        return out

    def assertSameRecord(self, loaded, apart_from=()):
        """`loaded` is the stored state, section by section and row by row. The checksum is
        the snapshot's own, not part of what is loaded; `apart_from` names the sections a
        command was meant to change."""
        state = self.stored_state()
        self.assertEqual(sorted(set(loaded) | {"checksum"}), sorted(set(state) | set(apart_from)))
        for section in sorted(set(state) - {"checksum", "concepts"} - set(apart_from)):
            self.assertEqual(loaded[section], state[section], section)
        self.assertEqual(sorted(loaded["concepts"]), sorted(state["concepts"]))
        for cid, row in state["concepts"].items():
            self.assertEqual(loaded["concepts"][cid], row, cid)

    def assertCourseChange(self, event):
        """`event` is the line the first save under a newer course adds to the history, and nothing
        else: the stored folder was last saved with course 5, which is no longer the newest."""
        state = self.stored_state()
        self.assertEqual((event["type"], event["seq"]), ("curriculum_upgrade", state["seq"] + 1))
        self.assertEqual({key: event["payload"][key] for key in ("from", "to", "concepts_kept")},
                         {"from": state["curriculum"], "concepts_kept": len(state["concepts"]),
                          "to": {"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION}})

    def finish_the_quiz_in_progress(self, home=None):
        """Answer what the earlier engine left unanswered, hand the quiz in and record it.
        The answers it saved are not sent again. Returns the reply of quiz record."""
        fixture = self.fixture
        status = self.call("quiz", "status", home=home)
        self.assertIs(status["pending"], True)
        self.assertEqual(status["quiz_id"], fixture["pending_quiz"])
        self.assertEqual(status["phase"], "awaiting_answers")
        self.assertEqual(status["answered"], fixture["pending_saved"])
        self.assertEqual(len(status["questions"]), 10)
        # The quiz is standard_quiz's ten questions, so its builders write the answers and
        # the judgment the written answer needs.
        quiz = standard_quiz("Q4")
        answers = answers_for(quiz)["answers"]
        self.assertEqual(sorted(answers), sorted(question["id"] for question in status["questions"]))
        missing = [qid for qid in answers if qid not in fixture["pending_saved"]]
        saved = self.call("quiz", "save", "--file", self.write({"answers": {qid: answers[qid] for qid in missing[:2]}}),
                          home=home)
        self.assertEqual(saved["saved"], missing[:2])
        self.assertEqual(sorted(saved["answered"]), sorted(fixture["pending_saved"] + missing[:2]))
        self.assertEqual(saved["missing"], missing[2:])
        submitted = self.call("quiz", "submit", "--file",
                              self.write({"answers": {qid: answers[qid] for qid in missing[2:]}}), home=home)
        self.assertEqual(submitted["blank"], [])
        self.assertEqual(submitted["to_verify"], [])
        self.assertEqual([item["id"] for item in submitted["to_judge"]], ["q8"])
        recorded = self.call("quiz", "record", "--file", self.write(judgments_for(quiz)), home=home)
        self.assertEqual(recorded["quiz_id"], fixture["pending_quiz"])
        self.assertEqual(recorded["score"], {"correct": 10, "total": 10, "percent": 100})
        self.assertIs(recorded["gate"]["cleared"], True)
        self.assertIn("pending/quiz.json", recorded["removed"])
        self.assertIs(self.call("quiz", "status", home=home)["pending"], False)
        record = json.loads(self.read(self.quiz_file(fixture["pending_quiz"]), home))
        kept = json.loads(fixture["files"]["pending/quiz.json"])
        self.assertEqual({qid: record["answers"][qid] for qid in fixture["pending_saved"]}, kept["saved_answers"],
                         "the answers the earlier engine saved are the ones that were graded")
        self.assertEqual(record["created_at"], kept["created_at"])
        self.assertEqual(record["hash"], kept["hash"])
        return recorded

    # --- the tests ---

    def test_the_fixture_is_what_it_says(self):
        fixture, files, state = self.fixture, self.fixture["files"], self.stored_state()
        self.assertEqual(fixture["engine_version"], "1.15.0")
        self.assertEqual(state["skill_version"], "1.15.0")
        self.assertEqual(state["schema_version"], 2)
        self.assertEqual(json.loads(files["etta.json"])["schema_version"], 2)
        self.assertLessEqual(constants.SCHEMA_OLDEST_READ, 2, "the present engine reads data format 2")
        self.assertFalse([name for name in files if name.startswith("exports/")])
        # The commands: one a minute, from the first look for a folder to the export.
        commands = fixture["commands"]
        self.assertEqual(commands[0]["args"][:2], ["open", "--root"])
        self.assertEqual(commands[1]["args"][0], "init")
        self.assertEqual(commands[-2]["args"], ["doctor"])
        self.assertEqual(commands[-1], {"args": ["export"], "at": fixture["last_command_at"]})
        times = [command["at"] for command in commands]
        self.assertEqual(times, sorted(set(times)))
        self.assertEqual([command["args"][2] for command in commands if command["args"][:2] == ["quiz", "amend"]],
                         [fixture["amended_quiz"], fixture["set_aside_quiz"], fixture["amended_quiz"]])
        # The learner.
        self.assertEqual(state["xp"]["total"], fixture["xp"])
        self.assertEqual(state["settings"]["daily_goal_minutes"], 45)
        self.assertEqual(len(state["learner"]["notes"]), 1)
        self.assertEqual(len(state["learner"]["preferences"]), 1)
        self.assertEqual(len(state["learner"]["interests"]), 3)
        for cid in fixture["lessons"]:
            self.assertTrue(state["concepts"][cid]["lesson_done"], cid)
        for cid in fixture["lessons"][:-1]:
            self.assertGreaterEqual(state["concepts"][cid]["attempts"], 1, cid)
        self.assertEqual(state["projects"][fixture["project"]]["status"], "passed")
        self.assertEqual(state["projects"][fixture["project"]]["attempts"], 2)
        self.assertEqual(state["onboarding"]["placement"]["correct"], 4)
        # Every kind of quiz but a milestone, each with its record and its report.
        kinds = {"placement_quiz": "placement", "check_quiz": "check", "first_quiz": "standard",
                 "amended_quiz": "standard", "retry_quiz": "retry", "set_aside_quiz": "standard",
                 "testout_quiz": "testout", "review_quiz": "review", "last_review": "review", "mixed_quiz": "mixed"}
        for name, kind in kinds.items():
            self.assertEqual(self.stored_record(fixture[name])["kind"], kind, name)
            self.assertIn(self.quiz_file(fixture[name])[:-len("json")] + "md", files)
        self.assertEqual(len([name for name in files if name.startswith("quizzes/")]), 2 * len(kinds))
        # A written answer scored by a judgment, and answers saved before they were handed in.
        first = self.stored_record(fixture["first_quiz"])
        self.assertEqual(first["log"][0]["judgments"], {"q8": {"score": 1.0}})
        self.assertEqual(first["felt"], "ok")
        events = self.stored_events()
        self.assertEqual([event["payload"]["quiz_id"] for event in events if event["type"] == "quiz_save"],
                         [fixture["first_quiz"], fixture["amended_quiz"], fixture["pending_quiz"]])
        # The quiz corrected for a wrong key, and later given a truer label.
        amended = self.stored_record(fixture["amended_quiz"])
        self.assertEqual(amended["amended"]["q3"]["basis"], "key_error")
        self.assertEqual(amended["amended"]["q3"]["was"], {"score": 0.0, "verdict": "incorrect"})
        self.assertEqual(list(amended["relabeled"]), ["q9"])
        self.assertEqual(amended["score"]["correct"], 7)
        self.assertEqual(amended["score"]["partial_credit"], [{"counted": "wrong", "question": 8, "score": 0.5}])
        self.assertEqual(amended["answers"]["q7"], "", "one question was left blank")
        self.assertIn(amended["questions"][1]["figure"]["path"], files)
        # The quiz with a question left out of the count: it counts neither for nor against.
        set_aside = self.stored_record(fixture["set_aside_quiz"])
        self.assertEqual(set_aside["amended"]["q2"]["basis"], "invalid")
        self.assertEqual(set_aside["results"][1]["set_aside"], "invalid")
        self.assertEqual(set_aside["score"], {"correct": 9, "percent": 100, "total": 9})
        # The quiz discarded before any answer left an event and no record.
        self.assertEqual([event["payload"]["quiz_id"] for event in events if event["type"] == "quiz_discard"],
                         [fixture["discarded_quiz"]])
        self.assertNotIn(self.quiz_file(fixture["discarded_quiz"]), files)
        # The test-out placed two concepts, and the mixed sheet covered four.
        self.assertIs(self.stored_record(fixture["testout_quiz"])["passed"], True)
        self.assertEqual(sorted(cid for cid, row in state["concepts"].items()
                                if row.get("seeded_by") == fixture["testout_quiz"]), ["trig_001", "trig_002"])
        self.assertEqual(self.stored_record(fixture["mixed_quiz"])["concepts"], fixture["mixed_concepts"])
        self.assertEqual(sorted(self.stored_record(fixture["mixed_quiz"])["per_concept"]),
                         sorted(fixture["mixed_concepts"]))
        # The quiz in progress: sealed, some answers saved, never handed in.
        pending = json.loads(files["pending/quiz.json"])
        self.assertEqual(pending["quiz_id"], fixture["pending_quiz"])
        self.assertEqual(sorted(pending["saved_answers"]), sorted(fixture["pending_saved"]))
        self.assertIsNone(pending["answers"])
        self.assertTrue(pending["sealed"])
        self.assertNotIn(self.quiz_file(fixture["pending_quiz"]), files)
        self.assertEqual(state["activity"]["last_event_kind"], "quiz_save")
        # The other files a folder holds.
        for expected in ("state.json.bak", "dashboard.html", "PROGRESS.md", "charts/two-lines.svg",
                         "backups/state-2027-01-13.json",
                         "projects/%s/BRIEF.md" % fixture["project"],
                         "projects/%s/evaluation-2027-01-06.json" % fixture["project"],
                         "projects/%s/evaluation-2027-01-06-2.json" % fixture["project"],
                         "projects/%s/feedback-2027-01-06.md" % fixture["project"],
                         "projects/%s/feedback-2027-01-06-2.md" % fixture["project"]):
            self.assertIn(expected, files)
        self.assertEqual(len([name for name in files if name.startswith("lessons/")]), 2)
        self.assertIn("the longest side is always the hypotenuse",
                      files["lessons/algebra/alg_060-the-pythagorean-theorem-and-similar-triangles.md"],
                      "the first lesson's page is the corrected one")

    def test_the_stored_export_is_the_stored_folder(self):
        fixture, files = self.fixture, self.fixture["files"]
        self.assertEqual(fixture["export"], "exports/etta-export-2027-01-13.zip")
        with zipfile.ZipFile(EXPORT_115) as archive:
            self.assertIsNone(archive.testzip())
            manifest = json.loads(archive.read("etta-export.json").decode("utf-8"))
            carried = {name: archive.read(name) for name in archive.namelist() if name != "etta-export.json"}
        self.assertEqual(manifest["kind"], "skill-export")
        self.assertEqual(manifest["skill_version"], "1.15.0")
        self.assertEqual(manifest["exported_at"], fixture["last_command_at"])
        self.assertIs(manifest["complete"], True)
        self.assertEqual([item["path"] for item in manifest["left_out"]], ["backups/"])
        # Every file of the folder but the daily safety copies, byte for byte: the quiz in
        # progress and the history among them.
        self.assertEqual(carried, {name: text.encode("utf-8") for name, text in files.items()
                                   if not name.startswith("backups/")})
        self.assertEqual(sorted(item["path"] for item in manifest["files"]), sorted(carried))
        self.assertEqual(json.loads(carried["state.json"].decode("utf-8"))["schema_version"], 2)

    def test_every_event_carries_the_origin_a_replay_knows_it_by(self):
        # What a replay goes by (ARCHITECTURE.md, section 5): every event has an origin, made
        # from the folder's id, the event's number and its time; and every quiz record keeps
        # what the tutor sent, in order, so that the quiz can be taken through again.
        state, events = self.stored_state(), self.stored_events()
        self.assertEqual([event["seq"] for event in events], list(range(state["seq"] + 1)))
        self.assertEqual(state["folder"], "f20270104T150200Z")
        for event in events:
            self.assertEqual(event["engine"], "1.15.0", event["seq"])
            self.assertEqual(event["origin"], "%s-%d-%s" % (
                state["folder"], event["seq"], event["at"].replace("-", "").replace(":", "")))
            # No event here was itself replayed from another sitting, and the folder was
            # never linked to a shared record: the "about" says so.
            self.assertNotIn("replayed_from", event["payload"], event["seq"])
            self.assertNotIn("replayed_quiz", event["payload"], event["seq"])
        self.assertEqual(len({event["origin"] for event in events}), len(events))
        self.assertEqual(sorted({event["type"] for event in events}),
                         ["init", "lesson_done", "lesson_start", "note", "placement", "preference", "project_record",
                          "quiz_amend", "quiz_discard", "quiz_new", "quiz_record", "quiz_relabel", "quiz_save",
                          "quiz_submit", "request", "setting"])
        self.assertFalse([name for name in self.fixture["files"] if name.startswith(".etta-sync/")])
        for name, text in self.fixture["files"].items():
            if name.startswith("quizzes/") and name.endswith(".json"):
                log = json.loads(text)["log"]
                self.assertEqual(log[0]["command"], "record", name)
                self.assertEqual([entry["n"] for entry in log], list(range(1, len(log) + 1)), name)
        log = self.stored_record(self.fixture["amended_quiz"])["log"]
        self.assertEqual([entry["command"] for entry in log], ["record", "amend", "relabel"])
        self.assertEqual(log[1]["changes"], {"q3": {
            "verdict": "correct", "basis": "key_error",
            "feedback": "You were right: the first choice is the answer, not the second as my key had it."}})
        self.assertEqual(log[2]["changes"]["q9"]["basis"], "relabel")
        set_aside = self.stored_record(self.fixture["set_aside_quiz"])["log"]
        self.assertEqual([entry["command"] for entry in set_aside], ["record", "amend"])
        self.assertEqual(set_aside[1]["changes"]["q2"]["basis"], "invalid")
        # The present engine goes on in the same way: the change of course and then the note take
        # the next numbers and an origin made from the same folder id.
        self.call("note", "--file", self.words("Asked for one more example."))
        newest = self.events()[-1]
        self.assertEqual(newest["type"], "note")
        self.assertEqual(newest["seq"], state["seq"] + 2)
        self.assertEqual(newest["origin"], "%s-%d-%s" % (
            state["folder"], newest["seq"], newest["at"].replace("-", "").replace(":", "")))
        self.assertCourseChange(self.events()[-2])
        self.assertEqual(self.events()[:-2], events)

    def test_what_the_earlier_engine_wrote_fits_what_the_present_one_declares(self):
        # The present engine declares what a record holds (ettalib/shape.py: the state and
        # every event) and what a quiz's files and events hold (ettalib/typed.py). The other
        # tests hold those tables to what the present engine writes; this holds them to what
        # the published one wrote, so a field given another kind of value since then, or a
        # field of a quiz renamed or dropped, fails here.
        self.assertEqual(shape.problems(self.stored_state()), [])
        for event in self.stored_events():
            self.assertEqual(sorted(key for key in event if key != "full"),      # "full": the whole state, at init
                             ["at", "date", "engine", "origin", "patch", "payload", "seq", "type"])
            self.assertEqual((shape.undeclared(event, shape.EVENT), shape.problems(event, shape.EVENT)), ([], []),
                             "event %d (%s)" % (event["seq"], event["type"]))
        self.assertEqual(quiz_problems(self.home), [],
                         "a quiz file or a quiz event the earlier engine wrote does not fit ettalib/typed.py")

    def test_the_stored_state_holds_no_field_that_shape_py_does_not_declare(self):
        # "What the record holds is declared once" (ARCHITECTURE.md, section 5): every field
        # of the stored state has its line in ettalib/shape.py. The stored learner has what
        # the journeys of the other tests never save, a stated preference (`note
        # --preference` keeps it in learner.preferences), so this is the test that notices
        # when the table does not name that list. A field the table does not name is kept
        # but never checked: no save, no import and no doctor looks at the kind of value in it.
        self.assertEqual(shape.undeclared(self.stored_state()), [],
                         "the stored state holds a field that ettalib/shape.py does not declare")

    def test_the_folder_opens_and_reading_it_writes_nothing(self):
        fixture, state = self.fixture, self.stored_state()
        # The first open under a newer course adds one line to the history; no later one does.
        self.assertIn("curriculum_upgrade", self.call("open", "--root", self.root, home=False))
        before = self.folder_files()
        opened = self.call("open", "--root", self.root, home=False)
        self.assertEqual(opened["found"], 1)
        self.assertTrue(os.path.samefile(opened["home"], self.home))
        self.assertIs(opened["first_run"], False)
        self.assertEqual(opened["learner"],
                         {key: state["learner"][key] for key in ("name", "goal", "target", "interests")})
        self.assertEqual(opened["settings"], state["settings"])
        self.assertEqual(opened["gamification"]["xp"], fixture["xp"])
        status = self.call("status")
        self.assertEqual(status["gamification"]["xp"], fixture["xp"])
        self.assertEqual(status["gamification"]["streak"], {"current": state["streak"]["current"],
                                                            "longest": state["streak"]["longest"],
                                                            "last_study_day": state["streak"]["last_active"]})
        self.assertEqual(status["resume"]["step"], "finish_quiz")
        self.assertEqual(status["resume"]["quiz_id"], fixture["pending_quiz"])
        self.assertEqual(status["pending_quiz"]["answered"], fixture["pending_saved"])
        self.assertEqual([note["text"] for note in status["notes"]],
                         [note["text"] for note in state["learner"]["notes"]])
        self.assertEqual(status["preferences"], [item["text"] for item in state["learner"]["preferences"]])
        queue = self.call("session")["queue"]
        self.assertEqual((queue[0]["id"], queue[0]["kind"]), (fixture["lessons"][-1], "continue"))
        progress = self.call("progress")
        self.assertEqual(progress["gamification"]["xp"], fixture["xp"])
        self.assertEqual(progress["counts"]["total"], 550)
        self.assertEqual(progress["counts"]["unverified"],      # placed, and not yet quizzed
                         len([row for row in state["concepts"].values()
                              if row.get("seeded") and not row.get("attempts")]))
        pending = self.call("quiz", "status")
        self.assertIs(pending["pending"], True)
        self.assertEqual(pending["saved_answers"], json.loads(fixture["files"]["pending/quiz.json"])["saved_answers"])
        # The corrections read back as the earlier engine left them.
        review = {item["id"]: item for item in self.call("quiz", "review", fixture["amended_quiz"])["review"]}
        self.assertEqual(review["q3"]["verdict"], "correct")
        self.assertIn("You were right", review["q3"]["feedback"])
        self.assertEqual(review["q9"]["pattern"], "swaps_the_coordinates_of_a_point")
        self.assertEqual(review["q2"]["figure"]["path"], "charts/%s-q2.svg" % fixture["amended_quiz"])
        set_aside = self.call("quiz", "review", fixture["set_aside_quiz"])
        self.assertEqual(set_aside["score"], {"correct": 9, "percent": 100, "total": 9})
        self.assertIn("left out", set_aside["review"][1]["counted"])
        mixed = self.call("quiz", "review", fixture["mixed_quiz"])
        self.assertEqual([concept["id"] for concept in mixed["concepts"]], fixture["mixed_concepts"])
        projects = {project["id"]: project for project in self.call("project", "list")["projects"]}
        project = projects[fixture["project"]]
        self.assertEqual((project["status"], project["score"], project["attempts"]), ("passed", 82, 2))
        self.assertEqual(self.call("badges")["earned"], len(state["badges"]))
        self.call("forecast")
        self.call("mistakes")
        doctor = self.call("doctor")
        self.assertIs(doctor["healthy"], True)
        self.assertEqual(doctor["home"]["state"], "ok")
        self.assertEqual(doctor["home"]["seq"], state["seq"] + 1)
        self.assertEqual(doctor["home"]["history_events"], len(self.stored_events()) + 1)
        self.assertEqual(doctor["home"]["pending_quiz"]["quiz_id"], fixture["pending_quiz"])
        rebuilt = self.call("rebuild")
        self.assertIs(rebuilt["identical"], True)
        self.assertEqual((rebuilt["sections_that_differ"], rebuilt["concepts_that_differ"], rebuilt["applied"]),
                         ([], 0, False))
        # None of those commands wrote, touched or removed a file.
        self.assertEqual(self.folder_files(), before, "a command that only reads changed the folder")
        # And what the engine loads is the stored record, whole.
        self.assertSameRecord(self.loaded(), apart_from=("curriculum", "seq", "updated_at"))
        self.assertCourseChange(self.events()[-1])
        self.assertEqual(self.events()[:-1], self.stored_events())
        self.assertEqual(self.folder_files(), before)

    def test_only_the_progress_pages_and_an_export_are_written_by_the_commands_that_ask_for_them(self):
        # The files a command may write in a folder it has only opened: `dashboard` writes
        # the two progress pages again, and `export` adds its file under exports/. Nothing
        # else is written, and no other file is touched.
        before = self.folder_files()
        pages = self.call("dashboard")
        self.assertEqual(sorted(pages["dirty"]), ["PROGRESS.md", "dashboard.html"])
        after = self.folder_files()
        self.assertEqual(sorted(after), sorted(before))
        self.assertEqual(sorted(name for name in before if after[name] != before[name]),
                         ["PROGRESS.md", "dashboard.html"])
        exported = self.call("export")
        self.assertIs(exported["complete"], True)
        self.assertEqual(exported["dirty"], [exported["path"]])
        self.assertEqual(exported["carried"]["quiz_records"], 10)
        self.assertEqual(exported["carried"]["history_days"], 5)
        last = self.folder_files()
        self.assertEqual(sorted(set(last) - set(after)), [exported["path"]])
        self.assertEqual({name: value for name, value in last.items() if name != exported["path"]}, after)
        self.assertSameRecord(self.loaded())
        self.assertIs(self.call("doctor")["healthy"], True)

    def test_the_learner_goes_on_where_the_folder_left_off(self):
        fixture, state = self.fixture, self.stored_state()
        history_before = {name: text for name, text in fixture["files"].items() if name.startswith("history/")}
        # The quiz in progress is finished.
        recorded = self.finish_the_quiz_in_progress()
        concept = fixture["lessons"][-1]
        self.assertEqual(recorded["concept"]["id"], concept)
        self.assertIs(recorded["gate"]["newly"], True)
        earned = sum(grant["amount"] for grant in recorded["xp"])
        self.assertGreater(earned, 0)
        # A lesson is taught.
        new = next(item["id"] for item in self.call("session")["queue"] if item["kind"] == "new")
        self.assertNotIn(new, state["concepts"])
        self.call("lesson", "start", new)
        taught = self.call("lesson", "done", new, "--notes-file", self.words("# Notes\n\nA first look.\n"))
        earned += sum(grant["amount"] for grant in taught["xp"])
        self.assertTrue(self.read(taught["notes_path"]).endswith("# Notes\n\nA first look.\n"))
        # An earlier quiz is corrected: the last quiz on its concept, one answer marked wrong.
        wrong = fixture["last_review_wrong"]
        before = self.stored_record(fixture["last_review"])
        self.assertEqual(before["results"][int(wrong[1:]) - 1]["verdict"], "incorrect")
        amended = self.call("quiz", "amend", fixture["last_review"], "--file", self.write(
            {wrong: {"verdict": "correct", "basis": "key_error", "feedback": "You were right: my key was wrong."}}))
        self.assertEqual(amended["amended"], [wrong])
        self.assertEqual(amended["score"]["correct"], before["score"]["correct"] + 1)
        self.assertGreater(amended["mastery"]["after"], amended["mastery"]["before"])
        after = json.loads(self.read(self.quiz_file(fixture["last_review"])))
        self.assertEqual(after["amended"][wrong]["basis"], "key_error")
        self.assertEqual([entry["command"] for entry in after["log"]], ["record", "amend"])
        self.assertEqual(after["log"][0], before["log"][0], "what the earlier engine logged is kept as it was")
        # The record: only the three concepts worked on have changed rows.
        loaded = self.loaded()
        reviewed = after["concept"]
        changed = [cid for cid, row in loaded["concepts"].items() if row != state["concepts"].get(cid)]
        self.assertEqual(sorted(changed), sorted([concept, new, reviewed]))
        self.assertEqual(loaded["xp"]["total"], fixture["xp"] + earned)
        self.assertEqual(loaded["streak"]["current"], state["streak"]["current"] + 1)
        self.assertEqual(loaded["streak"]["previous_active"], state["streak"]["last_active"])
        self.assertEqual(loaded["projects"], state["projects"])
        self.assertEqual(loaded["learner"], state["learner"])
        self.assertEqual(loaded["schema_version"], state["schema_version"])
        # The history only grew: the stored day files are as they were, and each new event
        # took the next number and an origin of this folder.
        for name, text in history_before.items():
            self.assertEqual(self.read(name), text, name)
        events = self.events()
        self.assertEqual(events[:state["seq"] + 1], self.stored_events())
        self.assertCourseChange(events[state["seq"] + 1])
        added = events[state["seq"] + 2:]
        self.assertEqual([event["type"] for event in added],
                         ["quiz_save", "quiz_submit", "quiz_record", "lesson_start", "lesson_done", "quiz_amend"])
        self.assertEqual([event["seq"] for event in added], list(range(state["seq"] + 2, state["seq"] + 8)))
        for event in added:
            self.assertTrue(event["origin"].startswith(state["folder"] + "-%d-" % event["seq"]), event["origin"])
            self.assertEqual(event["engine"], constants.SKILL_VERSION)
        self.assertEqual(loaded["seq"], added[-1]["seq"])
        # A new export says complete, and the folder is healthy and rebuilds to itself.
        exported = self.call("export")
        self.assertIs(exported["complete"], True)
        self.assertEqual(exported["carried"]["quiz_records"], 11)
        self.assertEqual(exported["carried"]["history_days"], 6)
        self.assertTrue(os.path.isfile(os.path.join(self.home, *exported["path"].split("/"))))
        self.assertIs(self.call("doctor")["healthy"], True)
        self.assertIs(self.call("rebuild")["identical"], True)

    def test_the_quiz_in_progress_expires_as_long_after_it_was_written_as_a_new_one(self):
        # The quiz in progress keeps the time the earlier engine wrote it, and the present
        # engine counts the hours it allows from then: the saved answers were never graded.
        self.clock += timedelta(hours=constants.PENDING_QUIZ_TTL_HOURS)
        status = self.call("status")
        self.assertIsNone(status["pending_quiz"])
        self.assertEqual(status["expired_quiz"]["quiz_id"], self.fixture["pending_quiz"])
        self.assertEqual(status["expired_quiz"]["saved"], len(self.fixture["pending_saved"]))
        self.assertEqual(status["resume"]["step"], "take_quiz")
        expired = self.call("quiz", "status")
        self.assertIs(expired["pending"], False)
        self.assertEqual(expired["expired"], self.fixture["pending_quiz"])
        self.assertIs(self.call("doctor")["healthy"], True)
        self.assertSameRecord(self.loaded())

    def test_the_stored_export_is_imported_row_for_row_and_exported_again(self):
        fixture, state = self.fixture, self.stored_state()
        with open(EXPORT_115, "rb") as handle:
            export_before = (handle.read(), os.stat(EXPORT_115).st_mtime_ns)
        laptop = os.path.join(self.tmp, "laptop", "Etta")
        self.call("init", "--goal-minutes", 15, home=laptop)
        before = self.folder_files(laptop)
        # The dry run says what would come in, and changes nothing.
        dry = self.call("import", EXPORT_115, home=laptop)
        self.assertIs(dry["applied"], False)
        self.assertIs(dry["can_apply"], True)
        self.assertIs(dry["complete_at_export"], True)
        self.assertEqual(dry["exported_at"], fixture["last_command_at"])
        self.assertEqual((dry["unknown_ids"], dry["unknown_count"]), ([], 0))
        self.assertEqual(dry["would_import"]["learner"], state["learner"]["name"])
        self.assertEqual(dry["would_import"]["concepts"], len(state["concepts"]))
        self.assertEqual(dry["would_import"]["xp"], fixture["xp"])
        self.assertEqual(dry["would_import"]["projects"], 1)
        self.assertEqual(dry["carried"]["quiz_records"], 10)
        self.assertEqual(self.folder_files(laptop), before, "the dry run of an import changed the new folder")
        applied = self.call("import", EXPORT_115, "--apply", home=laptop)
        self.assertIs(applied["applied"], True)
        self.assertEqual(applied["imported"], dry["would_import"])
        self.assertEqual(applied["carried"], dry["carried"])
        # The record is the stored one: every concept row, the XP, the streak, the projects,
        # the learner and the settings. The import adds its own line ("imports"), gives the
        # new folder an id of its own, and is the newest event, after the change of course.
        loaded = self.loaded(laptop)
        self.assertSameRecord(loaded, apart_from=("activity", "curriculum", "folder", "imports", "seq",
                                                  "updated_at"))
        self.assertEqual(loaded["activity"]["seconds"], state["activity"]["seconds"])
        self.assertEqual(loaded["seq"], state["seq"] + 2)
        self.assertNotEqual(loaded["folder"], state["folder"])
        self.assertEqual(len(loaded["imports"]), 1)
        # Its files are the stored ones, byte for byte: the history, the quizzes, the lesson
        # pages, the charts, the projects, and the quiz in progress.
        for name, text in self.rest_of_the_record().items():
            self.assertEqual(self.read(name, laptop), text, name)
        events = self.events(laptop)
        self.assertEqual(events[:-2], self.stored_events(), "every stored event is there, with its origin")
        self.assertCourseChange(events[-2])
        self.assertEqual((events[-1]["type"], events[-1]["seq"]), ("import", state["seq"] + 2))
        self.assertTrue(events[-1]["origin"].startswith(loaded["folder"] + "-"))
        # The quiz in progress came with it, as it stood.
        here, there = self.call("quiz", "status"), self.call("quiz", "status", home=laptop)
        for key in ("pending", "quiz_id", "kind", "concept", "title", "phase", "questions", "answered",
                    "saved_answers"):
            self.assertEqual(there[key], here[key], key)
        status = self.call("status", home=laptop)
        self.assertEqual(status["gamification"]["xp"], fixture["xp"])
        self.assertEqual(status["resume"]["quiz_id"], fixture["pending_quiz"])
        projects = {project["id"]: project for project in self.call("project", "list", home=laptop)["projects"]}
        self.assertEqual(projects[fixture["project"]]["status"], "passed")
        review = {item["id"]: item for item in
                  self.call("quiz", "review", fixture["amended_quiz"], home=laptop)["review"]}
        self.assertEqual(review["q3"]["verdict"], "correct")
        self.assertIs(self.call("doctor", home=laptop)["healthy"], True)
        self.assertIs(self.call("rebuild", home=laptop)["identical"], True)
        # It is exported again, complete, and the learner finishes the quiz there.
        again = self.call("export", home=laptop)
        self.assertIs(again["complete"], True)
        self.assertEqual({key: again["carried"][key] for key in ("quiz_records", "quiz_reports", "quiz_figures",
                                                                 "lesson_files", "charts", "project_files")},
                         {key: dry["carried"][key] for key in ("quiz_records", "quiz_reports", "quiz_figures",
                                                               "lesson_files", "charts", "project_files")})
        self.assertEqual(again["carried"]["history_days"], dry["carried"]["history_days"] + 1)
        with zipfile.ZipFile(os.path.join(laptop, *again["path"].split("/"))) as archive:
            for name, text in self.rest_of_the_record().items():
                self.assertEqual(archive.read(name), text.encode("utf-8"), name)
        self.finish_the_quiz_in_progress(home=laptop)
        self.assertIs(self.call("export", home=laptop)["complete"], True)
        self.assertIs(self.call("doctor", home=laptop)["healthy"], True)
        # The stored export was only read, and the stored folder's copy was not touched by
        # anything done in the new one.
        with open(EXPORT_115, "rb") as handle:
            self.assertEqual((handle.read(), os.stat(EXPORT_115).st_mtime_ns), export_before)
        self.assertSameRecord(self.loaded())


if __name__ == "__main__":
    unittest.main()
