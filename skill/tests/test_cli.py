"""The command line, run the way the tutor runs it: `python3 -B etta.py ...` as a subprocess,
against throwaway learner folders, with the clock set by --now.

Every call made through `CliCase.etta` is also checked for the promises every command makes:
exactly one line of compact JSON on stdout, nothing on stderr, "ok" true with exit 0 or an
error object with a code and a fix with exit 2, every path under "dirty" really written and
every path under "removed" really gone.


The commands run on the shipped curriculum, whose content is revised over time: what a
test needs to know about it (titles, prerequisites, counts) is read from the curriculum
here, never written in. Only ids of the older app's original concepts are named.
"""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import _paths
from test_quizflow_support import answers_for, choice_quiz, judgements_for, mc, sheet, standard_quiz
from ettalib import clock, curriculum, session, store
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
        self.etta("quiz", "new", concept, "--kind", kind, "--file", quiz_file, now=at(minute))
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, wrong)),
                  now=at(minute + 5))
        return self.etta("quiz", "record", "--file", self.write("judgements.json", judgements_for(quiz, wrong)),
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
        self.assertEqual(sorted(reply["dirty"]), ["etta.json", "history/2026-12/2026-12-21.jsonl", "state.json"])
        self.assertIs(reply["first_run"], True)
        self.assertEqual(reply["learner"], {"name": "Sam", "goal": "physics", "target": "astrophysics"})
        self.assertEqual(reply["today"], "2026-12-21")
        settings = reply["settings"]
        self.assertEqual((settings["daily_goal_minutes"], settings["days_per_week"]), (45, 3))
        self.assertEqual((settings["tz"], settings["utc_offset_minutes"]), (None, 60))
        self.assertEqual((settings["quiz_style"], settings["math_style"], settings["engine_profile"]),
                         ("sheet", "latex", "etta2"))
        self.assertEqual(reply["session"]["mode"], "first_run")
        self.assertEqual(reply["gamification"]["xp"], 0)
        self.assertIsNone(reply["pending_quiz"])
        self.assertEqual(self.state()["learner"]["interests"], ["cycling", "works as a nurse"])

    def test_status_on_a_first_run_includes_the_placement_probes(self):
        self.init()
        reply = self.etta("status")
        self.assertIs(reply["first_run"], True)
        self.assertEqual([probe["id"] for probe in reply["placement_probes"]],
                         ["alg_010", "alg_025", "alg_042", "alg_051", "precalc_001", "trig_007"])
        self.assertTrue(all(probe["objectives"] and probe["title"] for probe in reply["placement_probes"]))
        self.assertEqual(self.etta("placement", "probes")["probes"], reply["placement_probes"])
        self.assertLess(len(json.dumps(reply, ensure_ascii=False)), SIZE_LIMIT)
        self.etta("placement", "skip")
        after = self.etta("status")
        self.assertIs(after["first_run"], False)
        self.assertNotIn("placement_probes", after)

    def test_init_twice_is_refused(self):
        self.init()
        self.fails("E_ALREADY_INITIALISED", "init", "--goal-minutes", "30")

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
        self.assertEqual(reply["learner"], {"name": None, "goal": None, "target": "precalculus"})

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
        probes = created["placement_probes"]
        self.assertSmall(created)

        # --- placement: one question per probe, the first two right ---------------------
        quiz = [dict(mc("Probe: " + probe["title"]), concept_id=probe["id"]) for probe in probes]
        sheet = self.etta("quiz", "new", "--kind", "placement", "--file", self.write("placement.json", quiz),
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
        self.assertEqual(done["xp"], [{"amount": C.LESSON_XP, "reason": "lesson:" + start}])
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
        sheet = self.etta("quiz", "new", start, "--kind", "standard", "--file", self.write("quiz.json", quiz),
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
        judgements = {"judgements": {"q8": {"score": 0.9, "feedback": "Clear reasoning."},
                                     "q10": {"error_pattern": "misapplies_in_context", "note": "used the wrong unit"}},
                      "felt": "ok"}
        result = self.etta("quiz", "record", "--file", self.write("judgements.json", judgements), now=at(55))
        self.assertEqual(result["score"], {"correct": 8, "total": 10, "percent": 79})
        self.assertIs(result["passed"], True)
        # SPEC-2 2.1: 0.75 * 8/10 + 0.25 * (1 of 2 transfer) = 0.725, under the gate.
        self.assertEqual((result["mastery"]["after"], result["mastery"]["status_after"]), (0.73, "in_progress"))
        self.assertEqual(result["gate"]["cleared"], False)
        self.assertEqual(result["retry"], {"available": True, "needs_transfer": True, "n": 4})
        self.assertEqual(result["schedule"]["next_review"], "2026-12-22")
        self.assertEqual(result["xp"], [{"amount": C.QUIZ_XP, "reason": "quiz:" + start}])
        self.assertIn("8 of 10 - a pass, but %s is not complete yet." % title, result["say"])
        self.assertIn("retry", result["say"])
        self.assertNotIn("nothing to do", result["say"].lower())
        self.assertEqual(result["removed"], ["pending/quiz.json"])
        self.assertEqual(result["review"][9]["pattern"], "misapplies_in_context")
        report = [path for path in result["dirty"] if path.endswith(".md")][0]
        self.assertIn("**Pattern to watch:** misapplies in context - used the wrong unit", self.read(report))
        self.assertEqual(self.etta("quiz", "review", result["quiz_id"], now=at(56))["review"], result["review"])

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
        self.assertIn("first_step", [badge["id"] for badge in status["badges_new"]])
        self.assertSmall(status)
        for purpose in ("lesson", "quiz", "review", "retry", "explain", "testout", "check"):
            self.assertSmall(self.etta("brief", start, "--for", purpose, now=at(61)))
        forecast = self.etta("forecast", "--days", "7", now=at(62))["forecast"]
        self.assertEqual(len(forecast), 7)
        self.assertEqual(forecast[6], {"date": "2026-12-27", "due": 1, "ids": [start]})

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
        self.etta("quiz", "new", nxt, "--kind", "standard", "--file", self.write("long.json", quiz),
                  now=at(20))
        status = self.etta("status", now=at(21))
        self.assertEqual(status["pending_quiz"]["concept"]["id"], nxt)
        self.assertEqual((status["resume"]["step"], status["resume"]["id"]), ("finish_quiz", nxt))
        self.assertSmall(status)
        self.assertGreater(len(json.dumps(self.etta("quiz", "status", now=at(21)))), SIZE_LIMIT / 2)
        self.assertSmall(self.etta("session", "--minutes", "60", now=at(22)))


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
                "engine_profile": ("exact", "exact"), "utc_offset_minutes": ("-300", -300),
                "route": ("direct", "direct"),
                "target": ("Linear Algebra", "linear_algebra"),
                "goal": ("calculus for work", "calculus for work"), "name": ("none", None)}
        for key, (typed, stored) in good.items():
            self.assertEqual(self.etta("set", key, typed)["value"], stored, key)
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
               "engine_profile": ("etta3",), "utc_offset_minutes": ("900", "east"), "tz": ("Mars/Olympus",),
               "route": ("shortest", ""),
               "streak": ("100",), "xp": ("9999",)}
        for key, values in bad.items():
            for value in values:
                self.fails("E_BAD_SETTING", "set", key, value)
        self.fails("E_UNKNOWN_DOMAIN", "set", "target", "alchemy")
        self.fails("E_USAGE", "set", "name")
        self.fails("E_USAGE", "set", "name", "Sam", "--file", self.write("n.json", "Sam"))
        self.assertEqual(self.read("state.json"), before)

    def test_learner_text_can_be_set_from_a_file(self):
        self.placed()
        reply = self.etta("set", "goal", "--file", self.write("goal.json", {"value": TRICKY}))
        self.assertEqual(reply["value"], TRICKY)
        self.assertEqual(self.etta("status")["learner"]["goal"], TRICKY)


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
        self.fails("E_BAD_FILE", "chart", "--file", missing)
        self.fails("E_BAD_FILE", "note", "--file", self.write("list.json", ["a", "b"]))
        deep = self.write("deep.json", "[" * 50000 + "]" * 50000)
        self.fails("E_BAD_FILE", "quiz", "new", "alg_001", "--kind", "standard", "--file", deep)

    def test_quiz_errors_tell_the_tutor_what_to_fix(self):
        self.placed()
        quiz = standard_quiz()
        del quiz[3]["options"][1]                       # q4 loses its correct option
        reply = self.fails("E_BAD_QUIZ", "quiz", "new", "alg_001", "--kind", "standard",
                           "--file", self.write("quiz.json", quiz))
        self.assertIn("q4", reply["message"])
        self.assertIn("quiz new", reply["fix"])
        good = self.write("quiz.json", standard_quiz())
        self.etta("quiz", "new", "alg_001", "--kind", "standard", "--file", good)
        reply = self.fails("E_QUIZ_PENDING", "quiz", "new", "alg_001", "--kind", "standard", "--file", good)
        self.assertIn("quiz discard", reply["fix"])
        self.fails("E_QUIZ_PENDING", "quiz", "plan", "--kind", "mixed")
        self.fails("E_NOT_SUBMITTED", "quiz", "record")
        self.fails("E_NOT_SUBMITTED", "quiz", "submit")                 # no file: nothing to show again yet
        reply = self.fails("E_INCOMPLETE", "quiz", "submit", "--file", self.write("a.json", {"q1": "b"}))
        self.assertIn("q2", reply["message"])
        blanked = self.etta("quiz", "submit", "--file", self.write("a.json", {"q1": "b"}), "--blank-rest")
        self.assertEqual(len(blanked["blank"]), 9)
        dropped = self.etta("quiz", "discard")
        self.assertEqual(dropped["discarded"], "q-20261221-150000-alg_001")
        self.assertEqual(dropped["removed"], ["pending/quiz.json"])

    def test_a_bug_is_reported_as_one_json_object_with_exit_1(self):
        self.placed()
        state = self.state()
        state["concepts"]["alg_001"] = {"attempts": "many"}          # a state no command would write
        store.commit(self.home, state, "test_setup", {})
        reply = self.etta("status", code=1)
        self.assertEqual(reply["code"], "E_INTERNAL")
        self.assertIn("TypeError", reply["message"])
        self.assertIn(".py:", reply["where"])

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
        self.etta("quiz", "new", "alg_001", "--kind", "standard", "--file", self.write("quiz.json", quiz))
        answers = answers_for(quiz)
        answers["answers"]["q6"] = TRICKY               # a fill-in the checker cannot read
        answers["answers"]["q8"] = TRICKY + "\nsecond line"
        submitted = self.etta("quiz", "submit", "--file", self.write("answers.json", answers))
        self.assertEqual([item["learner_answer"] for item in submitted["to_judge"]],
                         [TRICKY, TRICKY + "\nsecond line"])
        judgements = {"q6": {"verdict": "incorrect", "note": TRICKY}, "q8": {"score": 0.2, "feedback": TRICKY}}
        result = self.etta("quiz", "record", "--file", self.write("judgements.json", judgements))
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
        name = self.etta("set", "name", os.fsdecode(b"Zo\xff"))        # an odd byte in an argument
        self.assertEqual(name["value"], "Zo?")

        quiz = standard_quiz()
        self.etta("quiz", "new", "alg_001", "--kind", "standard", "--file", self.write("quiz.json", quiz))
        answers = answers_for(quiz)
        answers["answers"]["q8"] = "HALF"
        text = json.dumps(answers).replace("HALF", "half \\ud800 of a pair")
        submitted = self.etta("quiz", "submit", "--file", self.write("answers.json", text))
        self.assertEqual(submitted["to_judge"][0]["learner_answer"], "half ? of a pair")
        judgements = json.dumps({"q8": {"score": 0.2, "feedback": "HALF"}}).replace("HALF", "see \\udfff")
        result = self.etta("quiz", "record", "--file", self.write("judgements.json", judgements))
        self.assertEqual(result["review"][7]["your_answer"], "half ? of a pair")
        self.assertEqual(result["review"][7]["feedback"], "see ?")
        state = self.state()
        self.assertNotIn("_recovered_from", state)
        self.assertEqual((state["learner"]["name"], state["learner"]["goal"]), ("Zo?", "physics ?"))

    def test_lesson_notes_round_trip(self):
        self.placed()
        text = "# My notes\n\n" + TRICKY + "\n\n```\ncode $HOME `x`\n```\n"
        done = self.etta("lesson", "done", "alg_001", "--notes-file", self.write("notes.md", text))
        self.assertTrue(self.read(done["notes_path"]).endswith(text))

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
        self.assertEqual(sorted(doctor["modules"]), ["sqlite3", "zlib", "zoneinfo"])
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
        self.assertEqual(exported["path"], "exports/etta-export-2026-12-21.json")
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

    def test_import_astrolabe(self):
        try:
            import sqlite3
        except ImportError:
            self.skipTest("this Python has no sqlite3")
        self.placed()
        db = os.path.join(self.scratch, "astrolabe.db")
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE concepts (id TEXT PRIMARY KEY, mastery_score REAL, ease_factor REAL, "
                     "interval_days INTEGER, next_review TEXT, last_correct TEXT, attempt_count INTEGER, "
                     "streak_correct INTEGER)")
        conn.executemany("INSERT INTO concepts VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                         [("alg_001", 0.9, 2.6, 15, "2027-01-02", "2026-12-18", 3, 2),
                          ("alg_002", 0.0, 2.5, 1, None, None, 0, 0),
                          ("old_777", 0.5, 2.5, 1, None, None, 2, 0)])
        conn.commit()
        conn.close()
        dry = self.etta("import-astrolabe", db)
        self.assertEqual((dry["applied"], dry["would_import"], dry["unknown_ids"]), (False, 1, ["old_777"]))
        self.assertEqual(self.state()["concepts"], {})
        applied = self.etta("import-astrolabe", db, "--apply")
        self.assertEqual((applied["applied"], applied["imported"]), (True, 1))
        row = self.state()["concepts"]["alg_001"]
        # SPEC-2 6: the app counted answers, the plugin counts quizzes.
        self.assertEqual((row["attempts"], row["streak"]), (max(1, math.ceil(3 / 10)), min(2, C.EASY_STREAK - 1)))
        self.assertIn("summary", applied)
        self.fails("E_BAD_IMPORT", "import-astrolabe", os.path.join(self.scratch, "missing.db"))

    def test_import_astrolabe_reads_the_apps_json_export(self):
        self.placed()
        export = {"concepts": [{"id": "alg_001", "masteryScore": 0.9, "easeFactor": 2.6, "intervalDays": 15,
                                "nextReview": "2027-01-02", "lastCorrect": "2026-12-18", "attemptCount": 25,
                                "streakCorrect": 9}],
                  "settings": [{"key": "daily_goal_minutes", "value": "30"}]}
        path = self.write("astrolabe-export.json", export)
        dry = self.etta("import-astrolabe", path)
        self.assertEqual((dry["applied"], dry["would_import"]), (False, 1))
        applied = self.etta("import-astrolabe", path, "--apply")
        row = self.state()["concepts"]["alg_001"]
        self.assertEqual((applied["applied"], row["attempts"], row["streak"]), (True, 3, C.EASY_STREAK - 1))

    def test_import_etta_carries_standing_through_the_map(self):
        self.placed()
        mapping = CUR.import_map()
        rows = mapping.get("concepts", mapping) if isinstance(mapping, dict) else {}
        key = next(k for k, row in sorted(rows.items())
                   if isinstance(row, dict) and row.get("match") == "same" and len(row.get("plugin_ids", [])) == 1
                   and not CUR.prereqs(row["plugin_ids"][0]))
        target = rows[key]["plugin_ids"][0]
        export = {"app": "Etta", "exportVersion": 1, "exportedAt": "2026-12-19T20:00:00Z",
                  "concepts": [{"id": key, "domain": "algebra", "module": "m", "title": key, "prerequisites": [],
                                "learningObjectives": [], "difficultyTier": 1, "errorPatterns": [],
                                "masteryScore": 0.9, "easeFactor": 2.5, "intervalDays": 6,
                                "nextReview": "2026-12-27", "lastCorrect": "2026-12-19", "lastLatencyMs": None,
                                "attemptCount": 2, "streakCorrect": 1}],
                  "quizAnswers": [], "xpEvents": [], "masterySnapshots": [], "sessionMinutes": [],
                  "settings": {}}
        path = self.write("etta-export.json", export)
        dry = self.etta("import-etta", path)
        self.assertIs(dry["applied"], False)
        self.assertEqual(self.state()["concepts"], {}, "a dry run changes nothing")
        applied = self.etta("import-etta", path, "--apply")
        self.assertIs(applied["applied"], True)
        self.assertGreater(self.state()["concepts"][target]["attempts"], 0)
        self.fails("E_BAD_IMPORT", "import-etta", os.path.join(self.scratch, "missing.db"))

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
        self.fails("E_LOG_INCOMPLETE", "rebuild", "--apply", now=at(15))
        self.assertEqual(self.state()["xp"]["total"], earned)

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
        self.etta("quiz", "new", "alg_001", "--kind", "standard", "--file", self.write("q.json", standard_quiz()))
        with open(os.path.join(self.home, "state.json"), "w", encoding="utf-8") as handle:
            handle.write("{ not json")
        doctor = self.etta("doctor", now=at(90))
        self.assertTrue(doctor["home"]["state"].startswith("recovered from "), doctor["home"]["state"])
        self.assertEqual(doctor["home"]["pending_quiz"]["age_hours"], 1.5)
        self.assertNotIn("questions", doctor["home"]["pending_quiz"])
        self.assertIs(doctor["home"]["writable"], True)
        self.assertIn("recovered_from", self.etta("status", now=at(91)))

    def test_testout_and_review_through_the_command_line(self):
        self.placed()
        passed = self.sit("alg_010", "testout", choice_quiz("T", 8, 2), 0)
        ancestors = CUR.ancestors("alg_010")
        self.assertEqual(passed["seeded"], len(ancestors))
        self.assertEqual(passed["credited"]["n"], len(ancestors))
        self.assertEqual(passed["mastery"]["status_after"], "completed")
        self.fails("E_NOT_ATTEMPTED", "quiz", "new", ancestors[-1], "--kind", "review",
                   "--file", self.write("r.json", choice_quiz("R", 5)), now=at(10))
        review_file = self.write("r.json", choice_quiz("R", 5))
        self.etta("quiz", "new", "alg_010", "--kind", "review", "--file", review_file, now="2026-12-27T15:00:00Z")
        self.etta("quiz", "submit", "--file", self.write("a.json", answers_for(choice_quiz("R", 5))),
                  now="2026-12-27T15:05:00Z")
        reviewed = self.etta("quiz", "record", "--felt", "hard", now="2026-12-27T15:06:00Z")
        self.assertEqual(reviewed["schedule"]["quality"], "hard")
        self.assertEqual(reviewed["xp"], [{"amount": C.REVIEW_XP, "reason": "review:alg_010"}])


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
        """Make `ids` quizzed and completed, with a review due on `due`."""
        state = self.state()
        for cid in ids:
            store.set_row(state, cid, dict(store.row(state, cid), attempts=2, mastery=0.9, streak=1,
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
        self.assertIn("Badge earned", record["say"])
        listed = self.etta("badges", now=at(20))
        earned = {badge["id"]: badge["earned"] for badge in listed["badges"] if badge["earned"]}
        self.assertEqual(earned["first_step"], "2026-12-21")
        self.assertEqual(listed["earned"], len(earned))
        # The next sitting's status names what was earned last time; the one after does not.
        tomorrow = self.etta("status", now="2026-12-22T15:00:00Z")
        self.assertIn("first_step", [badge["id"] for badge in tomorrow["badges_new"]])
        self.etta("lesson", "start", AFTER_FIRST[0], now="2026-12-22T15:10:00Z")
        later = self.etta("status", now="2026-12-24T15:00:00Z")
        self.assertNotIn("badges_new", later)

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
        made = self.etta("quiz", "new", "--kind", "mixed", "--file", self.write("mixed.json", quiz), now=at(1))
        self.assertEqual(made["n"], len(quiz))
        status = self.etta("status", now=at(2))
        self.assertEqual((status["resume"]["step"], status["resume"]["title"]), ("finish_quiz", "Mixed review"))
        wrong = ("q%d" % (C.MIXED_QUESTIONS_PER_CONCEPT + 1),)       # one slip on the second concept
        self.etta("quiz", "submit", "--file", self.write("a.json", answers_for(quiz, wrong)), now=at(10))
        result = self.etta("quiz", "record", now=at(11))
        self.assertEqual([item["id"] for item in result["concepts"]], chosen)
        self.assertIn("on the mixed review", result["say"])
        self.assertIn(title(chosen[1]), result["say"])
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
        self.etta("quiz", "new", "--kind", "milestone", "--file", self.write("m.json", quiz), now=at(1))
        self.etta("quiz", "submit", "--file", self.write("a.json", answers_for(quiz)), now=at(20))
        result = self.etta("quiz", "record", now=at(21))
        self.assertIn("Everything held up", result["say"])
        self.assertEqual(self.state()["milestones"], {"last": "2026-12-21", "count": 1})
        self.assertIn({"amount": C.MILESTONE_XP, "reason": "milestone"}, result["xp"])
        refused = self.fails("E_MILESTONE_NOT_DUE", "quiz", "plan", "--kind", "milestone", now=at(30))
        self.assertTrue(refused["fix"])
        self.assertIs(self.etta("status", now=at(31))["milestone"]["due"], False)

    def test_sheets_and_checks_need_the_etta2_profile(self):
        self.placed()
        self.etta("set", "engine_profile", "exact")
        self.fails("E_NOT_IN_PROFILE", "quiz", "plan", "--kind", "mixed")
        self.assertNotIn("milestone", self.etta("status"))

    def test_a_check_before_what_builds_on_a_placed_concept(self):
        self.placed()
        state = self.state()
        store.set_row(state, FIRST, dict(store.row(state, FIRST), seeded=True, mastery=C.SEED_MASTERY,
                                         due="2027-02-19", last_correct="2026-12-21"))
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
        self.etta("quiz", "new", FIRST, "--kind", "check", "--file", self.write("c.json", quiz), now=at(1))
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


if __name__ == "__main__":
    unittest.main()
