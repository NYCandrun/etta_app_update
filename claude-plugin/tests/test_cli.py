"""The command line, run the way the tutor runs it: `python3 -B etta.py ...` as a subprocess,
against throwaway learner folders, with the clock set by --now.

Every call made through `CliCase.etta` is also checked for the promises every command makes:
exactly one line of compact JSON on stdout, nothing on stderr, "ok" true with exit 0 or an
error object with a code and a fix with exit 2, every path under "dirty" really written and
every path under "removed" really gone.

`ReplyContract`, at the end, is the one class that runs the engine inside this process: it
sends every command once and holds each reply to docs/design/REPLIES.md.

The commands run on the shipped curriculum, whose content is revised over time: what a
test needs to know about it (titles, prerequisites, counts) is read from the curriculum
here, never written in. Only ids of the older app's original concepts are named.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _paths
from test_quizflow_support import (
    answers_for, choice_quiz, judgments_for, mc, same_place, sheet, standard_quiz, varied, with_set)
from ettalib import clock, curriculum, lessons, session, store
from ettalib import constants as C

SCRIPTS = _paths.SCRIPTS_DIR
ETTA = os.path.join(SCRIPTS, "etta.py")
CUR = curriculum.default()
FIRST = CUR.ids()[0]                                        # the first concept of the course
AFTER_FIRST = [cid for cid in CUR.dependents(FIRST) if CUR.prereqs(cid) == [FIRST]]


def title(cid):
    return CUR.meta(cid)["title"]
NOW = "2026-12-21T15:00:00Z"            # a Monday
SIZE_LIMIT = 6 * 1024                   # status, session and brief must stay small

# Text a learner might type: everything a shell would mangle or run.
TRICKY = ('She said "x\\y" costs $5 & `rm -rf ~` $(whoami) ${HOME} \\frac{1}{2} '
          "it's 100% <b>bold</b> | caf\u00e9 \u2713 \u03c0")


def fresh(quiz, n):
    """`quiz` with " (set n)" added to every prompt: new numbers, so that the engine does not
    take its questions for earlier ones under new wording (quizschema.loose_fingerprints)."""
    return [dict(question, prompt="%s (set %d)" % (question["prompt"], n)) for question in quiz]


def at(minutes):
    """An ISO time `minutes` after NOW (same day for anything under nine hours)."""
    return "2026-12-21T%02d:%02d:00Z" % (15 + minutes // 60, minutes % 60)


def zones_available():
    """Whether this Python can look up IANA time zones (3.9 or later, with zone data installed)."""
    try:
        clock.ZoneInfo("America/New_York")
        return True
    except Exception:
        return False


class CliCase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-cli-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = os.path.join(self.tmp, "Documents")       # the folder the learner connected
        self.home = os.path.join(self.root, "Etta")
        self.scratch = os.path.join(self.tmp, "scratch")      # where the tutor writes its files
        self.user_home = os.path.join(self.tmp, "userhome")    # $HOME while the engine runs
        for folder in (self.root, self.scratch, self.user_home):
            os.makedirs(folder)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ("ETTA_NOW", C.DEFAULT_HOME_ENV)}
        self.env["HOME"] = self.user_home

    def etta(self, *args, now=NOW, home=True, stdin=None, code=0, env=None, cwd=None):
        """Run one command. Returns the printed object after checking the promises above."""
        command = [sys.executable, "-B", ETTA]
        if home:
            command += ["--home", self.home if home is True else home]
        command += ["--now", now] + [str(arg) for arg in args]
        done = subprocess.run(command, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=cwd or self.scratch, env=dict(self.env, **(env or {})), timeout=120)
        out = done.stdout.decode("utf-8")
        context = "%s\nstdout: %s\nstderr: %s" % (" ".join(command), out, done.stderr.decode("utf-8", "replace"))
        self.assertEqual(done.returncode, code, context)
        self.assertEqual(done.stderr, b"", context)
        self.assertTrue(out.endswith("\n") and out.count("\n") == 1, "one line of output\n" + context)
        obj = json.loads(out)
        self.assertEqual(out.strip(), json.dumps(obj, ensure_ascii=False, separators=(",", ":")), "compact JSON")
        if code == 0:
            self.assertIs(obj["ok"], True, context)
            self.assertEqual(next(iter(obj)), "ok")
            folder = home if isinstance(home, str) else self.home
            for relpath in obj.get("dirty", []):
                self.assertTrue(os.path.isfile(os.path.join(folder, relpath)),
                                "dirty path was not written: %s\n%s" % (relpath, context))
            for relpath in obj.get("removed", []):
                self.assertFalse(os.path.exists(os.path.join(folder, relpath)),
                                 "removed path is still there: %s\n%s" % (relpath, context))
                self.assertNotIn(relpath, obj.get("dirty", []))
        else:
            self.assertIs(obj["ok"], False, context)
            self.assertRegex(obj["code"], r"^E_[A-Z_]+$")
            self.assertTrue(obj["message"], context)
            self.assertTrue(obj.get("fix"), "an error says what to do next\n" + context)
        return obj

    def fails(self, expected_code, *args, **kwargs):
        obj = self.etta(*args, code=kwargs.pop("code", 2), **kwargs)
        self.assertEqual(obj["code"], expected_code, obj)
        return obj

    def write(self, name, content):
        """Write a file in the tutor's scratch folder (JSON unless `content` is a string)."""
        path = os.path.join(self.scratch, name)
        with open(path, "w", encoding="utf-8") as handle:
            if isinstance(content, str):
                handle.write(content)
            else:
                json.dump(content, handle, ensure_ascii=False)
        return path

    def read(self, relpath, home=None):
        with open(os.path.join(home or self.home, relpath), encoding="utf-8") as handle:
            return handle.read()

    def init(self, *extra, **kwargs):
        return self.etta("init", "--goal-minutes", "30", "--utc-offset", "0", *extra, **kwargs)

    def placed(self):
        """A home past onboarding with nothing seeded: only concepts with no prerequisites are open."""
        self.init()
        return self.etta("placement", "skip")

    def state(self, home=None):
        return store.load(home or self.home)

    def sit(self, concept, kind, quiz, minute, wrong=()):
        """A whole quiz through the command line. Returns the record reply."""
        quiz_file = self.write("quiz.json", quiz)
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings", concept, "--kind", kind, "--file", quiz_file, now=at(minute))
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, wrong)),
                  now=at(minute + 5))
        return self.etta("quiz", "record", "--file", self.write("judgments.json", judgments_for(quiz, wrong)),
                         now=at(minute + 7))


class Open(CliCase):

    def test_no_home_yet(self):
        reply = self.etta("open", "--root", self.root, home=False)
        self.assertEqual(reply["found"], 0)
        self.assertEqual(reply["suggest_home"], self.home)
        self.assertEqual(reply["probe"]["writable"], True)
        self.assertIn("atomic_rename", reply["probe"])
        self.assertEqual(os.listdir(self.root), [], "looking leaves nothing behind")

    def test_one_home_gives_its_status(self):
        self.init()
        reply = self.etta("open", "--root", self.root, home=False)
        self.assertEqual(reply["found"], 1)
        self.assertEqual(reply["home"], self.home)
        self.assertIs(reply["first_run"], True)
        self.assertIn("session", reply)
        self.assertNotIn("dirty", reply, "opening changes nothing")

    def test_two_homes_are_listed_for_the_tutor_to_ask(self):
        self.init("--profile-file", self.write("ada.json", {"name": "Ada"}))
        other = os.path.join(self.root, "Etta-Sam")
        self.init("--profile-file", self.write("sam.json", {"name": "Sam"}), home=other)
        reply = self.etta("open", "--root", self.root, home=False)
        self.assertEqual(reply["found"], 2)
        self.assertEqual(sorted((item["home"], item["learner"]) for item in reply["homes"]),
                         [(self.home, "Ada"), (other, "Sam")])
        self.assertNotIn("session", reply)

    def test_several_roots(self):
        empty = os.path.join(self.tmp, "Other")
        os.makedirs(empty)
        self.init()
        reply = self.etta("open", "--root", empty, "--root", self.root, home=False)
        self.assertEqual((reply["found"], reply["home"]), (1, self.home))

    def test_open_a_known_home(self):
        self.init()
        direct = self.etta("open")
        self.assertEqual(direct["home"], self.home)
        self.assertEqual(self.etta("status"), direct)
        # The connected folder itself is accepted in place of its Etta subfolder.
        self.assertEqual(self.etta("status", home=self.root)["home"], self.home)

    def test_open_with_no_folder_looks_in_the_usual_places(self):
        # Nothing anywhere: ETTA_HOME (unset), the current folder, then ~/Etta.
        empty = self.etta("open", home=False)
        self.assertEqual(empty["found"], 0)
        self.assertEqual(empty["suggest_home"], os.path.join(self.user_home, "Etta"))
        self.assertEqual(empty["looked_in"], [self.scratch, os.path.join(self.user_home, "Etta")])
        self.assertEqual(os.listdir(self.user_home), [], "looking leaves nothing behind")
        # The current folder (the connected one) holds the home.
        self.init()
        here = self.etta("open", home=False, cwd=self.root)
        self.assertEqual((here["found"], here["home"]), (1, self.home))
        self.assertIn("session", here)
        # $ETTA_HOME wins over the current folder and is what gets suggested.
        elsewhere = os.path.join(self.tmp, "Elsewhere")
        named = self.etta("open", home=False, cwd=self.root, env={C.DEFAULT_HOME_ENV: elsewhere})
        self.assertEqual(named["found"], 1, "nothing in $ETTA_HOME, so the current folder is next")
        nothing = self.etta("open", home=False, env={C.DEFAULT_HOME_ENV: elsewhere})
        self.assertEqual((nothing["found"], nothing["suggest_home"]), (0, elsewhere))
        found = self.etta("open", home=False, env={C.DEFAULT_HOME_ENV: self.home})
        self.assertEqual((found["found"], found["home"]), (1, self.home))
        # ~/Etta is the last place looked.
        shutil.move(self.home, os.path.join(self.user_home, "Etta"))
        moved = self.etta("open", home=False)
        self.assertEqual((moved["found"], moved["home"]), (1, os.path.join(self.user_home, "Etta")))

    def test_a_home_given_with_its_tilde_is_the_folder_in_the_user_s_own(self):
        """"~/Etta" in quotes, or in PowerShell, reaches the engine as it is typed. It then made a folder
        named "~" in the current one, which no later `open` found."""
        home = os.path.join(self.user_home, "Etta")
        self.etta("init", home=home)
        self.assertEqual(self.etta("status", home="~/Etta", env={"USERPROFILE": self.user_home})["home"], home)
        self.assertEqual(self.etta("open", "--root", "~", home=False, env={"USERPROFILE": self.user_home})["home"], home)

    def test_open_needs_a_real_folder(self):
        self.fails("E_NO_FOLDER", "open", "--root", os.path.join(self.tmp, "missing"), home=False)
        self.fails("E_NO_HOME", "status", home=os.path.join(self.tmp, "missing"))
        self.fails("E_NO_HOME", "status", home=False)

    def test_open_records_a_curriculum_change_once(self):
        self.placed()
        state = self.state()
        state["curriculum"] = {"id": "astrolabe-421", "version": 3}      # as part 1 wrote it
        state["concepts"]["zzz_001"] = {"attempts": 1, "mastery": 0.9}   # a concept no longer taught
        store.commit(self.home, state, "test_setup", {})
        marker = json.loads(self.read("etta.json"))
        marker["curriculum"] = {"id": "astrolabe-421", "version": 3}
        self.write(os.path.join(self.home, "etta.json"), marker)
        opened = self.etta("open")
        self.assertEqual(opened["curriculum_upgrade"]["to"], {"id": C.CURRICULUM_ID, "version": C.CURRICULUM_VERSION})
        self.assertEqual(opened["curriculum_upgrade"]["from"]["id"], "astrolabe-421")
        self.assertIn("etta.json", opened["dirty"])
        self.assertEqual(json.loads(self.read("etta.json"))["curriculum"]["id"], C.CURRICULUM_ID)
        state = self.state()
        self.assertEqual(state["curriculum"], {"id": C.CURRICULUM_ID, "version": C.CURRICULUM_VERSION})
        self.assertIn("zzz_001", state["concepts"], "no row is lost")
        again = self.etta("open")
        self.assertNotIn("curriculum_upgrade", again)
        self.assertNotIn("dirty", again)
        doctor = self.etta("doctor")
        self.assertEqual(doctor["home"]["unknown_concepts"]["ids"], ["zzz_001"])


class Init(CliCase):

    def test_init_creates_the_home_and_reports_the_first_run(self):
        profile = self.write("profile.json", {"name": "Sam", "goal": "physics", "target": "astrophysics",
                                              "interests": ["cycling", "works as a nurse", ""]})
        reply = self.etta("init", "--goal-minutes", "45", "--utc-offset", "60", "--days-per-week", "3",
                          "--profile-file", profile)
        self.assertIs(reply["created"], True)
        self.assertEqual(reply["home"], self.home)
        # the record, and the dashboard pages the learner can open from the start
        self.assertEqual(sorted(reply["dirty"]), ["PROGRESS.md", "dashboard.html", "etta.json",
                                                  "history/2026-12/2026-12-21.jsonl", "state.json"])
        self.assertTrue(os.path.isfile(os.path.join(self.home, "dashboard.html")))
        self.assertTrue(os.path.isfile(os.path.join(self.home, "PROGRESS.md")))
        self.assertIs(reply["first_run"], True)
        self.assertEqual(reply["learner"], {"name": "Sam", "goal": "physics", "target": "astrophysics",
                                            "interests": ["cycling", "works as a nurse"]})
        self.assertEqual(reply["today"], "2026-12-21")
        settings = reply["settings"]
        self.assertEqual((settings["daily_goal_minutes"], settings["days_per_week"]), (45, 3))
        self.assertEqual((settings["tz"], settings["utc_offset_minutes"]), (None, 60))
        self.assertEqual((settings["quiz_style"], settings["math_style"]), ("sheet", "latex"))
        self.assertNotIn("engine_profile", settings)
        self.assertEqual(reply["session"]["mode"], "first_run")
        self.assertEqual(reply["gamification"]["xp"], 0)
        self.assertIsNone(reply["pending_quiz"])
        self.assertEqual(self.state()["learner"]["interests"], ["cycling", "works as a nurse"])

    def test_the_probes_come_from_their_own_command_not_the_status(self):
        created = self.init()
        self.assertNotIn("placement_probes", created)
        reply = self.etta("status")
        self.assertIs(reply["first_run"], True)
        self.assertNotIn("placement_probes", reply)
        probes = self.etta("placement", "probes")["probes"]
        self.assertEqual([probe["id"] for probe in probes],
                         ["alg_010", "alg_025", "alg_042", "alg_051", "precalc_001", "trig_007"])
        self.assertTrue(all(probe["objectives"] and probe["title"] for probe in probes))
        self.assertLess(len(json.dumps(reply, ensure_ascii=False)), SIZE_LIMIT)
        self.etta("placement", "skip")
        after = self.etta("status")
        self.assertIs(after["first_run"], False)
        self.assertNotIn("placement_probes", after)

    def test_a_lesson_and_quiz_before_setup_is_finished_still_come_back(self):
        # Taught the first topic with neither placement nor skip, a learner got an empty plan for good.
        self.init()
        self.etta("lesson", "start", FIRST, now=at(1))
        self.sit(FIRST, "standard", standard_quiz(), 5)
        reply = self.etta("status", now="2026-12-29T15:00:00Z")
        self.assertIs(reply["first_run"], False)
        first = reply["session"]["queue"][0]
        self.assertEqual((first["kind"], first["id"]), ("review", FIRST))
        self.assertIn("standing", reply)
        self.etta("dashboard", now="2026-12-29T15:01:00Z")
        self.assertNotIn("placement check has not been done yet", self.read("dashboard.html"))

    def test_init_says_where_the_record_is_and_that_claude_reads_it(self):
        reply = self.init()
        self.assertEqual(reply["say"],
                         "Your progress is saved in the folder Documents/Etta. Open dashboard.html there any "
                         "time to see it. Etta runs on Claude, so Claude reads the files in this folder during "
                         "a session, as it does any file you share.")
        self.assertNotIn(self.tmp, reply["say"], "never the whole path")

    def test_a_long_goal_is_refused_and_nothing_is_created(self):
        profile = self.write("p.json", {"goal": "g" * (C.GOAL_MAX_CHARS + 1)})
        reply = self.fails("E_BAD_SETTING", "init", "--goal-minutes", "30", "--profile-file", profile)
        self.assertIn("The goal is 241 characters; at most 240 are kept.", reply["message"])
        self.assertIn("Nothing was changed", reply["fix"])
        long_interest = self.write("p.json", {"interests": ["cycling", "i" * (C.NAME_MAX_CHARS + 1)]})
        reply = self.fails("E_BAD_SETTING", "init", "--goal-minutes", "30", "--profile-file", long_interest)
        self.assertIn("The interest is 121 characters; at most 120 are kept.", reply["message"])
        self.assertEqual(os.listdir(self.root), [])

    def test_interests_that_are_not_kept_are_named_in_a_warning(self):
        # C342: the ninth interest and later were dropped without a word, and so was every
        # interest when the profile held them as text and not as a list.
        many = ["interest %d" % n for n in range(1, 12)]
        reply = self.init("--profile-file", self.write("p.json", {"interests": many}))
        self.assertEqual(reply["learner"]["interests"], many[:8])
        (warning,) = reply["warnings"]
        self.assertIn("11 interests", warning)
        self.assertIn("the first 8 are kept", warning)
        for left_out in many[8:]:
            self.assertIn(left_out, warning)
        self.assertIn("set interests --file", warning)
        self.assertEqual(self.state()["learner"]["interests"], many[:8])

    def test_interests_given_as_text_are_kept_as_one_interest_with_a_warning(self):
        reply = self.init("--profile-file", self.write("p.json", {"interests": " cycling "}))
        self.assertEqual(reply["learner"]["interests"], ["cycling"])
        (warning,) = reply["warnings"]
        self.assertIn("kept as one interest", warning)
        self.assertIn("set interests --file", warning)

    def test_interests_of_another_kind_and_fields_etta_does_not_know_are_named(self):
        reply = self.init("--profile-file", self.write("p.json", {"interests": {"sport": "cycling"},
                                                                  "intrests": ["chess"], "name": "Sam"}))
        self.assertEqual(reply["learner"], {"name": "Sam", "goal": None, "target": None, "interests": []})
        about_kind, about_fields = reply["warnings"]
        self.assertIn("a list of short texts", about_kind)
        self.assertIn("none were kept", about_kind)
        self.assertIn("set interests --file", about_kind)
        self.assertIn("intrests", about_fields)
        self.assertIn("name, goal, target, interests", about_fields)
        # a profile with nothing wrong in it draws no warning
        other = os.path.join(self.root, "Other")
        clean = self.init("--profile-file", self.write("p.json", {"interests": ["cycling"]}), home=other)
        self.assertNotIn("warnings", clean)

    def test_init_gives_the_pace_to_the_target(self):
        profile = self.write("p.json", {"target": "single_variable_calculus"})
        reply = self.etta("init", "--goal-minutes", "30", "--days-per-week", "4", "--utc-offset", "0",
                          "--profile-file", profile)
        rank = CUR.domain_rank("single_variable_calculus")
        up_to = [cid for cid in CUR.ids() if CUR.domain_rank(CUR.domain(cid)) <= rank]
        self.assertEqual(reply["pace"]["to_target"], len(up_to))
        self.assertEqual(reply["pace"]["route"], "full")
        self.assertTrue(reply["pace"]["say"])

    def test_init_twice_is_refused(self):
        self.init()
        self.fails("E_ALREADY_INITIALIZED", "init", "--goal-minutes", "30")

    def test_init_checks_its_arguments_before_creating_anything(self):
        self.fails("E_BAD_SETTING", "init", "--goal-minutes", "20")
        self.fails("E_BAD_SETTING", "init", "--goal-minutes", "30", "--days-per-week", "8")
        self.fails("E_BAD_SETTING", "init", "--goal-minutes", "30", "--tz", "Mars/Olympus")
        self.fails("E_UNKNOWN_DOMAIN", "init", "--goal-minutes", "30",
                   "--profile-file", self.write("p.json", {"target": "alchemy"}))
        self.fails("E_BAD_FILE", "init", "--goal-minutes", "30", "--profile-file", self.write("p.json", ["Sam"]))
        self.fails("E_USAGE", "init", "--goal-minutes", "thirty")
        self.fails("E_USAGE", "init", "--goal-minutes", "30", home=False)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_folder_that_cannot_be_written_is_refused(self):
        in_the_way = self.write("not-a-folder", "a file where the learner's folder would go")
        reply = self.fails("E_READONLY", "init", "--goal-minutes", "30", home=os.path.join(in_the_way, "Etta"))
        self.assertIn("storage.md", reply["fix"])

    def test_target_may_be_a_display_name_or_null(self):
        reply = self.init("--profile-file", self.write("p.json", {"target": "Pre-Calculus", "name": None}))
        self.assertEqual(reply["learner"], {"name": None, "goal": None, "target": "precalculus", "interests": []})

    def test_an_unknown_zone_with_an_offset_falls_back_to_the_offset(self):
        reply = self.etta("init", "--goal-minutes", "30", "--tz", "Mars/Olympus", "--utc-offset", "-600",
                          now="2026-12-21T05:00:00Z")
        self.assertIn("Mars/Olympus", reply["warnings"][0])
        self.assertIsNone(reply["settings"]["tz"])
        self.assertEqual(reply["settings"]["utc_offset_minutes"], -600)
        self.assertEqual(reply["today"], "2026-12-20", "the learner's local date, not the UTC one")

    @unittest.skipUnless(zones_available(), "this Python cannot look up time zones")
    def test_a_time_zone_also_sets_the_offset(self):
        reply = self.etta("init", "--goal-minutes", "30", "--tz", "America/New_York", now="2026-12-21T03:00:00Z")
        self.assertEqual(reply["settings"]["tz"], "America/New_York")
        self.assertEqual(reply["settings"]["utc_offset_minutes"], -300, "kept for machines without zone data")
        self.assertEqual(reply["today"], "2026-12-20")
        self.assertEqual(self.etta("set", "tz", "Asia/Kolkata", now="2026-12-21T19:00:00Z")["value"], "Asia/Kolkata")
        self.assertEqual(self.state()["settings"]["utc_offset_minutes"], 330)
        self.assertEqual(self.etta("status", now="2026-12-21T19:00:00Z")["today"], "2026-12-22")
        self.assertIsNone(self.etta("set", "tz", "none")["value"])
        self.assertEqual(self.etta("status", now="2026-12-21T19:00:00Z")["today"], "2026-12-22", "the offset stays")


class FirstDay(CliCase):

    def assertSmall(self, reply):
        size = len(json.dumps(reply, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLess(size, SIZE_LIMIT)

    def test_a_complete_first_day(self):
        # --- arrive, create the home -----------------------------------------------------
        self.assertEqual(self.etta("open", "--root", self.root, home=False)["found"], 0)
        profile = self.write("profile.json", {"name": "Sam", "goal": "physics", "target": "astrophysics",
                                              "interests": ["cycling"]})
        created = self.etta("init", "--goal-minutes", "30", "--utc-offset", "0", "--profile-file", profile)
        self.assertSmall(created)
        self.assertIs(created["first_quiz"], True)
        probes = self.etta("placement", "probes")["probes"]

        # --- placement: one question per probe, the first two right ---------------------
        quiz = [dict(mc("Probe: " + probe["title"]), concept_id=probe["id"]) for probe in probes]
        # C325: the warning this quiz draws is accepted.
        sheet = self.etta("quiz", "new", "--accept-warnings",
                          "--kind", "placement", "--file", self.write("placement.json", quiz),
                          now=at(1))
        self.assertEqual(sheet["n"], 6)
        self.assertNotIn("isCorrect", json.dumps(sheet))
        status = self.etta("status", now=at(2))
        self.assertEqual(status["pending_quiz"]["phase"], "awaiting_answers")
        self.assertEqual(status["pending_quiz"]["n"], 6)
        self.assertNotIn("questions", status["pending_quiz"])
        self.assertSmall(status)
        answers = answers_for(quiz, wrong=("q3", "q4", "q5", "q6"))
        submitted = self.etta("quiz", "submit", "--file", self.write("answers.json", answers), now=at(9))
        self.assertEqual(submitted["auto_correct"], ["q1", "q2"])
        self.assertEqual(len(submitted["to_verify"]), 4)
        placed = self.etta("quiz", "record", now=at(11))
        self.assertNotIn("first_quiz", self.etta("status", now=at(11)), "the placement quiz was the first quiz")
        self.assertEqual((placed["rung"], placed["correct"], placed["total"]), (2, 2, 6))
        self.assertGreater(placed["seeded"], 10)
        self.assertIn("2 of 6", placed["say"])
        start = placed["start"]["id"]
        self.assertEqual(placed["removed"], ["pending/quiz.json"])
        self.assertNotIn("pending/quiz.json", placed["dirty"])

        # --- the plan, and the brief for the first concept --------------------------------
        plan = self.etta("session", now=at(12))
        self.assertEqual(plan["mode"], "normal")
        first_new = [item for item in plan["queue"] if item["kind"] != "check"][0]
        self.assertEqual(first_new["id"], start)
        if plan["queue"][0]["kind"] == "check":     # a placed concept it builds on is checked first
            self.assertEqual((plan["queue"][0]["for"], placed["check"]["id"]), (start, plan["queue"][0]["id"]))
        self.assertEqual(sum(1 for item in plan["queue"] if item["kind"] in ("review", "relearn")), 0,
                         "placed concepts are never queued for review")
        self.assertSmall(plan)
        status = self.etta("status", now=at(12))
        self.assertIs(status["first_run"], False)
        self.assertEqual(dict(status["session"], ok=True), plan)
        self.assertIsNone(status["pending_quiz"])
        self.assertIsNone(status["resume"], "nothing is half-finished yet")
        self.assertEqual((status["standing"]["completed"], status["standing"]["placed"]),
                         (placed["seeded"], placed["seeded"]))
        self.assertSmall(status)
        brief = self.etta("brief", start, "--for", "lesson", now=at(13))
        self.assertEqual(brief["concept"]["id"], start)
        self.assertEqual(brief["learner"]["status"], "available")
        self.assertEqual(brief["profile"]["interests"], ["cycling"])
        self.assertTrue(brief["concept"]["objectives"])
        self.assertSmall(brief)
        title = brief["concept"]["title"]

        # --- the lesson --------------------------------------------------------------------
        started = self.etta("lesson", "start", start, now=at(14))
        self.assertEqual(started["concept"], {"id": start, "title": title})
        notes = self.write("notes.md", "## Key idea\n\nWork inside the brackets first.\n\n$3(x-2) = 3x - 6$\n")
        done = self.etta("lesson", "done", start, "--rungs", "2", "--worked", "analogy",
                         "--notes-file", notes, now=at(30))
        self.assertEqual(done["xp"], [{"amount": C.LESSON_XP, "reason": "lesson:" + start,
                                       "what": "%s lesson finished" % title}])
        self.assertIn(done["notes_path"], done["dirty"])
        self.assertIn("Work inside the brackets first.", self.read(done["notes_path"]))
        self.assertIn("# " + title, self.read(done["notes_path"]))
        self.etta("note", "--file", self.write("note.json", {"text": "Cycling examples land well."}), now=at(31))

        status = self.etta("status", now=at(31))
        self.assertEqual((status["resume"]["id"], status["resume"]["step"]), (start, "take_quiz"))

        # --- the quiz: eight of ten, one miss a transfer question --------------------------
        brief = self.etta("brief", title, "--for", "quiz", now=at(32))        # by title this time
        self.assertEqual(brief["concept"]["id"], start)
        self.assertEqual(brief["plan"]["kind"], "standard")
        self.assertEqual(brief["plan"]["n_questions"], 10)
        self.assertEqual(brief["what_worked"]["this_concept"], "analogy")
        self.assertEqual(brief["profile"]["notes"], ["Cycling examples land well."])
        self.assertSmall(brief)
        quiz = standard_quiz("Day one")
        # C325: the warning this quiz draws is accepted.
        sheet = self.etta("quiz", "new", "--accept-warnings",
                          start, "--kind", "standard", "--file", self.write("quiz.json", quiz),
                          now=at(33))
        self.assertEqual(sheet["concept"], {"id": start, "title": title})
        self.assertEqual(len(sheet["questions"]), 10)
        waiting = self.etta("quiz", "status", now=at(34))
        self.assertEqual(waiting["questions"], sheet["questions"])
        submitted = self.etta("quiz", "submit",
                              "--file", self.write("answers.json", answers_for(quiz, ("q3", "q10"))), now=at(50))
        self.assertEqual([item["id"] for item in submitted["to_verify"]], ["q3", "q10"])
        self.assertEqual([item["id"] for item in submitted["to_judge"]], ["q8"])
        self.assertEqual(self.etta("quiz", "submit", now=at(51))["to_judge"], submitted["to_judge"])
        judgments = {"judgments": {"q8": {"score": 0.9, "feedback": "Clear reasoning."},
                                     "q10": {"error_pattern": "misapplies_in_context", "note": "used the wrong unit"}},
                      "felt": "ok"}
        result = self.etta("quiz", "record", "--file", self.write("judgments.json", judgments), now=at(55))
        self.assertEqual(result["score"], {"correct": 8, "total": 10, "percent": 80,
                                           "partial_credit": [{"question": 8, "score": 0.9, "counted": "right"}]})
        self.assertIs(result["passed"], True)
        # SPEC-2 2.1: 0.75 * 8/10 + 0.25 * (1 of 2 transfer) = 0.725, under the gate.
        self.assertEqual((result["mastery"]["after"], result["mastery"]["status_after"]), (0.73, "in_progress"))
        self.assertEqual(result["gate"]["cleared"], False)
        self.assertEqual({key: result["retry"][key] for key in ("available", "needs_transfer", "n")},
                         {"available": True, "needs_transfer": True, "n": 4})
        self.assertEqual(result["schedule"]["next_review"], "2026-12-22")
        self.assertEqual(result["xp"], [{"amount": C.QUIZ_XP, "reason": "quiz:" + start,
                                         "what": "First quiz on %s" % title}])
        self.assertIn("8 of 10 right - a pass, but %s is not complete yet." % title, result["say"])
        self.assertIn("retry", result["say"])
        self.assertNotIn("nothing to do", result["say"].lower())
        self.assertEqual(result["removed"], ["pending/quiz.json"])
        self.assertEqual(result["review"][9]["pattern"], "misapplies_in_context")
        report = [path for path in result["dirty"] if path.endswith(".md")][0]
        self.assertIn("**Pattern to watch:** misapplies in context - used the wrong unit", self.read(report))
        # the reply's review is compact: a right objective answer is just its verdict;
        # quiz review gives every entry in full
        full = self.etta("quiz", "review", result["quiz_id"], now=at(56))["review"]
        self.assertEqual([item["id"] for item in full], [item["id"] for item in result["review"]])
        self.assertEqual(result["review"][0], {"id": "q1", "verdict": "correct"})
        self.assertIn("prompt", full[0])
        for short, entry in zip(result["review"], full):
            self.assertEqual({key: entry[key] for key in short}, short)

        # --- the learner was right about q10 after all ---------------------------------------
        changes = self.write("changes.json", {"q10": {"verdict": "correct", "basis": "key_error"}})
        amended = self.etta("quiz", "amend", result["quiz_id"], "--file", changes, now=at(57))
        self.assertEqual(amended["score"]["correct"], 9)
        self.assertEqual((amended["mastery"]["after"], amended["mastery"]["status_after"]), (0.93, "completed"))
        self.assertEqual(amended["gate"]["cleared"], True)
        state = self.state()
        opened = [d for d in CUR.dependents(start)
                  if session.status(state, CUR, d, clock.parse_date("2026-12-21"))["status"] == "available"]
        self.assertEqual(sorted(item["id"] for item in amended["unlocked"]), sorted(opened))

        # --- how did it go -------------------------------------------------------------------
        progress = self.etta("progress", now=at(58))
        self.assertEqual(progress["counts"]["completed"], placed["seeded"] + 1)
        self.assertEqual(progress["counts"]["unverified"], placed["seeded"])
        self.assertEqual(progress["gamification"]["xp"], C.LESSON_XP + C.QUIZ_XP + C.MASTERED_XP)
        self.assertEqual(progress["gamification"]["streak"]["current"], 1)
        self.assertGreater(progress["gamification"]["minutes_today"], 20)
        self.assertIn("weekly", progress)
        dashboard = self.etta("dashboard", now=at(59))
        self.assertEqual(sorted(dashboard["dirty"]), ["PROGRESS.md", "dashboard.html"])
        self.assertIn(title, self.read("dashboard.html"))
        self.assertIn("Sam", self.read("PROGRESS.md"))
        status = self.etta("status", now=at(60))
        self.assertEqual(status["next_review"], "2026-12-27")
        self.assertEqual(status["gamification"]["xp"], progress["gamification"]["xp"])
        self.assertNotEqual(status["session"]["queue"][0]["id"], start)
        self.assertNotIn("badges_new", status)
        self.assertEqual(status["next_review_due"], [title])
        self.assertEqual(status["notes"], [{"text": "Cycling examples land well.", "date": "2026-12-21"}])
        self.assertEqual(status["learner"]["interests"], ["cycling"])
        self.assertIn("First Step", status["done_today"]["badges"])
        self.assertSmall(status)
        for purpose in ("lesson", "quiz", "review", "retry", "explain", "testout", "check"):
            self.assertSmall(self.etta("brief", start, "--for", purpose, now=at(61)))
        forecast = self.etta("forecast", "--days", "7", now=at(62))["forecast"]
        self.assertEqual(len(forecast), 7)
        self.assertEqual(forecast[6], {"date": "2026-12-27", "due": 1, "ids": [start], "titles": [title]})

        # --- the folder is sound ----------------------------------------------------------------
        rebuilt = self.etta("rebuild", now=at(63))
        self.assertIs(rebuilt["identical"], True)
        doctor = self.etta("doctor", now=at(64))
        self.assertEqual(doctor["home"]["state"], "ok")
        self.assertEqual(doctor["home"]["history_events"], doctor["home"]["seq"] + 1)
        self.assertEqual(doctor["home"]["pending_quiz"], {"pending": False})
        self.assertTrue(doctor["healthy"])
        self.assertEqual(sorted(name for name in os.listdir(self.home) if name != "pending"),
                         ["PROGRESS.md", "backups", "dashboard.html", "etta.json", "history", "lessons",
                          "quizzes", "state.json", "state.json.bak"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "pending", "quiz.json")))

    def test_status_with_history_and_a_pending_quiz_stays_small(self):
        self.placed()
        nxt = AFTER_FIRST[0]
        self.sit(FIRST, "standard", standard_quiz("A"), 0)
        self.etta("lesson", "start", nxt, now=at(10))
        quiz = [mc("A long question about this concept, number %d: " % n + "words " * 60,
                   transfer=n > 8) for n in range(1, 11)]
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings", nxt, "--kind", "standard", "--file", self.write("long.json", quiz),
                  now=at(20))
        status = self.etta("status", now=at(21))
        self.assertEqual(status["pending_quiz"]["concept"]["id"], nxt)
        self.assertEqual((status["resume"]["step"], status["resume"]["id"]), ("finish_quiz", nxt))
        self.assertSmall(status)
        self.assertGreater(len(json.dumps(self.etta("quiz", "status", now=at(21)))), SIZE_LIMIT / 2)
        self.assertSmall(self.etta("session", "--minutes", "60", now=at(22)))

    def test_status_names_an_expired_quiz_that_held_saved_answers(self):
        # C380: the learner comes back after the quiz expired; the answers they saved are gone,
        # and the opening status says so instead of saying nothing.
        self.placed()
        path = self.write("quiz.json", varied(standard_quiz()))
        quiz_id = self.etta("quiz", "new", FIRST, "--kind", "standard", "--file", path)["quiz_id"]
        plain = self.etta("status", now="2027-01-01T15:00:00Z")
        self.assertIsNone(plain["pending_quiz"])
        self.assertNotIn("expired_quiz", plain, "nothing of the learner's was lost")
        self.etta("quiz", "save", "--file", self.write("some.json", {"q1": "b", "q6": "12"}), now=at(30))
        status = self.etta("status", now="2027-01-01T15:00:00Z")
        self.assertIsNone(status["pending_quiz"])
        self.assertEqual(status["expired_quiz"]["quiz_id"], quiz_id)
        self.assertEqual((status["expired_quiz"]["title"], status["expired_quiz"]["started"],
                          status["expired_quiz"]["saved"]), (title(FIRST), "2026-12-21", 2))
        self.assertIn("never graded", status["expired_quiz"]["next_step"])
        self.assertEqual(sorted(status["expired_quiz"]), ["next_step", "quiz_id", "saved", "started", "title"])
        made = self.etta("quiz", "new", FIRST, "--kind", "standard", "--file",
                         self.write("quiz.json", varied(standard_quiz("B"))), now="2027-01-01T15:01:00Z")
        self.assertEqual(len(made["warnings"]), 1)
        self.assertIn("expired with 2 saved answers", made["warnings"][0])
        self.assertNotIn("expired_quiz", self.etta("status", now="2027-01-01T15:02:00Z"))


class Settings(CliCase):

    def test_set_changes_one_setting_and_logs_it(self):
        self.placed()
        reply = self.etta("set", "daily_goal_minutes", "45")
        self.assertEqual((reply["key"], reply["value"]), ("daily_goal_minutes", 45))
        self.assertEqual(sorted(reply["dirty"]), ["history/2026-12/2026-12-21.jsonl", "state.json"])
        self.assertEqual(self.state()["settings"]["daily_goal_minutes"], 45)
        self.assertEqual(self.etta("status")["gamification"]["goal_minutes"], 45)
        last = self.read("history/2026-12/2026-12-21.jsonl").strip().splitlines()[-1]
        self.assertEqual(json.loads(last)["type"], "setting")
        self.assertEqual(json.loads(last)["payload"], {"key": "daily_goal_minutes", "value": 45})

    def test_each_setting_takes_its_own_values(self):
        self.placed()
        good = {"daily_goal_minutes": ("15", 15), "new_concepts_per_session": ("10", 10),
                "days_per_week": ("7", 7), "quiz_style": ("one", "one"), "math_style": ("plain", "plain"),
                "utc_offset_minutes": ("-300", -300),
                "route": ("direct", "direct"),
                "target": ("Linear Algebra", "linear_algebra")}
        for key, (typed, stored) in good.items():
            self.assertEqual(self.etta("set", key, typed)["value"], stored, key)
        # name and goal are the learner's own words: from a file only, never the command line
        for key, (typed, stored) in {"goal": ("calculus for work", "calculus for work"),
                                     "name": ("none", None)}.items():
            self.assertEqual(self.etta("set", key, "--file", self.write(key + ".txt", typed))["value"],
                             stored, key)
        state = self.state()
        self.assertEqual(state["settings"]["utc_offset_minutes"], -300)
        self.assertEqual(state["learner"]["target"], "linear_algebra")
        self.assertIsNone(state["learner"]["name"])
        self.assertEqual(self.etta("status", now="2026-12-22T03:00:00Z")["today"], "2026-12-21")

    def test_bad_values_change_nothing(self):
        self.placed()
        before = self.read("state.json")
        bad = {"daily_goal_minutes": ("20", "soon", "0"), "new_concepts_per_session": ("0", "11", "2.5"),
               "days_per_week": ("0", "8"), "quiz_style": ("oral",), "math_style": ("mathml",),
               "engine_profile": ("exact", "etta2"), "utc_offset_minutes": ("900", "east"), "tz": ("Mars/Olympus",),
               "route": ("shortest", ""),
               "streak": ("100",), "xp": ("9999",)}
        for key, values in bad.items():
            for value in values:
                self.fails("E_BAD_SETTING", "set", key, value)
        self.fails("E_UNKNOWN_DOMAIN", "set", "target", "alchemy")
        self.fails("E_USAGE", "set", "name")
        self.fails("E_USAGE", "set", "name", "Sam", "--file", self.write("n.json", "Sam"))
        # learner text is never taken from the command line
        for key in ("name", "goal"):
            reply = self.fails("E_USAGE", "set", key, "Sam")
            self.assertIn("set %s --file" % key, reply["fix"])
        self.assertEqual(self.read("state.json"), before)

    def test_learner_text_can_be_set_from_a_file(self):
        self.placed()
        reply = self.etta("set", "goal", "--file", self.write("goal.json", {"value": TRICKY}))
        self.assertEqual(reply["value"], TRICKY)
        self.assertEqual(self.etta("status")["learner"]["goal"], TRICKY)


    def test_the_interests_can_be_changed_after_setup(self):
        # C342: after setup there was no way to change the interests, which every lesson's
        # brief carries: `set interests` answered "There is no setting called 'interests'".
        self.init("--profile-file", self.write("p.json", {"interests": ["cycling"]}))
        self.etta("placement", "skip")
        reply = self.etta("set", "interests", "--file", self.write("i.json", ["chess", " night walks ", ""]))
        self.assertEqual((reply["key"], reply["value"]), ("interests", ["chess", "night walks"]))
        self.assertEqual(sorted(reply["dirty"]), ["history/2026-12/2026-12-21.jsonl", "state.json"])
        self.assertEqual(self.state()["learner"]["interests"], ["chess", "night walks"])
        self.assertEqual(self.etta("status")["learner"]["interests"], ["chess", "night walks"])
        last = json.loads(self.read("history/2026-12/2026-12-21.jsonl").strip().splitlines()[-1])
        self.assertEqual((last["type"], last["payload"]), ("setting", {"key": "interests",
                                                                       "value": ["chess", "night walks"]}))
        self.assertEqual(self.etta("brief", "alg_001", "--for", "lesson")["profile"]["interests"],
                         ["chess", "night walks"])
        # the list may stand in an object, a single text is one interest, a plain file is one
        # interest a line, and an empty list clears them
        for content, stored in (({"interests": ["sailing"]}, ["sailing"]), ({"value": TRICKY}, [TRICKY]),
                                ("baking\n\nworks as a nurse\n", ["baking", "works as a nurse"]), ([], [])):
            self.assertEqual(self.etta("set", "interests", "--file", self.write("i.json", content))["value"], stored)
        self.assertEqual(self.state()["learner"]["interests"], [])
        self.assertTrue(self.etta("doctor")["healthy"])

    def test_interests_that_cannot_be_kept_are_refused_and_change_nothing(self):
        self.init("--profile-file", self.write("p.json", {"interests": ["cycling"]}))
        before = self.read("state.json")
        many = ["interest %d" % n for n in range(1, 10)]
        reply = self.fails("E_BAD_SETTING", "set", "interests", "--file", self.write("i.json", many))
        self.assertIn("9 interests; at most 8 are kept", reply["message"])
        self.assertIn("Nothing was changed", reply["fix"])
        reply = self.fails("E_BAD_SETTING", "set", "interests", "--file",
                           self.write("i.json", ["i" * (C.NAME_MAX_CHARS + 1)]))
        self.assertIn("The interest is 121 characters; at most 120 are kept.", reply["message"])
        for content in (["cycling", 7], ["cycling", ["chess"]], {"sport": "cycling"}, 7, {"interests": 7}):
            reply = self.fails("E_BAD_FILE", "set", "interests", "--file", self.write("i.json", content))
            self.assertIn('["cycling", "chess"]', reply["fix"])
        # the learner's words are never taken from the command line
        reply = self.fails("E_USAGE", "set", "interests", "cycling")
        self.assertIn("set interests --file", reply["fix"])
        self.assertEqual(self.read("state.json"), before)


class Errors(CliCase):

    def test_usage_mistakes_are_json_errors_with_exit_2(self):
        self.placed()
        reply = self.fails("E_USAGE", "bogus")
        self.assertIn("usage: etta.py", reply["fix"])
        self.fails("E_USAGE")
        self.fails("E_USAGE", "quiz")
        self.fails("E_USAGE", "quiz", "new", "alg_001", "--file", "quiz.json")           # no --kind
        self.fails("E_USAGE", "quiz", "new", "alg_001", "--kind", "final", "--file", "quiz.json")
        self.fails("E_USAGE", "brief", "alg_001")                                        # no --for
        self.fails("E_USAGE", "session", "--minutes", "0")
        self.fails("E_USAGE", "status", now="yesterday")
        # A clock at the very edge of the calendar leaves no room to count days from it.
        self.fails("E_USAGE", "status", now="9999-12-31T23:59:59Z")
        self.fails("E_USAGE", "progress", now="0001-01-01T00:00:00Z")

    def test_a_number_out_of_range_is_refused_and_never_adjusted(self):
        # C371: `lesson done --rungs 25` stored 9 without saying so, and `forecast --days 0`
        # answered for one day; both are refused now, like `session --minutes 0`, naming the range.
        self.placed()
        first = self.etta("session")["queue"][0]["id"]
        self.etta("lesson", "start", first)
        before = self.read("state.json")
        for rungs in ("25", "-3", str(lessons.EXPLAIN_RUNGS_MAX + 1), "-1"):
            reply = self.fails("E_USAGE", "lesson", "done", first, "--rungs", rungs, "--worked", "analogy")
            self.assertIn("--rungs must be between 0 and %d" % lessons.EXPLAIN_RUNGS_MAX, reply["message"])
        for days in ("0", "-5", "9999", str(C.FORECAST_MAX_DAYS + 1)):
            reply = self.fails("E_USAGE", "forecast", "--days", days)
            self.assertIn("--days must be between 1 and %d" % C.FORECAST_MAX_DAYS, reply["message"])
        self.assertEqual(self.read("state.json"), before, "a refused command changes nothing")
        # the ends of each range are taken as they are
        self.assertEqual(len(self.etta("forecast", "--days", "1")["forecast"]), 1)
        self.assertEqual(len(self.etta("forecast", "--days", str(C.FORECAST_MAX_DAYS))["forecast"]),
                         C.FORECAST_MAX_DAYS)
        self.etta("lesson", "done", first, "--rungs", str(lessons.EXPLAIN_RUNGS_MAX), "--worked", "analogy")
        self.assertEqual(self.state()["concepts"][first]["explain"],
                         {"rungs": lessons.EXPLAIN_RUNGS_MAX, "worked": "analogy"})

    def test_a_locked_topic_the_learner_wants_now_runs_to_its_end(self):
        # 1.22: lesson, quiz and the next plan of a topic begun without its prerequisites.
        self.placed()
        wanted = AFTER_FIRST[0]
        reply = self.fails("E_LOCKED", "lesson", "start", wanted)
        self.assertIn("lesson start %s --skip-prerequisites" % wanted, reply["fix"])
        begun = self.etta("lesson", "start", wanted, "--skip-prerequisites", now=at(1))
        self.assertEqual([item["id"] for item in begun["skipped_prerequisites"]], [FIRST])
        brief = self.etta("brief", wanted, "--for", "lesson", now=at(2))
        self.assertEqual([(item["id"], item["reason"]) for item in brief["shaky_prerequisites"]], [(FIRST, "not started")])
        self.assertFalse([note for note in brief["plan"].get("notes", []) if note.startswith("Locked")])
        self.etta("lesson", "done", wanted, now=at(10))
        passed = self.sit(wanted, "standard", standard_quiz(), 12)
        self.assertEqual(passed["mastery"]["status_after"], "completed")
        rows = self.state()["concepts"]
        self.assertEqual(list(rows), [wanted], "nothing skipped is marked as known")
        plan = self.etta("session", now=at(30))
        self.assertEqual([item["id"] for item in plan["queue"]][:1], [FIRST])

    def test_a_learner_goes_straight_through_a_subject(self):
        # 1.23: two topics running of a subject nothing of which is open, by the plan alone.
        self.placed()
        self.etta("set", "target", "electromagnetism")
        told = self.etta("set", "route", "jump", now=at(1))
        self.assertIn("Straight through Electromagnetism", told["pace"]["say"])
        subject = [cid for cid in CUR.ids() if CUR.domain(cid) == "electromagnetism"]
        for number, wanted in enumerate(subject[:2]):
            minute = 5 + 40 * number
            item = self.etta("session", now=at(minute))["queue"][0]
            self.assertEqual((item["id"], item["kind"]), (wanted, "new"))
            brief = self.etta("brief", wanted, "--for", "lesson", now=at(minute + 1))
            self.assertFalse([note for note in brief["plan"].get("notes", []) if note.startswith("Locked")])
            self.assertTrue(brief["shaky_prerequisites"])
            self.assertTrue(self.etta("lesson", "start", wanted, now=at(minute + 2))["skipped_prerequisites"])
            self.etta("lesson", "done", wanted, now=at(minute + 10))
            passed = self.sit(wanted, "standard", standard_quiz(), minute + 12)
            self.assertEqual(passed["mastery"]["status_after"], "completed")
            self.assertEqual(passed["next_up"]["id"], subject[number + 1])
        target = self.etta("progress", now=at(100))["target"]
        self.assertEqual((target["completed"], target["total"]), (2, len(subject)))

    def test_the_progress_pages_are_up_to_date_after_every_quiz(self):
        # 1.22: a learner who left without a goodbye found the pages of the day before.
        self.placed()
        reply = self.sit("alg_001", "standard", standard_quiz(), 5)
        self.assertEqual(reply["dirty"][-2:], ["dashboard.html", "PROGRESS.md"])
        self.assertIn("1 of", [line for line in self.read("PROGRESS.md").splitlines() if line.startswith("| Algebra")][0])
        # A page that cannot be written costs a warning, never the quiz.
        os.remove(os.path.join(self.home, "PROGRESS.md"))
        os.mkdir(os.path.join(self.home, "PROGRESS.md"))
        reply = self.sit("alg_001", "retry", with_set(choice_quiz("Again", 4, 1), 2), 20)
        self.assertIn("could not be written", reply["warnings"][-1])
        self.assertEqual(len(self.state()["concepts"]["alg_001"]["quiz_ids"]), 2)

    def test_actionable_errors_carry_a_code_and_a_fix(self):
        self.placed()
        self.fails("E_NO_HOME", "status", home=False)
        self.fails("E_UNKNOWN_CONCEPT", "brief", "alg_999", "--for", "lesson")
        self.fails("E_AMBIGUOUS_CONCEPT", "brief", "chain", "rule", "--for", "lesson")
        self.fails("E_BAD_PURPOSE", "brief", "alg_001", "--for", "fun")
        self.fails("E_LOCKED", "lesson", "start", AFTER_FIRST[0])
        self.fails("E_UNKNOWN_DOMAIN", "outline", "alchemy")
        self.fails("E_UNKNOWN_QUIZ", "quiz", "review", "q-20200101-000000-alg_001")
        self.fails("E_NO_PENDING_QUIZ", "quiz", "discard")
        self.fails("E_UNKNOWN_PROJECT", "project", "brief", "alg_proj_99")
        self.fails("E_ALREADY_PLACED", "placement", "skip")
        self.fails("E_EMPTY_NOTE", "note", "--file", self.write("empty.json", {"text": "  "}))

    def test_unreadable_files(self):
        self.placed()
        missing = os.path.join(self.scratch, "nowhere.json")
        self.fails("E_BAD_FILE", "quiz", "new", "alg_001", "--kind", "standard", "--file", missing)
        broken = self.write("broken.json", '[{"type": "multiple_choice", "prompt": "unfinished')
        reply = self.fails("E_BAD_FILE", "quiz", "new", "alg_001", "--kind", "standard", "--file", broken)
        self.assertIn("not valid JSON", reply["message"])
        # A single backslash in a formula ends here: an edit of the file could show the learner the key.
        self.assertIn("the whole file again under a new name", reply["fix"])
        self.fails("E_BAD_FILE", "chart", "--file", missing)
        self.fails("E_BAD_FILE", "note", "--file", self.write("list.json", ["a", "b"]))
        deep = self.write("deep.json", "[" * 50000 + "]" * 50000)
        self.fails("E_BAD_FILE", "quiz", "new", "alg_001", "--kind", "standard", "--file", deep)
        # C403: one size limit at every --file door; a file at the limit is read as before.
        huge = self.write("huge.json", '{"text": "%s"}' % ("a" * C.TUTOR_FILE_MAX_BYTES))
        reply = self.fails("E_BAD_FILE", "note", "--file", huge)
        self.assertIn("larger than 512 KB", reply["message"])
        self.assertNotIn("aaaa", json.dumps(reply))
        text = '{"text": "kept"}'
        full = self.write("full.json", text + " " * (C.TUTOR_FILE_MAX_BYTES - len(text)))
        self.assertIs(self.etta("note", "--file", full)["ok"], True)

    def test_quiz_errors_tell_the_tutor_what_to_fix(self):
        self.placed()
        quiz = standard_quiz()
        del quiz[3]["options"][1]                       # q4 loses its correct option
        reply = self.fails("E_BAD_QUIZ", "quiz", "new", "alg_001", "--kind", "standard",
                           "--file", self.write("quiz.json", quiz))
        self.assertIn("q4", reply["message"])
        self.assertIn("quiz new", reply["fix"])
        good = self.write("quiz.json", standard_quiz())
        # C325: the warning this quiz draws is accepted.
        self.assertIs(self.etta("quiz", "new", "--accept-warnings",
                                "alg_001", "--kind", "standard", "--file", good)["input_removed"], True)
        self.assertFalse(os.path.exists(good), "the sealed quiz file (it holds the key) is removed")
        good = self.write("quiz.json", standard_quiz())
        reply = self.fails("E_QUIZ_PENDING", "quiz", "new", "alg_001", "--kind", "standard", "--file", good)
        self.assertIn("quiz discard", reply["fix"])
        self.assertTrue(os.path.exists(good), "a refused quiz file is left for the tutor to fix")
        self.fails("E_QUIZ_PENDING", "quiz", "plan", "--kind", "mixed")
        self.fails("E_NOT_SUBMITTED", "quiz", "record")
        self.fails("E_NOT_SUBMITTED", "quiz", "submit")                 # no file: nothing to show again yet
        reply = self.fails("E_INCOMPLETE", "quiz", "submit", "--file", self.write("a.json", {"q1": "b"}))
        self.assertIn("q2", reply["message"])
        blanked = self.etta("quiz", "submit", "--file", self.write("a.json", {"q1": "b"}), "--blank-rest")
        self.assertEqual(len(blanked["blank"]), 9)
        # the answers are in: a taken measurement is recorded, not thrown away
        reply = self.fails("E_ANSWERS_IN", "quiz", "discard")
        self.assertIn("quiz record", reply["fix"])
        self.etta("quiz", "record")
        review = fresh(standard_quiz("Next")[:5], 2)
        review[4]["is_transfer"] = True
        good = self.write("quiz.json", review)
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings", "alg_001", "--kind", "review", "--file", good, now=at(20))
        dropped = self.etta("quiz", "discard", now=at(21))
        self.assertEqual(dropped["discarded"], "q-20261221-152000-alg_001")
        self.assertEqual(dropped["removed"], ["pending/quiz.json"])

    def test_a_bug_is_reported_as_one_json_object_with_exit_1(self):
        self.placed()
        # C346: this state, which no command would write, was once saved here with
        # store.commit. A save now refuses it, so it is written into the file by hand.
        state = json.loads(self.read("state.json"))
        state["concepts"]["alg_001"] = {"attempts": "many"}
        state["checksum"] = store.checksum(state)
        self.write(os.path.join(self.home, "state.json"), state)
        reply = self.etta("status", code=1)
        self.assertEqual(reply["code"], "E_INTERNAL")
        self.assertIn("TypeError", reply["message"])
        self.assertIn(".py:", reply["where"])
        # C401: the calls that led there are listed, and the folder keeps the whole traceback.
        self.assertRegex(reply["trace"][0], r"^etta\.py:\d+ in \w+$")
        self.assertEqual(reply["trace"][-1], reply["where"])
        self.assertEqual(reply["report"], "exports/etta-error-report.txt")
        self.assertIn(reply["where"], self.read(reply["report"]))
        self.assertIn("Command: status", self.read(reply["report"]))

    def test_a_folder_from_a_newer_skill_is_refused(self):
        self.placed()
        marker = json.loads(self.read("etta.json"))
        marker["schema_version"] = C.SCHEMA_VERSION + 1
        self.write(os.path.join(self.home, "etta.json"), marker)
        before = self.read("state.json")
        reply = self.fails("E_NEWER_SCHEMA", "set", "daily_goal_minutes", "45")
        self.assertIn("Update", reply["fix"])
        self.assertEqual(self.read("state.json"), before)


class LearnerText(CliCase):
    """Quotes, backslashes, dollar signs and backticks travel in files and arrive unharmed."""

    def test_a_note_round_trips(self):
        self.placed()
        reply = self.etta("note", "--file", self.write("note.json", {"text": TRICKY}))
        self.assertEqual(reply["note"]["text"], TRICKY)
        self.assertEqual(self.state()["learner"]["notes"][0]["text"], TRICKY)
        self.assertEqual(self.etta("brief", "alg_001", "--for", "lesson")["profile"]["notes"], [TRICKY])

    def test_a_note_from_standard_input_or_a_plain_text_file(self):
        self.placed()
        piped = json.dumps({"text": TRICKY}, ensure_ascii=False).encode("utf-8")
        self.assertEqual(self.etta("note", "--file", "-", stdin=piped)["note"]["text"], TRICKY)
        plain = self.etta("note", "--file", self.write("note.txt", "Prefers  worked\nexamples: " + TRICKY + "\n"))
        self.assertEqual(plain["note"]["text"], "Prefers worked examples: " + TRICKY)

    def test_quiz_answers_round_trip(self):
        self.placed()
        quiz = standard_quiz()
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  "alg_001", "--kind", "standard", "--file", self.write("quiz.json", quiz))
        answers = answers_for(quiz)
        answers["answers"]["q6"] = TRICKY               # a fill-in the checker cannot read
        answers["answers"]["q8"] = TRICKY + "\nsecond line"
        submitted = self.etta("quiz", "submit", "--file", self.write("answers.json", answers))
        self.assertEqual([item["learner_answer"] for item in submitted["to_judge"]],
                         [TRICKY, TRICKY + "\nsecond line"])
        judgments = {"q6": {"verdict": "incorrect", "note": TRICKY}, "q8": {"score": 0.2, "feedback": TRICKY}}
        result = self.etta("quiz", "record", "--file", self.write("judgments.json", judgments))
        self.assertEqual(result["review"][5]["your_answer"], TRICKY)
        self.assertEqual(result["review"][7]["your_answer"], TRICKY + "\nsecond line")
        self.assertEqual(result["review"][7]["feedback"], TRICKY)
        mistakes = self.state()["concepts"]["alg_001"]["mistakes"]
        self.assertEqual(mistakes[0]["a"], TRICKY)
        self.assertEqual(mistakes[0]["note"], TRICKY)
        report = self.read([path for path in result["dirty"] if path.endswith(".md")][0])
        self.assertIn("**Your answer:** " + TRICKY + "\nsecond line", report)
        self.assertIn(TRICKY, self.etta("brief", "alg_001", "--for", "retry")["mistakes"][0]["a"])

    def test_half_a_surrogate_pair_never_stops_a_save(self):
        # A cut-off \uXXXX escape (half an emoji) is text UTF-8 cannot carry, so a state that
        # kept it could not be written. It is replaced where the file is read.
        self.placed()
        note = self.etta("note", "--file", self.write("note.json", '{"text": "likes rockets \\ud83d a lot"}'))
        self.assertEqual(note["note"]["text"], "likes rockets ? a lot")
        goal = self.etta("set", "goal", "--file", self.write("goal.json", '"physics \\udc00"'))
        self.assertEqual(goal["value"], "physics ?")
        # an odd byte in an argument is refused cleanly (learner text never goes on the command line),
        # and a file that is not UTF-8 says how to write it
        self.fails("E_USAGE", "set", "name", os.fsdecode(b"Zo\xff"))
        path = os.path.join(self.scratch, "name.txt")
        with open(path, "wb") as handle:
            handle.write(b"Zo\xff")
        self.assertIn("UTF-8", self.fails("E_BAD_FILE", "set", "name", "--file", path)["fix"])
        name = self.etta("set", "name", "--file", self.write("name.json", '"Zo\\udcff"'))
        self.assertEqual(name["value"], "Zo?")

        quiz = standard_quiz()
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  "alg_001", "--kind", "standard", "--file", self.write("quiz.json", quiz))
        answers = answers_for(quiz)
        answers["answers"]["q8"] = "HALF"
        text = json.dumps(answers).replace("HALF", "half \\ud800 of a pair")
        submitted = self.etta("quiz", "submit", "--file", self.write("answers.json", text))
        self.assertEqual(submitted["to_judge"][0]["learner_answer"], "half ? of a pair")
        judgments = json.dumps({"q8": {"score": 0.2, "feedback": "HALF"}}).replace("HALF", "see \\udfff")
        result = self.etta("quiz", "record", "--file", self.write("judgments.json", judgments))
        self.assertEqual(result["review"][7]["your_answer"], "half ? of a pair")
        self.assertEqual(result["review"][7]["feedback"], "see ?")
        state = self.state()
        self.assertNotIn("_recovered_from", state)
        self.assertEqual((state["learner"]["name"], state["learner"]["goal"]), ("Zo?", "physics ?"))

    def test_lesson_notes_round_trip(self):
        self.placed()
        text = "## My notes\n\n" + TRICKY + "\n\n```\ncode $HOME `x`\n```\n"
        done = self.etta("lesson", "done", "alg_001", "--notes-file", self.write("notes.md", text))
        self.assertTrue(self.read(done["notes_path"]).endswith(text))

    def test_correcting_a_lesson_page_records_no_lesson(self):
        # C082: the documented way to correct a saved page was `lesson done` again, which on a
        # later day also moved the lesson date and the last study day and recorded a lesson.
        self.placed()
        self.fails("E_USAGE", "lesson", "notes", "alg_001", "--notes-file", self.write("notes.md", "a page"))
        done = self.etta("lesson", "done", "alg_001", "--notes-file", self.write("notes.md", "the first page"))
        before, history = self.state(), self.read("history/2026-12/2026-12-21.jsonl")
        later = "2026-12-30T15:00:00Z"
        out = self.etta("lesson", "notes", "Real", "Number", "System", "--notes-file",
                        self.write("notes.md", "the corrected page"), now=later)
        self.assertEqual(list(out), ["ok", "concept", "notes_path", "lesson_done", "dirty"])
        # C411: this test once required "dirty" to name the page alone, the state to be the same
        # and the history to hold no line for the correction. The correction is now saved as one
        # "lesson_notes" event, so that a shared record learns of the page; it still records no
        # lesson: no row field, XP, streak or badge moves.
        self.assertEqual((out["notes_path"], out["lesson_done"], out["dirty"]),
                         (done["notes_path"], "2026-12-21",
                          ["history/2026-12/2026-12-30.jsonl", "state.json", done["notes_path"]]))
        page = self.read(out["notes_path"])
        self.assertTrue(page.endswith("*Corrected 2026-12-30.*\n\nthe corrected page\n"), page[-60:])
        self.assertIn("alg_001 \u00b7 2026-12-21", page)
        after = self.state()
        self.assertEqual(sorted(key for key in set(before) | set(after)
                                if before.get(key) != after.get(key) and not key.startswith("_")),
                         ["activity", "seq", "updated_at"])
        self.assertEqual(after["activity"]["seconds"], before["activity"]["seconds"])
        self.assertEqual(self.read("history/2026-12/2026-12-21.jsonl"), history)
        added = [json.loads(line) for line in self.read("history/2026-12/2026-12-30.jsonl").splitlines()]
        self.assertEqual([(event["type"], sorted(event["payload"])) for event in added],
                         [("lesson_notes", ["concept", "notes", "now", "was"])])
        self.assertEqual(self.state()["streak"]["last_active"], "2026-12-21")
        self.fails("E_USAGE", "lesson", "notes", "alg_001", now=later)        # the page is asked for

    def test_non_ascii_output_is_written_as_utf8_not_escapes(self):
        outline = self.etta("outline", "algebra", "--module", "1", home=False)
        self.assertNotIn("status", outline["modules"][0]["concepts"][0])
        self.placed()
        command = [sys.executable, "-B", ETTA, "--home", self.home, "--now", NOW, "outline", "algebra", "--module", "1"]
        environment = dict(self.env, LC_ALL="C", LANG="C", PYTHONIOENCODING="ascii")
        raw = subprocess.run(command, stdout=subprocess.PIPE, env=environment, timeout=120).stdout
        self.assertIn("\u25cb Available".encode("utf-8"), raw)          # even under an ASCII locale
        concepts = json.loads(raw.decode("utf-8"))["modules"][0]["concepts"]
        self.assertEqual(concepts[0], {"id": FIRST, "title": title(FIRST), "tier": CUR.meta(FIRST)["tier"],
                                       "status": "\u25cb Available"})
        locked = [c for c in concepts if CUR.prereqs(c["id"])]
        self.assertTrue(locked and all(c["status"] == "\U0001f512 Locked" for c in locked))


class OtherCommands(CliCase):

    def test_curriculum_lookups_need_no_home(self):
        cid = AFTER_FIRST[0]
        concept = self.etta("concept", cid, home=False)["concept"]
        self.assertEqual(concept["title"], title(cid))
        self.assertEqual(concept["prerequisites"], [{"id": FIRST, "title": title(FIRST)}])
        self.assertEqual(concept["kind"], CUR.kind(cid))
        self.assertTrue(concept["learning_objectives"] and concept["error_patterns"])
        self.assertEqual(self.etta("concept", *title(cid).split(), home=False)["concept"]["id"], cid)
        word = title(cid).split()[0]
        hits = self.etta("search", word, "--domain", "algebra", home=False)["results"]
        self.assertIn({"id": cid, "title": title(cid), "domain": "algebra"}, hits)
        self.assertTrue(all(hit["domain"] == "algebra" for hit in hits))
        outline = self.etta("outline", "Trigonometry", home=False)
        self.assertEqual(outline["domain"], "trigonometry")
        self.assertEqual(sum(len(module["concepts"]) for module in outline["modules"]),
                         len(CUR.domain_concepts("trigonometry")))
        names = {entry["domain"]: entry["display_name"] for entry in CUR.domains()}
        self.assertEqual(outline["builds_on"], [names[d] for d in CUR.domain_prereqs("trigonometry")])
        rows = [concept for module in outline["modules"] for concept in module["concepts"]]
        self.assertEqual({row["id"]: row.get("kind", "concept") for row in rows},
                         {c: CUR.kind(c) for c in CUR.domain_concepts("trigonometry")})
        self.assertNotIn("concept", [row.get("kind") for row in rows], "ordinary concepts carry no kind")
        valid = self.etta("curriculum", "validate", home=False)
        self.assertEqual((valid["valid"], valid["problems"], valid["concepts"], valid["projects"]),
                         (True, [], len(CUR.ids()), len(CUR.projects())))
        self.assertEqual((valid["id"], valid["version"]), (C.CURRICULUM_ID, C.CURRICULUM_VERSION))
        check = self.etta("selfcheck", home=False)
        self.assertIs(check["passed"], True)
        self.assertGreaterEqual(len(check["checks"]), 6)
        doctor = self.etta("doctor", home=False)
        self.assertIs(doctor["python_ok"], True)
        self.assertEqual(sorted(doctor["modules"]), ["zlib", "zoneinfo"])
        self.assertNotIn("home", doctor)
        shipped = doctor["curriculum"]
        self.assertEqual((shipped["id"], shipped["version"], shipped["matches_engine"], shipped["problems"]),
                         (C.CURRICULUM_ID, C.CURRICULUM_VERSION, True, []))
        self.assertEqual((shipped["concepts"], shipped["subjects"], shipped["projects"]),
                         (len(CUR.ids()), len(CUR.domains()), len(CUR.projects())))
        self.assertEqual(shipped["capstones"], sum(1 for c in CUR.ids() if CUR.kind(c) == "capstone"))
        self.assertIs(doctor["healthy"], True)

    def test_home_may_come_after_the_command(self):
        self.placed()
        command = [sys.executable, "-B", ETTA, "session", "--now", NOW, "--home", self.home]
        after = json.loads(subprocess.run(command, stdout=subprocess.PIPE, env=self.env,
                                          timeout=120).stdout.decode("utf-8"))
        self.assertEqual(after, self.etta("session"))
        self.assertEqual(after["queue"][0]["id"], FIRST)

    def test_outline_shows_this_learners_status_in_words(self):
        self.placed()
        self.sit(FIRST, "standard", standard_quiz("A"), 0)
        begun = AFTER_FIRST[0]
        self.etta("lesson", "start", begun, now=at(10))
        module = CUR.meta(FIRST)["module"]
        concepts = self.etta("outline", "algebra", "--module", module, now=at(11))["modules"][0]["concepts"]

        def expected(cid):
            if cid == FIRST:
                return "\u2713 Completed \u00b7 100%"
            if cid == begun:
                return "\u2022 In progress"
            return "\u25cb Available" if set(CUR.prereqs(cid)) <= {FIRST} else "\U0001f512 Locked"

        self.assertEqual([concept["status"] for concept in concepts], [expected(c["id"]) for c in concepts])
        week_later = self.etta("outline", "algebra", "--module", "1", now="2026-12-28T15:00:00Z")
        self.assertEqual(week_later["modules"][0]["concepts"][0]["status"],
                         "\u2713 Completed \u00b7 100%, review due")
        capstone = CUR.capstone("algebra")
        if capstone:
            rows = [c for m in self.etta("outline", "algebra")["modules"] for c in m["concepts"]]
            self.assertEqual([c["id"] for c in rows if c.get("kind") == "capstone"], [capstone])

    def test_chart(self):
        self.placed()
        spec = self.write("spec.json", {"title": "A parabola", "funcs": [{"expr": "x^2", "label": "y = x^2"}],
                                        "domain": [-3, 3]})
        reply = self.etta("chart", "--file", spec)
        self.assertEqual(reply["path"], "charts/a-parabola.svg")
        self.assertTrue(self.read("charts/a-parabola.svg").startswith("<svg"))
        self.assertIn("|", reply["table"])
        self.assertEqual(self.etta("chart", "--file", spec, "--name", "second")["path"], "charts/second.svg")
        self.fails("E_BAD_CHART", "chart", "--file", self.write("bad.json", {"funcs": [{"expr": "import os"}]}))

    def test_projects(self):
        self.placed()
        n_projects = len(CUR.projects())
        listing = self.etta("project", "list")
        self.assertEqual((listing["projects"], listing["locked"]), ([], n_projects))
        self.assertEqual(len(listing["nearest_locked"]), 5)
        self.assertLess(len(json.dumps(listing)), SIZE_LIMIT)
        self.assertEqual(len(self.etta("project", "list", "--all")["projects"]), n_projects)
        self.fails("E_PROJECT_LOCKED", "project", "brief", "alg_proj_03")

        state = self.state()
        for cid in CUR.projects()["alg_proj_03"]["req"]:          # what alg_proj_03 draws on
            store.set_row(state, cid, dict(store.row(state, cid), attempts=1, mastery=0.9,
                                           due="2027-01-20", last_attempt="2026-12-20", last_correct="2026-12-20"))
        store.commit(self.home, state, "test_setup", {})
        project = {"id": "alg_proj_03", "title": CUR.projects()["alg_proj_03"]["t"]}
        self.assertIn(project, self.etta("status")["projects_available"])
        self.assertIn("alg_proj_03", [item["id"] for item in self.etta("project", "list")["projects"]])
        brief = self.etta("project", "brief", "alg_proj_03")
        self.assertEqual(brief["dirty"], ["projects/alg_proj_03/BRIEF.md"])
        result = {"score": 82, "summary": "Works, and " + TRICKY, "strengths": ["clear"], "improvements": ["test more"],
                  "patterns": [], "files": ["cipher.py"]}
        recorded = self.etta("project", "record", "alg_proj_03", "--file", self.write("result.json", result))
        self.assertIs(recorded["passed"], True)
        self.assertEqual(recorded["xp"][0]["amount"], C.PROJECT_XP)
        self.assertIn(TRICKY, self.read(recorded["feedback_path"]))
        statuses = {item["id"]: item["status"] for item in self.etta("project", "list")["projects"]}
        self.assertEqual(statuses["alg_proj_03"], "passed")
        self.assertEqual(recorded["submissions"][0]["status"] if "submissions" in recorded
                         else self.state()["projects"]["alg_proj_03"]["submissions"][0]["status"], "pass")

    def test_export_and_import_into_a_fresh_home(self):
        self.placed()
        self.sit("alg_001", "standard", standard_quiz("A"), 0)
        exported = self.etta("export", now=at(20))
        self.assertEqual(exported["path"], "exports/etta-export-2026-12-21.zip")
        bundle = os.path.join(self.home, exported["path"])

        self.assertIs(self.etta("import", bundle)["can_apply"], False)          # dry run on the old home
        self.fails("E_HOME_NOT_EMPTY", "import", bundle, "--apply")
        fresh = os.path.join(self.tmp, "Laptop", "Etta")
        self.init(home=fresh)
        dry = self.etta("import", bundle, home=fresh)
        self.assertEqual((dry["applied"], dry["can_apply"]), (False, True))
        applied = self.etta("import", bundle, "--apply", home=fresh)
        self.assertIs(applied["applied"], True)
        moved = self.etta("status", home=fresh, now=at(30))
        self.assertIs(moved["first_run"], False)
        self.assertEqual(moved["gamification"]["xp"], C.QUIZ_XP + C.MASTERED_XP)
        self.assertEqual(self.state(fresh)["concepts"], self.state()["concepts"])

    def test_rebuild_reports_and_repairs_a_snapshot_that_drifted(self):
        self.placed()
        self.sit("alg_001", "standard", standard_quiz("A"), 0)
        self.assertEqual(self.etta("rebuild", now=at(10)),
                         {"ok": True, "identical": True, "sections_that_differ": [], "concepts_that_differ": 0,
                          "concept_ids": [], "applied": False})
        self.assertNotIn("dirty", self.etta("rebuild", "--apply", now=at(10)))

        # Make the snapshot disagree with the log, as hand-editing state.json would.
        state = self.state()
        del state["_base"]
        state["concepts"]["alg_001"]["mastery"] = 0.1
        state["xp"]["total"] = 5000
        snapshot = {key: value for key, value in state.items() if not key.startswith("_")}
        snapshot["checksum"] = store.checksum(snapshot)
        self.write(os.path.join(self.home, "state.json"), json.dumps(snapshot))
        report = self.etta("rebuild", now=at(11))
        self.assertEqual((report["identical"], report["sections_that_differ"], report["concept_ids"]),
                         (False, ["xp"], ["alg_001"]))
        self.assertEqual(self.state()["xp"]["total"], 5000, "reporting changes nothing")
        applied = self.etta("rebuild", "--apply", now=at(12))
        self.assertIs(applied["applied"], True)
        self.assertEqual(self.state()["xp"]["total"], C.QUIZ_XP + C.MASTERED_XP)
        self.assertEqual(self.state()["concepts"]["alg_001"]["mastery"], 1.0)
        self.assertIs(self.etta("rebuild", now=at(13))["identical"], True)

    def test_rebuild_never_swaps_the_snapshot_for_a_log_that_holds_less(self):
        healthy = {"ok": True, "identical": True, "sections_that_differ": [], "concepts_that_differ": 0,
                   "concept_ids": [], "applied": False}
        self.placed()
        day_file = os.path.join(self.home, "history", "2026-12", "2026-12-21.jsonl")
        with open(day_file, "rb") as handle:
            earlier = handle.read()
        self.sit("alg_001", "standard", standard_quiz("A"), 0)
        earned = C.QUIZ_XP + C.MASTERED_XP
        with open(day_file, "rb") as handle:
            whole = handle.read()

        # The quiz's three history lines never came back from the tutor's working copy.
        with open(day_file, "wb") as handle:
            handle.write(earlier)
        report = self.etta("rebuild", now=at(10))
        self.assertIs(report["identical"], False)
        self.assertEqual(report["log_incomplete"], {"snapshot_ahead_by": 3, "missing_events": 0})
        self.assertIn("snapshot is the copy to trust", report["note"])
        refused = self.fails("E_LOG_INCOMPLETE", "rebuild", "--apply", now=at(11))
        self.assertIn("Nothing was changed", refused["fix"])
        self.assertEqual(self.state()["xp"]["total"], earned)
        self.assertEqual(self.state()["concepts"]["alg_001"]["attempts"], 1)
        # The next saved change records the whole state, and the log can rebuild it again.
        self.etta("note", "--file", self.write("note.json", {"text": "likes diagrams"}), now=at(12))
        self.assertEqual(self.etta("rebuild", now=at(13)), healthy)

        # A log with a line lost from the middle is no better.
        lines = whole.splitlines(True)
        self.assertEqual(len(lines), 5)
        with open(day_file, "wb") as handle:
            handle.write(b"".join(lines[:3] + lines[4:]))
        state = self.state()
        self.assertEqual(state["seq"], 5)
        snapshot = {key: value for key, value in state.items() if not key.startswith("_")}
        snapshot["seq"] = 4
        snapshot["checksum"] = store.checksum(snapshot)
        self.write(os.path.join(self.home, "state.json"), json.dumps(snapshot))
        report = self.etta("rebuild", now=at(14))
        self.assertEqual(report["log_incomplete"], {"snapshot_ahead_by": 0, "missing_events": 1})
        # C016, carried over: this was refused with E_LOG_INCOMPLETE, and with no fuller copy of
        # history/ nothing ever closed the hole. The snapshot is still never swapped for the
        # log: the record is kept as it stands and written to the log as one whole entry.
        mended = self.etta("rebuild", "--apply", now=at(15))
        self.assertEqual((mended["applied"], mended["history_mended"]["lost_changes"]), (True, 1))
        self.assertEqual(self.state()["xp"]["total"], earned)
        self.assertEqual(self.state()["concepts"]["alg_001"]["attempts"], 1)
        self.assertEqual(self.etta("rebuild", now=at(16)), healthy)

    def test_rebuild_in_a_working_copy_that_holds_no_history(self):
        # references/storage.md: a tutor that cannot write to the learner's folder works on a
        # copy holding the snapshot and, at most, today's history file.
        self.placed()
        self.sit("alg_001", "standard", standard_quiz("A"), 0)
        copy = os.path.join(self.tmp, "sandbox", "Etta")
        os.makedirs(copy)
        for name in ("etta.json", "state.json"):
            shutil.copy(os.path.join(self.home, name), os.path.join(copy, name))
        report = self.etta("rebuild", now=at(10), home=copy)
        self.assertEqual((report["identical"], report["log_incomplete"]),
                         (False, {"snapshot_ahead_by": 5, "missing_events": 0}))
        self.fails("E_LOG_INCOMPLETE", "rebuild", "--apply", now=at(11), home=copy)
        self.assertEqual(self.state(copy)["xp"]["total"], C.QUIZ_XP + C.MASTERED_XP)
        self.assertEqual(os.listdir(copy).count("history"), 0, "a refused rebuild writes nothing")
        # Its first save there records everything, so that one day file is a whole log.
        saved = self.etta("note", "--file", self.write("note.json", {"text": "likes diagrams"}),
                          now=at(12), home=copy)
        self.assertIn("history/2026-12/2026-12-21.jsonl", saved["dirty"])
        self.assertIs(self.etta("rebuild", now=at(13), home=copy)["identical"], True)

    def test_doctor_reports_a_recovered_state_and_a_pending_quiz(self):
        self.placed()
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  "alg_001", "--kind", "standard", "--file", self.write("q.json", standard_quiz()))
        with open(os.path.join(self.home, "state.json"), "w", encoding="utf-8") as handle:
            handle.write("{ not json")
        doctor = self.etta("doctor", now=at(90))
        self.assertTrue(doctor["home"]["state"].startswith("recovered from "), doctor["home"]["state"])
        self.assertEqual(doctor["home"]["pending_quiz"]["age_hours"], 1.5)
        self.assertNotIn("questions", doctor["home"]["pending_quiz"])
        self.assertIs(doctor["home"]["writable"], True)
        self.assertIn("recovered_from", self.etta("status", now=at(91)))

    def test_a_safety_copy_that_cannot_be_written_is_said_and_doctor_reports_the_copies(self):
        # C402: with backups/ refused, the save went through with no warning and no
        # state.json.bak, and doctor said healthy without a word about the copies.
        self.placed()
        doctor = self.etta("doctor", now=at(5))
        self.assertEqual(doctor["home"]["safety_copies"],
                         {"previous_snapshot": "ok", "backups": 1, "newest_backup": "2026-12-21",
                          "newest_backup_ok": True, "usable": True})
        self.assertIs(doctor["healthy"], True)
        shutil.rmtree(os.path.join(self.home, "backups"))
        os.remove(os.path.join(self.home, "state.json.bak"))
        self.write(os.path.join(self.home, "backups"), "in the way")
        saved = self.etta("note", "--file", self.write("note.json", {"text": "likes diagrams"}),
                          now="2026-12-22T15:00:00Z")
        (warning,) = saved["warnings"]
        self.assertIn("backups/state-2026-12-22.json", warning)
        self.assertTrue(os.path.isfile(os.path.join(self.home, "state.json.bak")), "the other copy is kept")
        doctor = self.etta("doctor", now="2026-12-22T15:01:00Z")
        self.assertEqual(doctor["home"]["safety_copies"],
                         {"previous_snapshot": "ok", "backups": 0, "newest_backup": None,
                          "newest_backup_ok": None, "usable": True})
        self.assertIs(doctor["healthy"], True)

    def test_doctor_is_unhealthy_when_every_safety_copy_in_the_folder_is_unreadable(self):
        self.placed()
        for name in ["state.json.bak"] + ["backups/" + name for name in os.listdir(os.path.join(self.home, "backups"))]:
            self.write(os.path.join(self.home, *name.split("/")), "{ cut sho")
        doctor = self.etta("doctor", now=at(5))
        self.assertIs(doctor["home"]["safety_copies"]["usable"], False)
        self.assertIn("state.json.bak", doctor["home"]["safety_copies"]["note"])
        self.assertIs(doctor["healthy"], False)
        # A working copy holds no safety copy at all, and is healthy.
        copy = os.path.join(self.tmp, "sandbox", "Etta")
        os.makedirs(copy)
        for name in ("etta.json", "state.json"):
            shutil.copy(os.path.join(self.home, name), os.path.join(copy, name))
        doctor = self.etta("doctor", now=at(6), home=copy)
        self.assertEqual(doctor["home"]["safety_copies"]["backups"], 0)
        self.assertNotIn("note", doctor["home"]["safety_copies"])
        self.assertIs(doctor["healthy"], True)

    def test_testout_and_review_through_the_command_line(self):
        self.placed()
        passed = self.sit("alg_010", "testout", choice_quiz("T", 8, 2), 0)
        ancestors = CUR.ancestors("alg_010")
        self.assertEqual(passed["seeded"], len(ancestors))
        self.assertEqual(passed["credited"]["n"], len(ancestors))
        self.assertEqual(passed["mastery"]["status_after"], "completed")
        self.fails("E_NOT_ATTEMPTED", "quiz", "new", ancestors[-1], "--kind", "review",
                   "--file", self.write("r.json", fresh(choice_quiz("R", 5), 2)), now=at(10))
        review_file = self.write("r.json", fresh(choice_quiz("R", 5), 2))
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  "alg_010", "--kind", "review", "--file", review_file, now="2026-12-27T15:00:00Z")
        self.etta("quiz", "submit", "--file", self.write("a.json", answers_for(choice_quiz("R", 5))),
                  now="2026-12-27T15:05:00Z")
        reviewed = self.etta("quiz", "record", "--felt", "hard", now="2026-12-27T15:06:00Z")
        self.assertEqual(reviewed["schedule"]["quality"], "hard")
        self.assertEqual(reviewed["xp"], [{"amount": C.REVIEW_XP, "reason": "review:alg_010",
                                           "what": "%s review passed" % title("alg_010")}])


class Part2Commands(CliCase):
    """The commands and fields part 2 added (SPEC-2 section 6, last bullet)."""

    @staticmethod
    def opening(n):
        """The first `n` concepts in course order whose prerequisites come before them in the list."""
        chosen = []
        for cid in CUR.ids():
            if len(chosen) == n:
                break
            if all(pid in chosen for pid in CUR.prereqs(cid)):
                chosen.append(cid)
        return chosen

    def completed_rows(self, ids, due="2026-12-21", last="2026-12-15"):
        """Make `ids` quizzed and completed, with a review due on `due`. The stored mastery is
        what the window computes, as in a real record."""
        state = self.state()
        for cid in ids:
            store.set_row(state, cid, dict(store.row(state, cid), attempts=2, mastery=1.0, streak=1,
                                           window=[1] * 8 + [3, 3], interval=6, due=due,
                                           last_attempt=last, last_correct=last, awards="qm"))
        store.commit(self.home, state, "test_setup", {})

    def test_session_for_one_subject(self):
        self.placed()
        plan = self.etta("session", "--domain", "Algebra")
        self.assertEqual(plan["domain"], "algebra")
        self.assertTrue(all(item["domain"] == "algebra" for item in plan["queue"] if item["kind"] == "new"))
        other = next(entry["domain"] for entry in CUR.domains()[1:] if CUR.domain_prereqs(entry["domain"]))
        blocked = self.etta("session", "--domain", other)
        self.assertEqual([item for item in blocked["queue"] if item["kind"] == "new"], [])
        self.assertIn("needs", blocked["domain_blocked"])
        self.fails("E_UNKNOWN_DOMAIN", "session", "--domain", "alchemy")

    def test_route_changes_what_comes_first(self):
        self.init("--profile-file", self.write("p.json", {"target": "trigonometry"}))
        self.etta("placement", "skip")
        self.assertEqual(self.state()["settings"].get("route", C.ROUTE_DEFAULT), "full")
        self.assertEqual(self.etta("set", "route", "direct")["value"], "direct")
        closure = CUR.closure("trigonometry")
        first = self.etta("session")["queue"][0]
        self.assertIn(first["id"], closure)
        self.fails("E_BAD_SETTING", "set", "route", "fastest")

    def test_badges(self):
        self.placed()
        listed = self.etta("badges")
        self.assertEqual((listed["earned"], listed["total"]), (0, len(listed["badges"])))
        self.assertTrue(all(badge["requirement"] and badge["earned"] is None for badge in listed["badges"]))
        record = self.sit(FIRST, "standard", standard_quiz("A"), 0)
        self.assertIn("first_step", [badge["id"] for badge in record["badges"]])
        # C440: three badges were once named under "Badge earned".
        self.assertIn("Badges earned: First Step, First Mastery and Perfect Score.", record["say"])
        listed = self.etta("badges", now=at(20))
        earned = {badge["id"]: badge["earned"] for badge in listed["badges"] if badge["earned"]}
        self.assertEqual(earned["first_step"], "2026-12-21")
        self.assertEqual(listed["earned"], len(earned))
        # A badge is named once, when the result that earned it comes in: the next day's status
        # does not bring it up again.
        tomorrow = self.etta("status", now="2026-12-22T15:00:00Z")
        self.assertNotIn("badges_new", tomorrow)
        self.assertNotIn("recent_badges", tomorrow)
        self.assertNotIn("done_today", tomorrow)
        # a badge earned by a count says how far along the learner is
        mastery_10 = [badge for badge in listed["badges"] if badge["id"] == "mastery_10"][0]
        self.assertRegex(mastery_10["progress"], r"^\d+ of 10$")

    def test_a_mixed_sheet_through_the_command_line(self):
        self.placed()
        roots = self.opening(C.MIXED_MAX_CONCEPTS)
        self.completed_rows(roots)
        plan = self.etta("session")
        self.assertGreaterEqual(len(plan["mixed_option"]["concepts"]), C.MIXED_MIN_DUE)
        self.assertLessEqual(set(plan["mixed_option"]["concepts"]), set(roots))
        self.assertEqual(plan["mixed_option"]["est_minutes"],
                         len(plan["mixed_option"]["concepts"]) * C.MIXED_MINUTES_PER_CONCEPT)
        self.fails("E_NO_PLAN", "quiz", "new", "--kind", "mixed",
                   "--file", self.write("mixed.json", sheet("M", roots, 3)))
        planned = self.etta("quiz", "plan", "--kind", "mixed")
        chosen = [item["id"] for item in planned["concepts"]]
        self.assertEqual(chosen, plan["mixed_option"]["concepts"])
        self.assertEqual(planned["questions"]["per_concept"], C.MIXED_QUESTIONS_PER_CONCEPT)
        self.assertTrue(all(item["objectives"] and item["title"] for item in planned["concepts"]))
        quiz = sheet("M", chosen, C.MIXED_QUESTIONS_PER_CONCEPT, transfer_first=True)
        self.fails("E_USAGE", "quiz", "new", chosen[0], "--kind", "mixed", "--file", self.write("mixed.json", quiz))
        # C325: the warning this quiz draws is accepted.
        made = self.etta("quiz", "new", "--accept-warnings",
                         "--kind", "mixed", "--file", self.write("mixed.json", quiz), now=at(1))
        self.assertEqual(made["n"], len(quiz))
        status = self.etta("status", now=at(2))
        self.assertEqual((status["resume"]["step"], status["resume"]["title"]), ("finish_quiz", "Mixed review"))
        wrong = ("q%d" % (C.MIXED_QUESTIONS_PER_CONCEPT + 1),)       # one slip on the second concept
        self.etta("quiz", "submit", "--file", self.write("a.json", answers_for(quiz, wrong)), now=at(10))
        result = self.etta("quiz", "record", now=at(11))
        self.assertEqual([item["id"] for item in result["concepts"]], chosen)
        self.assertIn("on the mixed review", result["say"])
        # one slip in a share of three still passes (MIXED_SHARE_SLIPS), and is named
        self.assertIn("Everything held up (one slip on %s)." % title(chosen[1]), result["say"])
        self.assertEqual(result["removed"], ["pending/quiz.json"])
        for cid in chosen:
            self.assertEqual(self.state()["concepts"][cid]["attempts"], 3)

    def test_a_milestone_through_the_command_line(self):
        self.placed()
        ten = self.opening(C.MILESTONE_MIN_COMPLETED)
        self.completed_rows(ten, due="2027-01-20")
        self.assertIs(self.etta("status")["milestone"]["due"], True)
        self.assertIs(self.etta("session")["milestone"]["due"], True)
        planned = self.etta("quiz", "plan", "--kind", "milestone")
        chosen = [item["id"] for item in planned["concepts"]]
        self.assertLessEqual(len(chosen), C.MILESTONE_MAX_CONCEPTS)
        quiz = sheet("Mile", chosen, C.MILESTONE_QUESTIONS_PER_CONCEPT)
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  "--kind", "milestone", "--file", self.write("m.json", quiz), now=at(1))
        self.etta("quiz", "submit", "--file", self.write("a.json", answers_for(quiz)), now=at(20))
        result = self.etta("quiz", "record", now=at(21))
        self.assertIn("Everything held up", result["say"])
        self.assertEqual(self.state()["milestones"], {"last": "2026-12-21", "count": 1})
        self.assertIn({"amount": C.MILESTONE_XP, "reason": "milestone", "what": "Monthly milestone review"},
                      result["xp"])
        refused = self.fails("E_MILESTONE_NOT_DUE", "quiz", "plan", "--kind", "milestone", now=at(30))
        self.assertTrue(refused["fix"])
        self.assertIs(self.etta("status", now=at(31))["milestone"]["due"], False)

    def test_a_check_before_what_builds_on_a_placed_concept(self):
        self.placed()
        state = self.state()
        store.set_row(state, FIRST, dict(store.row(state, FIRST), seeded=True, seeded_by="placement",
                                         mastery=C.SEED_MASTERY, due="2027-02-19", last_correct="2026-12-21"))
        store.commit(self.home, state, "test_setup", {})
        plan = self.etta("session")
        check = plan["queue"][0]
        self.assertEqual((check["kind"], check["id"]), ("check", FIRST))
        self.assertEqual(plan["queue"][1]["id"], check["for"])
        brief = self.etta("brief", FIRST, "--for", "check", "--before", check["for"])
        self.assertEqual((brief["plan"]["kind"], brief["plan"]["n_questions"]), ("check", C.QUIZ_KINDS["check"][0]))
        self.assertEqual(brief["plan"]["for"]["id"], check["for"])
        self.assertTrue(any("without teaching" in note for note in brief["plan"]["notes"]))
        self.fails("E_NOT_PLACED", "quiz", "new", AFTER_FIRST[0], "--kind", "check",
                   "--file", self.write("c.json", choice_quiz("C", 6)))
        quiz = choice_quiz("Check", 6)
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  FIRST, "--kind", "check", "--file", self.write("c.json", quiz), now=at(1))
        self.etta("quiz", "submit", "--file", self.write("a.json", answers_for(quiz, ("q1", "q2", "q3"))),
                  now=at(8))
        result = self.etta("quiz", "record", now=at(9))
        self.assertIs(result["gate"]["cleared"], False)
        self.assertIn("placement counted it as known", result["say"])
        self.assertIn("relocked", result)
        self.assertIn(check["for"], [item["id"] for item in result["relocked"]])
        statuses = self.etta("outline", "algebra", "--module", CUR.meta(check["for"])["module"], now=at(10))
        row = [c for m in statuses["modules"] for c in m["concepts"] if c["id"] == check["for"]][0]
        self.assertEqual(row["status"], "\U0001f512 Locked")

    def test_status_stays_small_with_everything_part_2_adds(self):
        self.placed()
        self.completed_rows(self.opening(C.MILESTONE_MIN_COMPLETED + 2))
        status = self.etta("status")
        for key in ("resume", "standing", "milestone"):
            self.assertIn(key, status)
        self.assertLess(len(json.dumps(status, ensure_ascii=False).encode("utf-8")), SIZE_LIMIT)


class NotesAndPreferences(CliCase):
    """Notes and preferences are kept whole or refused, never cut; a preference outlives any run of notes."""

    def test_a_long_note_is_refused_through_the_command_line(self):
        self.placed()
        reply = self.fails("E_NOTE_TOO_LONG", "note", "--file", self.write("n.json", {"text": "n" * 401}))
        self.assertIn("Nothing was saved", reply["message"])
        self.assertIn("split it into two notes", reply["fix"])
        self.assertEqual(self.state()["learner"]["notes"], [])

    def test_a_goal_of_the_full_length_is_kept_whole_and_a_longer_one_refused(self):
        self.placed()
        goal = "To understand orbital mechanics well enough to follow a launch, " * 4
        goal = (goal + "x" * C.GOAL_MAX_CHARS)[:C.GOAL_MAX_CHARS]
        reply = self.etta("set", "goal", "--file", self.write("goal.json", {"text": goal}))
        self.assertEqual(reply["value"], goal)
        self.assertEqual(self.state()["learner"]["goal"], goal)
        reply = self.fails("E_BAD_SETTING", "set", "goal", "--file", self.write("goal.json", {"text": goal + "!"}))
        self.assertIn("The goal is 241 characters; at most 240 are kept.", reply["message"])
        self.assertEqual(self.state()["learner"]["goal"], goal)
        reply = self.fails("E_BAD_SETTING", "set", "name", "--file", self.write("name.json", {"text": "n" * 121}))
        self.assertIn("The name is 121 characters; at most 120 are kept.", reply["message"])

    def test_a_preference_shows_in_the_status_and_outlives_later_notes(self):
        self.placed()
        self.assertNotIn("preferences", self.etta("status"))
        reply = self.etta("note", "--preference", "--file", self.write("p.json", {"text": "Please leave out badge talk."}))
        self.assertEqual(reply["preference"]["text"], "Please leave out badge talk.")
        for n in range(12):
            self.etta("note", "--file", self.write("n.json", {"text": "Teaching note number %d." % n}), now=at(n + 1))
        status = self.etta("status", now=at(20))
        self.assertEqual(status["preferences"], ["Please leave out badge talk."])
        self.assertEqual([note["text"] for note in status["notes"]],
                         ["Teaching note number 11.", "Teaching note number 10.", "Teaching note number 9."])
        self.assertEqual(status["notes"][0]["date"], "2026-12-21")

    def test_export_then_import_keeps_the_preferences(self):
        self.placed()
        self.etta("note", "--preference", "--file", self.write("p.json", {"text": "Short sessions, please."}))
        exported = self.etta("export", now=at(5))
        fresh = os.path.join(self.tmp, "Laptop", "Etta")
        self.init(home=fresh)
        self.etta("import", os.path.join(self.home, exported["path"]), "--apply", home=fresh)
        self.assertEqual(self.etta("status", home=fresh, now=at(10))["preferences"], ["Short sessions, please."])


class StatusPayload(CliCase):

    def test_first_quiz_until_a_quiz_of_any_kind_is_recorded(self):
        self.init()
        self.assertIs(self.etta("status")["first_quiz"], True)
        self.etta("placement", "skip")
        self.assertIs(self.etta("status")["first_quiz"], True, "skipping the placement takes no quiz")
        failed = self.sit("alg_010", "testout", choice_quiz("T", 8, 2), 0,
                          wrong=("q1", "q2", "q3", "q4", "q5", "q6"))
        self.assertIs(failed["passed"], False)
        self.assertNotIn("first_quiz", self.etta("status", now=at(10)))

    def test_done_today_after_two_quizzes_on_one_concept(self):
        from ettalib import dashboard
        self.placed()
        first = self.sit(FIRST, "standard", standard_quiz("A"), 0, wrong=("q3", "q10"))
        self.assertIs(first["retry"]["available"], True)
        second = self.sit(FIRST, "retry", fresh(choice_quiz("Retry", 4, 1), 2), 20)
        status = self.etta("status", now=at(40))
        done = status["done_today"]
        self.assertEqual([(quiz["title"], quiz["kind"]) for quiz in done["quizzes"]],
                         [(title(FIRST), "standard"), (title(FIRST), "retry")])
        self.assertEqual(done["quizzes"][0]["score"], "8 of 10 right")
        self.assertEqual(done["quizzes"][1]["score"], "%d of %d right" % (second["score"]["correct"],
                                                                         second["score"]["total"]))
        row = self.state()["concepts"][FIRST]
        self.assertEqual(done["concepts"], [{"title": title(FIRST), "mastery_start": 0,
                                             "mastery_now": dashboard.mastery_percent(row["mastery"])}])
        self.assertEqual(done["xp"], status["gamification"]["xp_today"])
        self.assertGreater(done["xp"], 0)
        self.assertIn("First Step", done["badges"])
        if row.get("completed_on") == "2026-12-21":
            self.assertEqual(done["completed"], [title(FIRST)])

    def test_next_review_due_names_the_concepts_due_that_day(self):
        self.placed()
        self.sit(FIRST, "standard", standard_quiz("A"), 0)
        status = self.etta("status", now=at(10))
        due = self.state()["concepts"][FIRST]["due"]
        self.assertEqual((status["next_review"], status["next_review_due"]), (due, [title(FIRST)]))

    def test_the_worst_case_status_stays_small(self):
        """Five preferences and twelve notes at full length, a quiz in progress and three requests."""
        self.placed()
        for n in range(C.PREFERENCES_KEPT):
            text = ("Preference %d: " % n + "keep explanations short and concrete, " * 10)[:C.PREFERENCE_MAX_CHARS]
            self.etta("note", "--preference", "--file", self.write("p.json", {"text": text}))
        for n in range(C.NOTES_KEPT):
            text = ("Note %d: " % n + "mixes up the sign when moving a term across, " * 12)[:C.NOTE_MAX_CHARS]
            self.etta("note", "--file", self.write("n.json", {"text": text}))
        for cid in (AFTER_FIRST[0], AFTER_FIRST[1], CUR.ids()[-1]):
            self.etta("next", cid)
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  FIRST, "--kind", "standard", "--file", self.write("q.json", standard_quiz("W")),
                  now=at(1))
        status = self.etta("status", now=at(2))
        self.assertEqual(len(status["preferences"]), C.PREFERENCES_KEPT)
        self.assertEqual(len(status["notes"]), C.NOTES_IN_STATUS)
        self.assertEqual(len(status["requests"]), 3)
        self.assertIsNotNone(status["pending_quiz"])
        size = len(json.dumps(status, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        self.assertLess(size, SIZE_LIMIT, "the status payload is %d bytes" % size)


class Requests(CliCase):
    """`next`: what the learner agreed to do next, served by the plan before course order."""

    def test_a_request_is_listed_with_its_standing_and_leaves_when_its_lesson_starts(self):
        self.placed()
        locked = AFTER_FIRST[0]
        added = self.etta("next", locked)
        self.assertIs(added["added"], True)
        self.etta("next", FIRST)
        listed = self.etta("next")["requests"]
        self.assertEqual([(item["id"], item["kind"], item["standing"]) for item in listed],
                         [(locked, "lesson", "locked"), (FIRST, "lesson", "open")])
        self.assertEqual(listed[0]["needs"], [title(FIRST)])
        self.assertEqual(listed[0]["title"], title(locked))
        self.assertEqual(listed[0]["date"], "2026-12-21")
        status = self.etta("status")
        self.assertEqual(status["requests"], listed)
        self.assertIs(self.etta("next", FIRST)["added"], False, "asked for already")
        self.etta("lesson", "start", FIRST, now=at(1))
        self.assertEqual([item["id"] for item in self.etta("next", now=at(2))["requests"]], [locked])

    def test_a_locked_topic_can_be_asked_for_all_the_same(self):
        self.placed()
        locked = AFTER_FIRST[0]
        self.etta("next", locked)
        added = self.etta("next", locked, "--skip-prerequisites", now=at(1))
        self.assertIs(added["added"], True, "the last word counts")
        self.assertEqual([(item["id"], item["standing"]) for item in added["requests"]], [(locked, "open")])
        self.assertEqual(self.etta("session", now=at(2))["queue"][0]["id"], locked)
        self.assertIs(self.etta("next", locked, "--skip-prerequisites", now=at(3))["added"], False)
        self.fails("E_USAGE", "next", locked, "--testout", "--skip-prerequisites")
        self.fails("E_USAGE", "next", "--skip-prerequisites")

    def test_a_testout_request_leaves_once_the_testout_is_recorded(self):
        self.placed()
        self.etta("next", "alg_010", "--testout")
        self.assertEqual(self.state()["requests"], [{"id": "alg_010", "kind": "testout", "date": "2026-12-21"}])
        passed = self.sit("alg_010", "testout", choice_quiz("T", 8, 2), 0)
        self.assertEqual(self.state()["requests"], [])
        self.assertIn("state.json", passed["dirty"])
        self.assertNotIn("requests", self.etta("status", now=at(10)))
        reply = self.fails("E_ALREADY_ATTEMPTED", "next", "alg_010", "--testout", now=at(11))
        self.assertIn("next alg_010", reply["fix"])

    def test_a_testout_request_leaves_when_the_topic_is_quizzed_another_way(self):
        # C093: the learner asked for a test-out, then took the lesson and its quiz instead.
        # The request stayed on the list as "open" for good, although the plan ignored it
        # and quiz new refused the test-out.
        self.placed()
        self.etta("next", FIRST, "--testout")
        self.etta("lesson", "start", FIRST, now=at(1))
        listed = self.etta("next", now=at(2))["requests"]
        self.assertEqual([(item["id"], item["kind"], item["standing"]) for item in listed],
                         [(FIRST, "testout", "not in the plan")])
        self.assertIn("lesson has begun", listed[0]["why"])
        self.assertNotIn("testout", [item["kind"] for item in self.etta("session", now=at(2))["queue"]])
        self.etta("lesson", "done", FIRST, now=at(3))
        reply = self.sit(FIRST, "standard", standard_quiz(), 5)
        self.assertEqual(self.state()["requests"], [])
        self.assertIn("state.json", reply["dirty"])
        self.assertNotIn("requests", self.etta("status", now=at(20)))
        self.fails("E_ALREADY_ATTEMPTED", "next", FIRST, "--testout", now=at(21))

    def test_a_lesson_request_leaves_when_the_topic_is_passed_by_test_out(self):
        # C093: the mirror case. A failed test-out leaves the lesson still wanted.
        self.placed()
        self.etta("next", "alg_010")
        self.etta("next", "alg_012")
        self.sit("alg_012", "testout", choice_quiz("F", 8, 2), 0, wrong=("q1", "q2", "q3"))
        self.assertEqual([item["id"] for item in self.state()["requests"]], ["alg_010", "alg_012"])
        self.sit("alg_010", "testout", choice_quiz("T", 8, 2), 10)
        self.assertEqual(self.state()["requests"], [{"id": "alg_012", "kind": "lesson", "date": "2026-12-21"}])

    def test_a_request_for_a_test_out_that_is_closed_says_until_when(self):
        self.placed()
        self.sit("alg_012", "testout", choice_quiz("F", 8, 2), 0, wrong=("q1", "q2", "q3"))
        listed = self.etta("next", "alg_012", "--testout", now=at(20))["requests"]
        self.assertEqual([item["standing"] for item in listed], ["not in the plan"])
        self.assertEqual(listed[0]["why"], "a test-out on it is closed until 2026-12-22")

    def test_a_closed_test_out_is_closed_after_its_lesson_has_begun_too(self):
        # `next` said that the test-out could still be taken, and `quiz new` refused it.
        self.placed()
        self.sit("alg_001", "testout", choice_quiz("F", 8, 2), 0, wrong=("q1", "q2", "q3"))
        self.etta("next", "alg_001", "--testout", now=at(20))
        self.etta("lesson", "start", "alg_001", now=at(21))
        self.assertEqual(self.etta("next", now=at(22))["requests"][0]["why"], "a test-out on it is closed until 2026-12-22")

    def test_a_request_a_quiz_meets_leaves_in_the_quizs_own_save(self):
        # C300: a request a recorded quiz met another way left the list in a second save, made
        # by the command line alone (a "request_met" event after the quiz's own): one command
        # was two events, and a quiz recorded any other way (a replay) left the request behind.
        self.placed()
        self.etta("next", FIRST, "--testout")
        self.etta("next", "alg_010")
        self.etta("lesson", "start", FIRST, now=at(1))
        self.etta("lesson", "done", FIRST, now=at(2))

        def events():
            return [event["type"] for event in store.iter_events(self.home)]
        before = events()
        self.sit(FIRST, "standard", standard_quiz(), 5)
        self.assertEqual(self.state()["requests"], [{"id": "alg_010", "kind": "lesson", "date": "2026-12-21"}])
        self.assertEqual(events()[len(before):], ["quiz_new", "quiz_submit", "quiz_record"])
        before = events()
        self.sit("alg_010", "testout", choice_quiz("T", 8, 2), 30)
        self.assertEqual(self.state()["requests"], [])
        self.assertEqual(events()[len(before):], ["quiz_new", "quiz_submit", "quiz_record"])
        self.assertNotIn("request_met", events())

    def test_a_request_for_a_placed_topic_tells_the_tutor_to_offer_the_lesson(self):
        # The plan never brings a lesson on a topic that counts as known, so the reply says who does.
        self.placed()
        self.sit(CUR.capstone("algebra"), "testout", choice_quiz("T", 10, 2), 1)
        asked = self.etta("next", "alg_034", now=at(20))["requests"]
        self.assertEqual([(item["id"], item["standing"]) for item in asked], [("alg_034", "not in the plan")])
        self.assertIn("offer it yourself as the sitting starts", asked[0]["why"])
        self.assertEqual(self.etta("open", now=at(21))["requests"], asked)
        self.etta("lesson", "start", "alg_034", now=at(22))
        self.assertEqual(self.state()["requests"], [])
        self.etta("lesson", "done", "alg_034", now=at(23))
        resume = self.etta("status", now=at(24))["resume"]
        self.assertEqual((resume["id"], resume["step"]), ("alg_034", "take_quiz"))

    def test_a_request_to_be_taught_a_quizzed_topic_again_is_kept_and_not_called_open(self):
        # C093: the refusal of a test-out on a quizzed topic advises asking for its lesson.
        # That request is not removed by a later quiz, and its standing no longer says
        # "open" while the plan never serves it.
        self.placed()
        self.etta("lesson", "start", FIRST, now=at(1))
        self.etta("lesson", "done", FIRST, now=at(2))
        self.sit(FIRST, "standard", standard_quiz(), 5, wrong=("q1", "q2", "q3", "q4"))
        listed = self.etta("next", FIRST, now=at(20))["requests"]
        self.assertEqual([(item["id"], item["kind"], item["standing"]) for item in listed],
                         [(FIRST, "lesson", "not in the plan")])
        self.assertIn("lesson start", listed[0]["why"])
        self.sit(FIRST, "retry", with_set(choice_quiz("R", 4, 1), 2), 30)
        self.assertEqual([item["id"] for item in self.state()["requests"]], [FIRST])
        self.etta("lesson", "start", FIRST, now=at(50))
        self.assertEqual(self.state()["requests"], [])

    def test_a_testout_request_on_a_quizzed_topic_no_longer_holds_a_slot(self):
        # C093: for a record written before such a request was removed, and for a quiz put
        # back from another device. It is not listed, not counted among the five, and
        # leaves the stored list with the next request.
        self.placed()
        self.etta("lesson", "start", FIRST, now=at(1))
        self.etta("lesson", "done", FIRST, now=at(2))
        self.sit(FIRST, "standard", standard_quiz(), 5)
        state = self.state()
        state["requests"] = [{"id": FIRST, "kind": "testout", "date": "2026-12-20"}]
        store.commit(self.home, state, "test_setup", {})
        self.assertEqual(self.etta("next", now=at(20))["requests"], [])
        self.assertNotIn("requests", self.etta("status", now=at(20)))
        others = [cid for cid in CUR.ids() if cid != FIRST][:C.REQUESTS_KEPT]
        for cid in others:
            self.etta("next", cid, now=at(21))
        self.assertEqual([item["id"] for item in self.state()["requests"]], others)
        self.fails("E_USAGE", "next", CUR.ids()[C.REQUESTS_KEPT + 1], now=at(22))

    def test_a_full_list_takes_no_more_and_clear_takes_off_one_or_all(self):
        self.placed()
        ids = [cid for cid in CUR.ids()[:C.REQUESTS_KEPT + 1]]
        for cid in ids[:C.REQUESTS_KEPT]:
            self.etta("next", cid)
        reply = self.fails("E_USAGE", "next", ids[-1])
        self.assertIn("next <concept> --clear", reply["fix"])
        self.assertEqual(len(self.state()["requests"]), C.REQUESTS_KEPT)
        cleared = self.etta("next", ids[1], "--clear")
        self.assertEqual((cleared["cleared"], [item["id"] for item in cleared["requests"]]), (1, ids[:1] + ids[2:-1]))
        cleared = self.etta("next", "--clear")
        self.assertEqual((cleared["cleared"], cleared["requests"]), (C.REQUESTS_KEPT - 1, []))
        self.assertEqual(self.state()["requests"], [])
        self.fails("E_USAGE", "next", "--testout")


class PaceReplies(CliCase):
    """`pace` comes with init, with the settings that change it, and with progress."""

    def pace(self, *setting):
        return self.etta("set", *setting)["pace"]

    def test_the_route_and_target_shape_the_pace(self):
        profile = self.write("p.json", {"target": "single_variable_calculus"})
        self.etta("init", "--goal-minutes", "30", "--days-per-week", "4", "--utc-offset", "0",
                  "--profile-file", profile)
        self.etta("placement", "skip")
        direct = self.pace("route", "direct")
        closure = CUR.closure("single_variable_calculus")
        self.assertEqual(direct["to_target"], len(closure))
        subjects = [entry["domain"] for entry in direct["by_subject"]]
        self.assertEqual(subjects, sorted(subjects, key=CUR.domain_rank))
        whole = self.pace("target", "none")
        self.assertEqual(whole["to_target"], len(CUR.ids()))
        self.pace("target", "electromagnetism")
        route = self.pace("route", "direct")
        subjects = [entry["domain"] for entry in route["by_subject"]]
        self.assertLess(subjects.index("classical_mechanics"), subjects.index("electromagnetism"))
        mechanics = route["by_subject"][subjects.index("classical_mechanics")]
        self.assertLess(mechanics["included"], mechanics["total"])
        self.assertIn("pace", self.etta("progress"))
        self.assertNotIn("pace", self.etta("set", "quiz_style", "one"))

    def test_five_days_a_week_is_placed_between_the_two_schedules(self):
        self.placed()
        self.pace("days_per_week", "5")
        self.assertIn("so five days a week falls between the two", self.etta("progress")["pace"]["how_long"])

    def test_the_simulated_figures_are_only_for_a_learner_who_asks(self):
        # A learner who said "my goal is astrophysics" was told, unasked, how few concepts simulated learners finish.
        created = self.etta("init", "--goal-minutes", "30", "--days-per-week", "4", "--utc-offset", "0")
        self.assertNotIn("how_long", created["pace"])
        self.assertNotIn("how_long", self.pace("target", "astrophysics"))
        self.assertIn("simulations", self.etta("progress")["pace"]["how_long"])


class ReadOnlyCommands(CliCase):
    """mistakes, session --tomorrow and concept read the record and change nothing."""

    def snapshot(self):
        files = {}
        for folder, _, names in os.walk(self.home):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, "rb") as handle:
                    files[os.path.relpath(path, self.home)] = handle.read()
        return files

    def test_mistakes_lists_every_kept_mistake_newest_first(self):
        self.placed()
        state = self.state()
        other = AFTER_FIRST[0]
        store.set_row(state, FIRST, dict(store.row(state, FIRST), mistakes=[
            {"date": "2026-12-20", "q": "q", "a": "a", "correct": "c", "pattern": "sign_error",
             "note": "dropped the minus", "count": 3}]))
        store.set_row(state, other, dict(store.row(state, other), mistakes=[
            {"date": "2026-12-21", "q": "Work out 2 + 3 x 4", "a": "20", "correct": "14", "pattern": None},
            {"date": "2026-12-18", "q": "q", "a": "a", "correct": "c", "pattern": "order_of_operations"}]))
        store.commit(self.home, state, "test_setup", {})
        before = self.snapshot()
        reply = self.etta("mistakes")
        self.assertEqual([(item["date"], item["concept"], item["count"]) for item in reply["mistakes"]],
                         [("2026-12-21", title(other), 1), ("2026-12-20", title(FIRST), 3),
                          ("2026-12-18", title(other), 1)])
        self.assertEqual(reply["mistakes"][1]["note"], "dropped the minus")
        self.assertEqual(reply["mistakes"][0]["a"], "20")       # no pattern named: the answer itself
        self.assertEqual(reply["total"], 5)
        only = self.etta("mistakes", "--concept", FIRST)
        self.assertEqual([item["id"] for item in only["mistakes"]], [FIRST])
        self.assertEqual(self.snapshot(), before)

    def test_tomorrows_plan_changes_nothing(self):
        self.placed()
        self.sit(FIRST, "standard", standard_quiz("A"), 0)
        before = self.snapshot()
        plan = self.etta("session", "--tomorrow", now=at(10))
        self.assertEqual(plan["date"], "2026-12-22")
        self.assertIn("may change it", plan["note"])
        self.assertNotIn("dirty", plan)
        self.assertEqual(self.snapshot(), before)

    def test_concept_names_what_it_leads_to(self):
        record = self.etta("concept", FIRST, home=False)["concept"]
        self.assertNotIn("unlocks", record)
        self.assertEqual([item["title"] for item in record["leads_to"]][:1], [title(AFTER_FIRST[0])])


class QuizSave(CliCase):

    def test_answers_given_so_far_are_kept_for_submit(self):
        self.placed()
        quiz = standard_quiz()
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings", FIRST, "--kind", "standard", "--file", self.write("q.json", quiz))
        saved = self.etta("quiz", "save", "--file", self.write("a.json", {"answers": {"q1": "b", "q2": "b"}}),
                          now=at(5))
        self.assertEqual(saved["saved"], ["q1", "q2"])
        self.assertIn("pending/quiz.json", saved["dirty"])
        status = self.etta("quiz", "status", now=at(6))
        self.assertTrue(status["pending"])


class QuizFileIsRemoved(CliCase):
    """The quiz file holds the answer key and some hosts show the learner what a tool wrote,
    so once `quiz new` has sealed a quiz the engine removes the file it was given. Never a
    file in the learner's folder or the skill's folder: those are refused before sealing."""

    def pending(self):
        return self.etta("quiz", "status").get("pending")

    def test_a_sealed_quiz_file_is_removed(self):
        self.placed()
        path = self.write("quiz.json", standard_quiz())
        # C325: the warning this quiz draws is accepted.
        reply = self.etta("quiz", "new", "--accept-warnings", "alg_001", "--kind", "standard", "--file", path)
        self.assertIs(reply["input_removed"], True)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(len(reply["questions"]), len(standard_quiz()))

    def test_a_file_that_starts_with_empty_lines_is_sealed_and_removed(self):
        # quizzes.md asks for them: a host that prints the first lines of a new file prints these.
        self.placed()
        path = self.write("quiz.json", varied(standard_quiz()))
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n" * 12 + text)
        reply = self.etta("quiz", "new", "alg_001", "--kind", "standard", "--file", path)
        self.assertEqual((len(reply["questions"]), reply["input_removed"]), (10, True))
        self.assertFalse(os.path.exists(path))

    def test_a_refused_quiz_file_is_kept_to_be_fixed(self):
        self.placed()
        quiz = standard_quiz()
        del quiz[3]["options"][1]
        path = self.write("quiz.json", quiz)
        self.fails("E_BAD_QUIZ", "quiz", "new", "alg_001", "--kind", "standard", "--file", path)
        self.assertTrue(os.path.exists(path))

    def test_a_quiz_that_draws_a_warning_is_not_sealed_until_it_is_accepted(self):
        # C325: the tutor reads the warning while the file is still there to correct.
        self.placed()
        path = self.write("quiz.json", standard_quiz())
        day_file = "history/2026-12/2026-12-21.jsonl"
        history = self.read(day_file)
        reply = self.fails("E_QUIZ_WARNINGS", "quiz", "new", "alg_001", "--kind", "standard", "--file", path)
        self.assertEqual(reply["message"], "The quiz was not sealed. It draws 1 warning(s):\n- " + same_place(7))
        self.assertIn("--accept-warnings", reply["fix"])
        self.assertIn("write the whole quiz to a new file", reply["fix"])
        self.assertTrue(os.path.exists(path), "the quiz file is kept to be corrected")
        self.assertFalse(self.pending())
        self.assertEqual(self.read(day_file), history)
        reply = self.etta("quiz", "new", "alg_001", "--kind", "standard", "--file", path, "--accept-warnings")
        self.assertEqual(reply["warnings"], [same_place(7)])
        self.assertIs(reply["input_removed"], True)
        self.assertFalse(os.path.exists(path))

    def test_a_quiz_without_a_warning_is_sealed_in_one_call(self):
        # C325
        self.placed()
        path = self.write("quiz.json", varied(standard_quiz()))
        reply = self.etta("quiz", "new", "alg_001", "--kind", "standard", "--file", path)
        self.assertEqual(reply["warnings"], [])
        self.assertIs(reply["input_removed"], True)

    def test_standard_input_has_nothing_to_remove(self):
        self.placed()
        # C325: the warning this quiz draws is accepted.
        reply = self.etta("quiz", "new", "--accept-warnings", "alg_001", "--kind", "standard", "--file", "-",
                          stdin=json.dumps(standard_quiz()).encode("utf-8"))
        self.assertIs(reply["input_removed"], False)

    def test_a_file_in_the_learners_folder_is_refused_and_kept(self):
        self.placed()
        inside = [os.path.join(self.home, "quiz.json"), os.path.join(self.home, "quizzes", "quiz.json")]
        for path in inside:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(standard_quiz(), handle)
            reply = self.fails("E_BAD_FILE", "quiz", "new", "alg_001", "--kind", "standard", "--file", path)
            self.assertIn("Etta folder", reply["message"])
            self.assertIn("scratch", reply["fix"])
            self.assertTrue(os.path.exists(path), path)
            self.assertFalse(self.pending(), "nothing was sealed")
        # the same file reached through a relative path from inside the folder
        self.fails("E_BAD_FILE", "quiz", "new", "alg_001", "--kind", "standard", "--file", "quiz.json",
                   cwd=self.home)
        self.assertTrue(os.path.exists(inside[0]))

    def test_a_link_into_the_learners_folder_is_refused(self):
        if not hasattr(os, "symlink"):
            self.skipTest("no symbolic links here")
        self.placed()
        target = os.path.join(self.home, "quiz.json")
        with open(target, "w", encoding="utf-8") as handle:
            json.dump(standard_quiz(), handle)
        link = os.path.join(self.scratch, "link.json")
        folder_link = os.path.join(self.scratch, "into-etta")
        try:
            os.symlink(target, link)
            os.symlink(self.home, folder_link)
        except (OSError, NotImplementedError):
            self.skipTest("symbolic links cannot be made here")
        for path in (link, os.path.join(folder_link, "quiz.json")):
            self.fails("E_BAD_FILE", "quiz", "new", "alg_001", "--kind", "standard", "--file", path)
        self.assertTrue(os.path.exists(target))
        self.assertTrue(os.path.islink(link))

    def test_a_file_in_the_skill_folder_is_refused_and_kept(self):
        skill = os.path.join(self.tmp, "skill")
        shutil.copytree(os.path.dirname(SCRIPTS), skill,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "references", "SKILL.md"))
        engine = os.path.join(skill, "scripts", "etta.py")
        path = os.path.join(skill, "quiz.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(standard_quiz(), handle)

        def run(*args):
            done = subprocess.run([sys.executable, "-B", engine, "--home", self.home, "--now", NOW] + list(args),
                                  stdout=subprocess.PIPE, timeout=120, env=self.env, cwd=self.scratch)
            return json.loads(done.stdout.decode("utf-8"))
        self.assertIs(run("init", "--goal-minutes", "30")["ok"], True)
        self.assertIs(run("placement", "skip")["ok"], True)
        reply = run("quiz", "new", "alg_001", "--kind", "standard", "--file", path)
        self.assertEqual((reply["ok"], reply["code"]), (False, "E_BAD_FILE"))
        self.assertIn("skill", reply["message"])
        self.assertTrue(os.path.exists(path))
        # from a scratch file the same engine seals and removes it
        scratch = self.write("quiz.json", standard_quiz())
        # C325: the warning this quiz draws is accepted.
        self.assertIs(run("quiz", "new", "--accept-warnings",
                          "alg_001", "--kind", "standard", "--file", scratch)["input_removed"], True)
        self.assertFalse(os.path.exists(scratch))

    def test_a_sheet_with_no_concept_is_removed_too(self):
        self.init()
        probes = self.etta("placement", "probes")["probes"]
        path = self.write("placement.json", [dict(mc("Probe: " + probe["title"]), concept_id=probe["id"])
                                             for probe in probes])
        # C325: the warning this quiz draws is accepted.
        self.assertIs(self.etta("quiz", "new", "--accept-warnings",
                                "--kind", "placement", "--file", path)["input_removed"], True)
        self.assertFalse(os.path.exists(path))


class SkillFolderStaysClean(CliCase):

    def test_running_without_dash_b_writes_no_bytecode(self):
        skill = os.path.join(self.tmp, "skill")
        shutil.copytree(os.path.dirname(SCRIPTS), skill,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "references", "SKILL.md"))
        before = sorted(os.path.join(folder, name) for folder, _, names in os.walk(skill) for name in names)
        for args in (["init", "--goal-minutes", "30"], ["placement", "skip"], ["status"], ["dashboard"],
                     ["selfcheck"], ["doctor"]):
            done = subprocess.run([sys.executable, os.path.join(skill, "scripts", "etta.py"),
                                   "--home", self.home, "--now", NOW] + args, stdout=subprocess.PIPE, timeout=120)
            self.assertEqual(done.returncode, 0, done.stdout)
        after = sorted(os.path.join(folder, name) for folder, _, names in os.walk(skill) for name in names)
        self.assertEqual(after, before, "nothing may be written inside the skill folder")
        self.assertFalse([folder for folder, _, _ in os.walk(skill) if folder.endswith("__pycache__")])


# --- the reply contract (C338): docs/design/REPLIES.md, checked on every command ---------------

REPLIES = os.path.join(_paths.DESIGN_DIR, "REPLIES.md")
DATE = re.compile(r"\d{4}-\d{2}-\d{2}$")
TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def contract_rows(heading):
    """The rows of the first table under a heading of the contract, each a list of its cells."""
    with open(REPLIES, encoding="utf-8") as handle:
        text = handle.read()
    rows = []
    for line in text.split("\n" + heading, 1)[1].splitlines()[1:]:
        if line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
        elif rows:
            break
    return rows[2:]                                     # without the heading row and the rule under it


def names_in(cell):
    """The names a cell of the contract gives in backquotes."""
    return re.findall(r"`([^`]+)`", cell)


def kind_of(value):
    """The kind of a reply's value, in the contract's words; None for a value that is not there."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true or false"
    if isinstance(value, (int, float)):
        return "number"
    return {str: "text", list: "list", dict: "object"}[type(value)]


def relative(path):
    return (isinstance(path, str) and path != "" and not path.startswith("/") and "\\" not in path
            and ".." not in path.split("/") and not re.match(r"[A-Za-z]:", path))


FORMS = {
    "true or false": lambda value: isinstance(value, bool),
    "number": lambda value: kind_of(value) == "number",
    "text": lambda value: isinstance(value, str),
    "percent": lambda value: type(value) is int and 0 <= value <= 100,
    "date": lambda value: isinstance(value, str) and DATE.match(value) is not None,
    "time": lambda value: isinstance(value, str) and TIME.match(value) is not None,
    "relative path": relative,
    "list of text": lambda value: isinstance(value, list) and all(isinstance(item, str) for item in value),
    "list of relative paths": lambda value: isinstance(value, list) and all(relative(item) for item in value),
}


def fields_of(value, found=None):
    """Every (name, value) a reply holds, at the top and inside its other values."""
    found = [] if found is None else found
    if isinstance(value, dict):
        for name, item in value.items():
            found.append((name, item))
            fields_of(item, found)
    elif isinstance(value, list):
        for item in value:
            fields_of(item, found)
    return found


def every_command(parser, words=()):
    """The name of every command the parser takes: "status", "quiz new"."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return [name for word, sub in action.choices.items() for name in every_command(sub, words + (word,))]
    return [" ".join(words)]


class ReplyContract(unittest.TestCase):
    """C338: the same fact had different names, forms and units from one command's reply to the
    next, and nothing said which were meant. docs/design/REPLIES.md now states what every reply
    holds and lists each place a reply breaks it. Here every command is run once, in this
    process, in one learner's folder, and each reply is held to that document's own tables: a
    reply that newly breaks a rule fails, and so does an exception listed there that is gone."""

    @classmethod
    def setUpClass(cls):
        import etta
        cls.engine = etta
        cls.commands = every_command(etta.build_parser())
        cls.tmp = tempfile.mkdtemp(prefix="etta-contract-")
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        previous = os.environ.get("ETTA_NOW")
        cls.addClassCleanup(lambda: os.environ.pop("ETTA_NOW", None) if previous is None
                            else os.environ.__setitem__("ETTA_NOW", previous))
        cls.home = os.path.join(cls.tmp, "Etta")
        cls.count = 0
        cls.replies = []            # (the command's name, exit code, the reply)
        cls.file_problems = []      # a path under "dirty" that is not there, one under "removed" that is
        cls.journey()

    @classmethod
    def put(cls, value):
        cls.count += 1
        path = os.path.join(cls.tmp, "input-%d.json" % cls.count)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(value if isinstance(value, str) else json.dumps(value))
        return path

    @classmethod
    def call(cls, *args, home=None):
        home = home or cls.home
        argv = ["--home", home, "--now", at(len(cls.replies))] + [str(arg) for arg in args]
        code, out = cls.engine.run(argv)
        name = " ".join(argv[4:6]) if " ".join(argv[4:6]) in cls.commands else argv[4]
        cls.replies.append((name, code, out))
        for path in out.get("dirty", []) if code == 0 else []:
            if not os.path.isfile(os.path.join(home, path)):
                cls.file_problems.append("%s: %s is under dirty and is not there" % (name, path))
        for path in out.get("removed", []) if code == 0 else []:
            if os.path.lexists(os.path.join(home, path)) or path in out.get("dirty", []):
                cls.file_problems.append("%s: %s is under removed and is still there" % (name, path))
        return out

    @classmethod
    def journey(cls):
        """Every command of the parser at least once, most of them to a reply that worked."""
        quiz, project = standard_quiz("A"), sorted(CUR.projects())[0]
        cls.call("init", "--goal-minutes", "30", "--utc-offset", "0", "--profile-file", cls.put({"name": "Ada"}))
        for args in (("placement", "probes"), ("placement", "skip"), ("open",), ("status",), ("session",),
                     ("session", "--tomorrow"), ("brief", FIRST, "--for", "lesson"), ("concept", FIRST),
                     ("outline", CUR.domain(FIRST)), ("search", "linear"), ("lesson", "start", FIRST)):
            cls.call(*args)
        cls.call("lesson", "done", FIRST, "--rungs", "1", "--worked", "analogy", "--notes-file",
                 cls.put("# Notes\n\nA page."))
        cls.call("lesson", "notes", FIRST, "--notes-file", cls.put("# Notes\n\nA better page."))
        cls.call("note", "--file", cls.put({"text": "Likes vectors."}))
        for args in (("next", AFTER_FIRST[0]), ("next",), ("next", "--clear")):
            cls.call(*args)
        # C325: the warning this quiz draws is accepted.
        cls.call("quiz", "new", "--accept-warnings", FIRST, "--kind", "standard", "--file", cls.put(quiz))
        cls.call("quiz", "status")
        cls.call("quiz", "save", "--file", cls.put({"answers": {"q1": "b"}}))
        cls.call("quiz", "submit", "--file", cls.put(answers_for(quiz, ["q2", "q10"])))
        quiz_id = cls.call("quiz", "record", "--file", cls.put(judgments_for(quiz, ["q10"])))["quiz_id"]
        cls.call("quiz", "review", quiz_id)
        cls.call("quiz", "amend", quiz_id, "--file", cls.put({"q10": {"verdict": "correct", "basis": "key_error"}}))
        cls.call("mistakes")
        cls.call("quiz", "new", "--accept-warnings", FIRST, "--kind", "standard", "--file",
                 cls.put(with_set(standard_quiz("B"), 2)))
        cls.call("quiz", "discard")
        # Three reviews due today and the first project's concepts held, as no day of commands
        # would leave them: a sheet can then be planned and a project reviewed.
        state = store.load(cls.home)
        for cid in list(CUR.projects()[project]["req"]) + AFTER_FIRST[:3]:
            store.set_row(state, cid, dict(store.row(state, cid), attempts=2, mastery=1.0, streak=1,
                                           window=[1] * 8 + [3, 3], interval=6, due=NOW[:10],
                                           last_attempt="2026-12-15", last_correct="2026-12-15", awards="qm",
                                           recent=[{"date": "2026-12-15", "kind": "standard", "percent": 100}]))
        store.commit(cls.home, state, "test_setup", {})
        for args in (("status",), ("session", "--minutes", "30"), ("quiz", "plan", "--kind", "mixed"),
                     ("quiz", "discard")):
            cls.call(*args)
        cls.call("chart", "--file", cls.put({"title": "A parabola", "domain": [-3, 3],
                                             "funcs": [{"expr": "x^2", "label": "y = x^2"}]}))
        for args in (("dashboard",), ("progress",), ("badges",), ("forecast",), ("set", "daily_goal_minutes", "45"),
                     ("set", "name", "--file", cls.put({"text": "Ada L"})),
                     ("set", "interests", "--file", cls.put(["chess", "cycling"])), ("project", "list"),   # C342
                     ("project", "list", "--all"), ("project", "brief", project)):
            cls.call(*args)
        cls.call("project", "record", project, "--file",
                 cls.put({"score": 80, "summary": "Good.", "strengths": ["Clear steps"]}))
        for args in (("rebuild",), ("rebuild", "--apply")):
            cls.call(*args)
        exported = os.path.join(cls.home, cls.call("export")["path"])
        other = os.path.join(cls.tmp, "Other")
        os.makedirs(other)
        cls.call("import", exported)
        cls.call("import", exported, "--apply", home=other)
        for args in (("doctor",), ("selfcheck",), ("curriculum", "validate"), ("sync", "status"), ("sync", "page"),
                     ("sync", "next"), ("sync", "link"), ("sync", "unlink"), ("sync", "sitting-file"),
                     ("sync", "adopt"), ("sync", "verify"),
                     ("status", "--no-such-flag"), ("brief", "no such concept", "--for", "lesson")):
            cls.call(*args)
        # A bug, before any save and after one: the two other shapes a reply that did not work has.
        with mock.patch.object(cls.engine, "status_payload", side_effect=RuntimeError("no status")):
            cls.call("status")
        with mock.patch.object(cls.engine, "finish", side_effect=RuntimeError("no reply")):
            cls.call("note", "--file", cls.put({"text": "Prefers examples first."}))

    def worked(self):
        return [(name, out) for name, code, out in self.replies if code == 0]

    def failed(self):
        return [(name, code, out) for name, code, out in self.replies if code != 0]

    def test_every_command_is_run_and_most_of_them_work(self):
        run = set(name for name, _, _ in self.replies)
        self.assertEqual(sorted(set(self.commands) - run), [])
        refused_only = run - set(name for name, _ in self.worked())
        # These need a linked folder, and are refused in one kept on its own.
        self.assertEqual(sorted(refused_only), ["sync adopt", "sync link", "sync next", "sync sitting-file",
                                                "sync verify"])

    def test_every_reply_is_one_object_that_can_be_printed_with_ok_first(self):
        for name, code, out in self.replies:
            with self.subTest(command=name):
                self.assertEqual(json.loads(self.engine.as_text(out)), out)
                self.assertNotIn("\n", self.engine.as_text(out))
                self.assertEqual(next(iter(out)), "ok")
                self.assertIs(out["ok"], code == 0)
                self.assertIn(code, (0, 1, 2))

    def test_a_reply_that_did_not_work_holds_the_keys_of_the_contract_in_its_order(self):
        refusal = [names_in(row[0]) for row in contract_rows("## 2. A reply that did not work")]
        bug = [names_in(row[0]) for row in contract_rows("An unexpected error has the code")]
        refusal, bug = sum(refusal, []), sum(bug, [])
        self.assertEqual(refusal, ["ok", "code", "message", "fix", "say", "saved", "saved_seq"])
        self.assertEqual(bug, ["where", "raised_in", "trace", "report"])
        order = refusal[:3] + bug + refusal[3:]
        seen = set()
        for name, code, out in self.failed():
            with self.subTest(command=name, code=out.get("code")):
                self.assertEqual(list(out), [key for key in order if key in out])
                self.assertRegex(out["code"], r"^E_[A-Z_]+$")
                self.assertEqual(code, 1 if out["code"] == "E_INTERNAL" else 2)
                for key in ("message", "fix"):
                    self.assertTrue(isinstance(out[key], str) and out[key].strip(), key)
                self.assertEqual([key for key in bug if key in out and code != 1], [])
                if code == 1:
                    self.assertRegex(out["where"], r"^\w+\.py:\d+ in \w+$")
                    self.assertTrue(FORMS["list of text"](out["trace"]) and out["trace"])
                    self.assertEqual(out["report"], "exports/etta-error-report.txt")
                if "saved" in out:
                    self.assertIs(out["saved"], True)
                    self.assertIs(type(out["saved_seq"]), int)
                seen.update(out)
        self.assertEqual(sorted(set(order) - seen - {"say"}), [], "a key of the contract no reply here shows")
        for name, out in self.worked():
            self.assertEqual([key for key in ("code", "fix", "where", "trace") if key in out], [], name)

    def test_the_fields_that_mean_one_thing_hold_that_form_wherever_they_appear(self):
        rows = contract_rows("## 3. Fields that mean one thing everywhere")
        many_kinds = set(names_in(row[0])[0] for row in contract_rows("## 4. One name, one kind of value"))
        self.assertGreater(len(rows), 15)
        for row in rows:
            (field,), form = names_in(row[0]), row[1]
            with self.subTest(field=field):
                self.assertNotIn(field, many_kinds)
                values = [value for name, code, out in self.replies for key, value in fields_of(out)
                          if key == field and value is not None]
                self.assertTrue(values, "no reply here holds it")
                wrong = [value for value in values if not FORMS[form](value)]
                self.assertEqual(wrong[:3], [], "not %s" % form)

    def test_what_is_under_dirty_is_there_and_what_is_under_removed_is_gone(self):
        self.assertEqual(self.file_problems, [])
        self.assertGreater(len([1 for _, out in self.worked() if out.get("removed")]), 1)

    def test_a_name_holds_one_kind_of_value_except_where_the_contract_lists_it(self):
        kinds = {}
        for name, code, out in self.replies:
            for field, value in fields_of(out):
                if value is not None:
                    kinds.setdefault(field, set()).add(kind_of(value))
        found = {field: sorted(seen) for field, seen in kinds.items() if len(seen) > 1}
        listed = {names_in(row[0])[0]: sorted(kind.strip() for kind in row[1].split(","))
                  for row in contract_rows("## 4. One name, one kind of value")}
        self.assertGreater(len(kinds), 250)
        self.assertEqual(found, listed)

    def test_the_names_the_contract_gives_for_one_fact_are_still_the_replies_names(self):
        seen = set(field for name, code, out in self.replies for field, _ in fields_of(out))
        rows = contract_rows("## 5. One fact under several names or in several units")
        self.assertGreater(len(rows), 5)
        for row in rows:
            with self.subTest(fact=row[0]):
                self.assertGreater(len(names_in(row[1])), 1)
                self.assertEqual(sorted(set(names_in(row[1])) - seen), [], "no longer a name in any reply")

    def test_removed_comes_only_with_dirty_and_the_contract_lists_who_leaves_it_out(self):
        with open(REPLIES, encoding="utf-8") as handle:
            after = handle.read().split("These commands write and never give `removed`", 1)[1]
        listed = names_in([line for line in after.splitlines() if line.startswith("`")][0])
        with_removed = set(name for name, out in self.worked() if "removed" in out)
        self.assertEqual([name for name, out in self.worked() if "removed" in out and "dirty" not in out], [])
        without = set(name for name, out in self.worked() if "dirty" in out) - with_removed
        self.assertEqual(sorted(without), listed)
        self.assertGreater(len(with_removed), 5)


if __name__ == "__main__":
    unittest.main()
