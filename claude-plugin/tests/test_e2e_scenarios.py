"""Whole learners, start to finish, on the shipped curriculum.

Each scenario drives the command line in process (`etta.run`, the function the script's
`main` calls) the way the tutor would: read the plan, teach, write a quiz file, submit the
learner's answers, record. The clock is always given with --now and moves forward a minute
per command; no test reads the real clock. Learner text only ever travels in files.

The curriculum is the real one and is still growing, so nothing here pins a concept count,
a module's contents or an id the older app did not have: scenarios find what they need
(the first concepts in course order, a subject's capstone, a project's requirements) from
the curriculum itself and assert properties and what the learner is told ("say").

Scenarios:
  - a new learner's first six weeks: open, init, placement, lessons, a pass that does not
    complete (gate and retry), the retry, reviews coming due, a mixed review sheet, a failed
    quiz and the relearn it brings, a milestone a month in, a two-week break and the
    catch-up, then export and import into a fresh folder
  - a learner who starts above algebra: subject test-outs through the capstones, a project
  - a learner who answers every placement probe, then the check of a placed prerequisite
  - a learner who skipped placement and takes it a few days later
  - a record written by part 1 (built by hand from SPEC.md section 2), which is in a data
    format the engine no longer reads: it is refused and left exactly as it is
  - a curriculum upgrade in the middle of a course (a temporary data folder with extra
    concepts and extra prerequisites): nothing started, quizzed or only begun, becomes locked
    and no row is lost
  - a record written against the previous (461-concept) content, whose concepts have since
    gained prerequisites: the same guarantees, and the upgrade is recorded once

Every scenario runs under test_typed_support.ArgumentWatch (C426): each argument a function
of the quiz modules declares with a class of ettalib/typed.py is held to that declaration
at every call, and the scenario fails at its end if one did not fit.
"""

import json
import math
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
from ettalib import constants as C  # noqa: E402
from ettalib import curriculum, session, shape, store  # noqa: E402
from test_quizflow_support import answers_for, choice_quiz, judgments_for, mc, sheet, standard_quiz  # noqa: E402
from test_typed_support import ArgumentWatch, quiz_problems  # noqa: E402

CUR = curriculum.default()
START = datetime(2027, 1, 4, 15, 0, tzinfo=timezone.utc)      # a Monday
REVIEW_KINDS = ("review", "relearn")


def title(cid):
    return CUR.meta(cid)["title"]


def subject_name(domain):
    return next(entry["display_name"] for entry in CUR.domains() if entry["domain"] == domain)


def opening(n):
    """The first `n` concepts in course order whose prerequisites all come before them."""
    chosen = []
    for cid in CUR.ids():
        if len(chosen) == n:
            break
        if all(pid in chosen for pid in CUR.prereqs(cid)):
            chosen.append(cid)
    return chosen


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class Tutor:
    """One learner's folder, driven through the command line on a fake clock."""

    def __init__(self, case, home, start=START):
        self.case = case
        self.home = home
        self.clock = start
        self.scratch = os.path.join(case.tmp, "scratch-" + os.path.basename(os.path.dirname(home)))
        os.makedirs(self.scratch, exist_ok=True)
        self.files = 0
        self.log = []                 # every command run: (argv, reply)

    # --- time -------------------------------------------------------------------------------

    def day(self, n, hour=15):
        """Move the clock to day `n` (counted from START)."""
        moment = START.replace(hour=hour) + timedelta(days=n)
        self.case.assertGreater(moment, self.clock, "the clock only moves forward")
        self.clock = moment

    @property
    def today(self):
        return self.clock.date().isoformat()

    def on(self, n):
        return (START + timedelta(days=n)).date().isoformat()

    # --- commands ---------------------------------------------------------------------------

    def write(self, content):
        self.files += 1
        path = os.path.join(self.scratch, "f%03d.json" % self.files)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(content, handle, ensure_ascii=False)
        return path

    def call(self, *args, code=0, home=None):
        """One command, a minute after the last. Checks the reply's promises; returns it."""
        self.clock += timedelta(minutes=1)
        argv = [] if home is False else ["--home", home or self.home]
        argv += ["--now", iso(self.clock)] + [str(arg) for arg in args]
        saved = os.environ.get("ETTA_NOW")
        try:
            got, reply = etta.run(argv)
        finally:
            if saved is None:
                os.environ.pop("ETTA_NOW", None)
            else:
                os.environ["ETTA_NOW"] = saved
        self.log.append((argv, reply))
        context = "%s\n%s" % (" ".join(argv), json.dumps(reply, ensure_ascii=False)[:3000])
        self.case.assertEqual(got, code, context)
        json.dumps(reply, ensure_ascii=False)          # always one JSON object
        if code == 0:
            folder = home or self.home
            for relpath in reply.get("dirty", []):
                self.case.assertTrue(os.path.isfile(os.path.join(folder, relpath)), context)
            for relpath in reply.get("removed", []):
                self.case.assertFalse(os.path.exists(os.path.join(folder, relpath)), context)
                self.case.assertNotIn(relpath, reply.get("dirty", []), context)
        else:
            self.case.assertTrue(reply["code"].startswith("E_") and reply["message"] and reply["fix"], context)
        return reply

    def fails(self, code, *args, **kwargs):
        reply = self.call(*args, code=2, **kwargs)
        self.case.assertEqual(reply["code"], code, reply)
        return reply

    def state(self):
        return store.load(self.home)

    def row(self, cid):
        return store.row(self.state(), cid)

    # --- teaching ---------------------------------------------------------------------------

    def sit(self, cid, kind, quiz, wrong=(), felt=None):
        """quiz new, submit, record. Returns the record reply.

        Each prompt gains the number of the file it is written to, so that no question repeats
        an earlier one with the same numbers and options (the engine refuses those as stale)."""
        # C325: the warning this quiz draws is accepted.
        quiz = [dict(question, prompt="%s (sheet %d)" % (question["prompt"], self.files + 1)) for question in quiz]
        args = ["quiz", "new", "--accept-warnings"] + ([cid] if cid else []) + ["--kind", kind, "--file", self.write(quiz)]
        made = self.call(*args)
        self.case.assertEqual(made["n"], len(quiz))
        self.call("quiz", "submit", "--file", self.write(answers_for(quiz, wrong)))
        record = ["quiz", "record", "--file", self.write(judgments_for(quiz, wrong))]
        if felt:
            record += ["--felt", felt]
        reply = self.call(*record)
        self.case.assertEqual(reply["removed"], ["pending/quiz.json"])
        self.case.assertTrue(reply["say"])
        return reply

    def learn(self, cid, wrong=()):
        """A lesson and its first quiz."""
        self.call("brief", cid, "--for", "lesson")
        self.call("lesson", "start", cid)
        self.call("lesson", "done", cid)
        return self.sit(cid, "standard", standard_quiz("Q%d" % self.files), wrong)

    def review(self, cid, wrong=()):
        self.call("brief", cid, "--for", "review")
        n = C.QUIZ_KINDS["review"][0]
        return self.sit(cid, "review", choice_quiz("R%d" % self.files, n, transfers=1), wrong)

    def check(self, cid):
        n = C.QUIZ_KINDS["check"][0]
        return self.sit(cid, "check", choice_quiz("C%d" % self.files, n, transfers=C.CHECK_TRANSFER_MAX))

    def mixed(self):
        """Take today's mixed review sheet, every answer right."""
        planned = self.call("quiz", "plan", "--kind", "mixed")
        chosen = [item["id"] for item in planned["concepts"]]
        quiz = sheet("M%d" % self.files, chosen, planned["questions"]["per_concept"], transfer_first=True)
        return chosen, self.sit(None, "mixed", quiz)

    def study(self, new_limit, fail=None, mixed=True):
        """Work through today's plan as the tutor would. Returns {concept id: record reply}.

        At most `new_limit` new concepts are started. `fail` names a concept whose first quiz
        goes badly (eight of ten wrong). A mixed sheet is taken when offered and `mixed`.
        """
        done, started = {}, 0
        for _ in range(200):
            plan = self.call("session")
            if mixed and plan.get("mixed_option"):
                chosen, reply = self.mixed()
                for cid in chosen:
                    done[cid] = reply
                continue
            todo = [item for item in plan["queue"] if item["id"] not in done]
            if not todo:
                break
            item = todo[0]
            if item["kind"] in ("new", "continue") and started >= new_limit:
                rest = [other for other in todo if other["kind"] not in ("new", "continue")]
                if not rest:
                    break
                item = rest[0]
            if item["kind"] in REVIEW_KINDS:
                done[item["id"]] = self.review(item["id"])
            elif item["kind"] == "check":
                done[item["id"]] = self.check(item["id"])
            elif started < new_limit:
                started += 1
                wrong = ("q1", "q2", "q3", "q4", "q5", "q6", "q7", "q9") if item["id"] == fail else ()
                done[item["id"]] = self.learn(item["id"], wrong)
            else:
                break
        return done


class Scenario(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-scenario-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        saved = {key: os.environ.get(key) for key in ("ETTA_NOW", "ETTA_HOME", "HOME")}

        def restore():
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.addCleanup(restore)
        os.environ.pop("ETTA_NOW", None)
        os.environ.pop("ETTA_HOME", None)
        os.environ["HOME"] = os.path.join(self.tmp, "userhome")
        os.makedirs(os.environ["HOME"])
        # C426: while the scenario runs, every argument the quiz modules declare with a class
        # of ettalib/typed.py is held to its declaration as the call is made, and what such a
        # function returns to the declaration of that (test_typed_support.ArgumentWatch).
        self.watch = ArgumentWatch()
        self.watch.start()
        self.addCleanup(self.assertArgumentsFitted)

    def assertArgumentsFitted(self):
        self.watch.stop()
        self.assertEqual(self.watch.found, [],
                         "an argument does not fit the class of ettalib/typed.py its function declares")

    def tutor(self, name, start=START):
        tutor = Tutor(self, os.path.join(self.tmp, name, "Etta"), start)
        self.addCleanup(self.assertDeclared, tutor.home)
        return tutor

    def assertDeclared(self, home):
        """C346: at the end of every scenario, the folder holds no field that the record's
        declared shape (ettalib/shape.py) does not name, in its state or in any event, and
        no declared field of the wrong kind. A folder the engine does not open (one in an
        earlier data format) is not the engine's to answer for."""
        try:
            with open(os.path.join(home, "state.json"), encoding="utf-8") as handle:
                state = json.load(handle)
        except (OSError, ValueError):
            return
        if state.get("schema_version") != C.SCHEMA_VERSION:
            return
        self.assertEqual((shape.undeclared(state), shape.problems(state)), ([], []), home)
        for event in store.iter_events(home):
            self.assertEqual((shape.undeclared(event, shape.EVENT), shape.problems(event, shape.EVENT)), ([], []),
                             (home, event.get("seq"), event.get("type")))
        self.assertEqual(quiz_problems(home), [], home)     # the quiz files and events: ettalib/typed.py

    def begin(self, name, target=None, place=False):
        """init; placement skipped unless `place`."""
        tutor = self.tutor(name)
        profile_file = tutor.write({"name": "Learner " + name, "target": target} if target else {})
        tutor.call("init", "--goal-minutes", 30, "--days-per-week", 5, "--utc-offset", 0,
                   "--profile-file", profile_file)
        if not place:
            tutor.call("placement", "skip")
        return tutor

    def assertStanding(self, tutor):
        """What the status reports agrees with the engine's own view of every concept."""
        state = tutor.state()
        today = tutor.clock.date()
        status = tutor.call("status")
        for cid, row in state["concepts"].items():
            self.assertTrue(CUR.has(cid), cid)
            info = session.status(state, CUR, cid, today)
            if row.get("attempts"):
                self.assertNotEqual(info["status"], "locked", "a started concept never locks: " + cid)
        self.assertLess(len(json.dumps(status, ensure_ascii=False).encode("utf-8")), 6 * 1024)
        return status


class NewLearner(Scenario):
    """Six weeks of a learner who starts at the beginning."""

    def test_six_weeks(self):
        root = os.path.join(self.tmp, "Documents")
        os.makedirs(root)
        tutor = Tutor(self, os.path.join(root, "Etta"))

        # Day 0: nothing yet. `open` looks, finds nothing, and suggests a home.
        looked = tutor.call("open", "--root", root, home=False)
        self.assertEqual((looked["found"], looked["suggest_home"]), (0, tutor.home))
        tutor.call("init", "--goal-minutes", 30, "--days-per-week", 5, "--utc-offset", 0,
                   "--profile-file", tutor.write({"name": "Ada", "target": "trigonometry",
                                                  "interests": ["gardening"]}))
        os.environ["ETTA_HOME"] = tutor.home
        found = tutor.call("open", home=False)
        self.assertEqual((found["found"], found["home"], found["first_run"]), (1, tutor.home, True))
        os.environ.pop("ETTA_HOME")

        # Placement: every probe missed. Nothing is marked as known; the course starts at the top.
        probes = tutor.call("placement", "probes")["probes"]
        quiz = [mc("Placement " + probe["title"], concept_id=probe["id"]) for probe in probes]
        placed = tutor.sit(None, "placement", quiz, wrong=tuple("q%d" % n for n in range(1, len(quiz) + 1)))
        first = CUR.ids()[0]
        self.assertEqual((placed["seeded"], placed["start"]["id"]), (0, first))
        self.assertIn("0 of %d" % len(quiz), placed["say"])
        self.assertIn(title(first), placed["say"])
        self.assertEqual(tutor.state()["concepts"], {})

        # The first lesson and quiz: eight of ten, one transfer question missed.
        record = tutor.learn(first, wrong=("q3", "q10"))
        self.assertIs(record["passed"], True)
        self.assertEqual(record["mastery"]["status_after"], "in_progress")
        # 0.75 x 0.8 + 0.25 x 1/2 = 0.725: a pass, but under the gate.
        self.assertEqual(record["mastery"]["after"], 0.73)
        self.assertIs(record["gate"]["cleared"], False)
        self.assertEqual((record["retry"]["available"], record["retry"]["needs_transfer"]), (True, True))
        self.assertIn("8 of 10 right - a pass, but %s is not complete yet." % title(first), record["say"])
        self.assertIn("retry", record["say"])
        status = tutor.call("status")
        self.assertEqual(status["resume"]["id"], first)
        # A badge is named once, in the result that earned it, never again by the status.
        self.assertIn("first_step", [badge["id"] for badge in record["badges"]])
        self.assertNotIn("badges_new", status)

        # The retry, now: four questions, one of them a transfer question, all right.
        brief = tutor.call("brief", first, "--for", "retry")
        self.assertEqual((brief["plan"]["kind"], brief["plan"]["n_questions"]), ("retry", C.QUIZ_KINDS["retry"][0]))
        retried = tutor.sit(first, "retry", choice_quiz("Retry", C.QUIZ_KINDS["retry"][0], transfers=1))
        # All fourteen answers: 12 right, transfer 2 of 3, so mastery is 0.75 times 12/14 plus 0.25 times 2/3, about 0.81: complete.
        self.assertEqual((retried["mastery"]["after"], retried["mastery"]["status_after"]), (0.81, "completed"))
        self.assertIn("now complete", retried["say"])
        self.assertTrue(retried["unlocked"])
        # No daily limit on quizzes (the owner's decision): a third quiz the same day is
        # accepted, not refused. The learner changes their mind and it is discarded.
        # C325: the warning this quiz draws is accepted.
        again = tutor.call("quiz", "new", "--accept-warnings", first, "--kind", "retry",
                           "--file", tutor.write(choice_quiz("Again on day 0", C.QUIZ_KINDS["retry"][0])))
        self.assertEqual(again["kind"], "retry")
        tutor.call("quiz", "discard")
        self.assertStanding(tutor)

        # Days 1-29: whatever the plan says, two new concepts a day at most. On day 3 the first
        # new concept goes badly; the next day it comes back to be re-taught (a relearn).
        failed, mixed_days, relearned = None, [], None
        for n in range(1, 30):
            tutor.day(n)
            plan = tutor.call("session")
            if failed and relearned is None:
                item = next(item for item in plan["queue"] if item["id"] == failed)
                brief = tutor.call("brief", failed, "--for", "review")
                # 2 of 10, no transfer right: 0.75 x 0.2 = 0.15, under BAND_LOW.
                self.assertIs(brief["plan"]["relearn"], True)
                self.assertEqual(item["kind"], "relearn")
                self.assertIn("re-teach from the mistakes first", item["why"])
                relearned = n
            if plan.get("mixed_option"):
                mixed_days.append(n)
                self.assertGreaterEqual(len(plan["mixed_option"]["concepts"]), C.MIXED_MIN_DUE)
            fail = None
            if n == 3:
                fail = next(item["id"] for item in plan["queue"] if item["kind"] == "new")
            done = tutor.study(2, fail=fail, mixed=True)
            if fail:
                failed = fail
                self.assertIs(done[fail]["passed"], False)
                self.assertIn("under the 80% passing score", done[fail]["say"])
                self.assertEqual(done[fail]["mastery"]["status_after"], "in_progress")
            for cid, reply in done.items():
                if reply.get("quiz_kind") == "mixed" or "concepts" in reply:
                    self.assertIn("on the mixed review", reply["say"])
            if n % 7 == 0:
                self.assertStanding(tutor)
        self.assertIsNotNone(relearned, "the failed concept came back to be re-taught")
        self.assertEqual(relearned, 4)
        completed = [cid for cid, row in tutor.state()["concepts"].items()
                     if row.get("attempts") and session.status(tutor.state(), CUR, cid,
                                                               tutor.clock.date())["status"] == "completed"]
        self.assertGreaterEqual(len(completed), C.MILESTONE_MIN_COMPLETED)
        self.assertTrue(mixed_days, "reviews came due three at a time at least once")

        # Day 30: a month in, the milestone review.
        tutor.day(30)
        status = tutor.call("status")
        self.assertIs(status["milestone"]["due"], True)
        planned = tutor.call("quiz", "plan", "--kind", "milestone")
        chosen = [item["id"] for item in planned["concepts"]]
        self.assertLessEqual(len(chosen), C.MILESTONE_MAX_CONCEPTS)
        self.assertTrue(set(chosen) <= set(completed))
        quiz = sheet("Milestone", chosen, C.MILESTONE_QUESTIONS_PER_CONCEPT)
        held = tutor.sit(None, "milestone", quiz)
        self.assertIn("Everything held up", held["say"])
        self.assertIn({"amount": C.MILESTONE_XP, "reason": "milestone", "what": "Monthly milestone review"},
                      held["xp"])
        self.assertEqual(tutor.state()["milestones"], {"last": tutor.on(30), "count": 1})
        self.assertIn("milestone_1", [badge["id"] for badge in held["badges"]])
        tutor.fails("E_MILESTONE_NOT_DUE", "quiz", "plan", "--kind", "milestone")
        tutor.study(2, mixed=True)

        # Two weeks away. The plan is reviews only until the learner has caught up.
        tutor.day(44)
        plan = tutor.call("session")
        self.assertEqual(plan["days_away"], 14)
        self.assertGreater(plan["n_due_total"], 0)
        self.assertEqual((plan["mode"], plan["n_new"]), ("catch_up", 0))
        # Reviews only, except a lesson already begun, which keeps its place (SPEC-2 2.3).
        self.assertTrue(all(item["kind"] in REVIEW_KINDS + ("continue",) for item in plan["queue"]))
        status = tutor.call("status")
        self.assertEqual(status["gamification"]["streak"]["current"], 0)
        tutor.study(0, mixed=True)
        self.assertEqual(tutor.call("status")["gamification"]["streak"]["current"], 1)
        caught_up = tutor.call("session")
        self.assertEqual([item for item in caught_up["queue"] if item["kind"] in REVIEW_KINDS], [])
        self.assertNotEqual(caught_up["mode"], "catch_up")

        # Everything the log says, the snapshot says.
        self.assertIs(tutor.call("rebuild")["identical"], True)
        self.assertIs(tutor.call("doctor")["healthy"], True)
        self.carry_to_a_new_folder(tutor)

    def carry_to_a_new_folder(self, tutor):
        """Export, then import into a fresh folder: the learner continues there unchanged,
        and a quiz recorded before the move can still be read back and amended."""
        fresh = next(item["id"] for item in tutor.call("session")["queue"] if item["kind"] == "new")
        slipped = tutor.learn(fresh, wrong=("q3",))
        exported = tutor.call("export")
        bundle = os.path.join(tutor.home, exported["path"])
        laptop = Tutor(self, os.path.join(self.tmp, "Laptop", "Etta"), tutor.clock)
        laptop.call("init", "--goal-minutes", 15)
        self.assertIs(laptop.call("import", bundle)["applied"], False)
        self.assertIs(laptop.call("import", bundle, "--apply")["applied"], True)
        here, there = tutor.state(), laptop.state()
        for section in ("settings", "learner", "onboarding", "concepts", "xp", "streak", "projects"):
            self.assertEqual(there[section], here[section], section)
        laptop.clock = tutor.clock
        a, b = tutor.call("status"), laptop.call("status")
        for key in ("session", "standing", "next_review"):
            self.assertEqual(a.get(key), b.get(key), key)
        self.assertEqual(a["gamification"]["xp"], b["gamification"]["xp"])
        # Quiz records travel too: an old quiz can still be read back on the new folder.
        quiz_id = tutor.state()["concepts"][CUR.ids()[0]]["last_quiz"]
        self.assertEqual(laptop.call("quiz", "review", quiz_id)["quiz_id"], quiz_id)
        # ... and amended there: the answer key was wrong about q3.
        before = laptop.row(fresh)
        amended = laptop.call("quiz", "amend", slipped["quiz_id"],
                              "--file", laptop.write({"q3": {"verdict": "correct", "basis": "key_error"}}))
        self.assertEqual(amended["score"]["correct"], amended["score"]["total"])
        self.assertGreaterEqual(laptop.row(fresh)["mastery"], before["mastery"])
        self.assertEqual(laptop.row(fresh)["attempts"], before["attempts"], "an amend is not another quiz")
        self.assertIs(laptop.call("rebuild")["identical"], True)


class AboveAlgebra(Scenario):
    """A learner who already knows algebra and trigonometry tests out of both subjects."""

    def test_a_subject_placed_only_in_part_is_named_with_the_way_to_place_the_rest(self):
        # After a perfect test-out of mechanics the next lesson was the definition of a limit, and nothing
        # said that calculus had been placed only as far as mechanics needs it.
        tutor = self.begin("Engineer", target="astrophysics")
        passed = tutor.sit(CUR.capstone("classical_mechanics"), "testout", choice_quiz("M", 10, transfers=2))
        self.assertIs(passed["passed"], True)
        self.assertIn("Only the part of Single-Variable Calculus, Multivariable Calculus, Linear Algebra and "
                      "Differential Equations that this rests on is placed; a subject's own test-out places the "
                      "rest of it, whenever you like.", passed["say"])
        whole = tutor.sit(CUR.capstone("single_variable_calculus"), "testout", choice_quiz("C", 10, transfers=2))
        self.assertIs(whole["passed"], True)
        self.assertNotIn("only the part", whole["say"], "the subjects before it are placed whole")
        # Nor is a subject called partly placed for a topic whose question was missed: that one is named.
        other = self.begin("Slip", target="astrophysics")
        quiz = choice_quiz("S", 10, transfers=2)
        quiz[3] = dict(quiz[3], concept_id="alg_004")
        slipped = other.sit(CUR.capstone("single_variable_calculus"), "testout", quiz, ("q4",))
        self.assertIn("Answered wrong, so not placed: %s." % CUR.meta("alg_004")["title"], slipped["say"])
        self.assertNotIn("only the part", slipped["say"])
        # Thermodynamics itself is placed only in part, because the rest waits for quantum mechanics.
        heat = tutor.sit(CUR.capstone("thermodynamics"), "testout", choice_quiz("H", 10, transfers=2))
        self.assertIn(" wait for Quantum Mechanics: ", heat["say"])
        self.assertNotIn("Thermodynamics and Statistical Mechanics, only the part", heat["say"])

    def test_out_of_two_subjects(self):
        tutor = self.begin("Above", target="precalculus")
        for n, domain in enumerate(("algebra", "trigonometry")):
            capstone = CUR.capstone(domain)
            self.assertEqual(CUR.kind(capstone), "capstone")
            tutor.day(n + 1)
            if n:
                # Before the test-out the subject is closed: its first concept waits on algebra
                # only if algebra is not done, so it is open now.
                plan = tutor.call("session", "--domain", domain)
                self.assertNotIn("domain_blocked", plan)
            before = set(tutor.state()["concepts"])
            brief = tutor.call("brief", capstone, "--for", "testout")
            self.assertEqual(brief["plan"]["kind"], "testout")
            n_questions = C.QUIZ_KINDS["testout"][0]
            passed = tutor.sit(capstone, "testout", choice_quiz("T" + domain, n_questions, transfers=2), ("q4",))
            self.assertIs(passed["passed"], True)
            # SPEC-2 3.5: the whole subject and everything beneath it, except what was touched.
            reach = set(CUR.domain_concepts(domain))
            for cid in CUR.domain_concepts(domain):
                reach.update(CUR.ancestors(cid))
            credited = [cid for cid in reach if cid not in before and cid != capstone]
            self.assertEqual((passed["seeded"], passed["credited"]["n"]), (len(credited), len(credited)))
            # the say counts what was placed, subject by subject
            self.assertIn("%d concepts are now marked as placed (not yet verified by a quiz)" % len(credited),
                          passed["say"])
            by_domain = {}
            for cid in credited:
                by_domain[CUR.domain(cid)] = by_domain.get(CUR.domain(cid), 0) + 1
            self.assertEqual(passed["credited"]["by_domain"], by_domain)
            if len(by_domain) == 1:
                self.assertIn("all in %s." % subject_name(domain), passed["say"])
            else:
                for each, n in by_domain.items():
                    self.assertIn("%d in %s" % (n, subject_name(each)), passed["say"])
            self.assertEqual(passed["mastery"]["status_after"], "completed")
            self.assertTrue(set(CUR.domain_concepts(domain)) <= set(tutor.state()["concepts"]),
                            "a capstone's test-out vouches for the whole subject")
            statuses = session.statuses(tutor.state(), CUR, tutor.clock.date(), ids=CUR.domain_concepts(domain))
            self.assertEqual({info["status"] for info in statuses.values()}, {"completed"})
        status = tutor.call("status")
        by_subject = {entry["domain"]: entry for entry in status["standing"]["by_subject"]}
        self.assertEqual(by_subject["algebra"]["total"], len(CUR.domain_concepts("algebra")))
        self.assertEqual(by_subject["algebra"]["completed"], len(CUR.domain_concepts("algebra")))
        self.assertEqual(by_subject["algebra"]["placed"], len(CUR.domain_concepts("algebra")) - 1)
        # What comes next is in precalculus (or what it builds on), not algebra or trigonometry.
        plan = tutor.call("session")
        new = [item for item in plan["queue"] if item["kind"] == "new"]
        self.assertTrue(new)
        self.assertTrue(all(item["domain"] not in ("algebra", "trigonometry") for item in new))
        # Placed concepts are checked just in time, before what builds on them.
        for item in plan["queue"]:
            if item["kind"] == "check":
                self.assertIn(item["id"], CUR.prereqs(item["for"]))

        # A project the test-outs opened: a first draft, then a pass.
        listing = tutor.call("project", "list")
        open_projects = [item["id"] for item in listing["projects"] if item["status"] == "available"]
        self.assertTrue(open_projects)
        pid = open_projects[0]
        self.assertTrue(all(tutor.state()["concepts"].get(cid) for cid in CUR.projects()[pid]["req"]))
        tutor.call("project", "brief", pid)
        result = {"score": 55, "summary": "A first draft.", "strengths": ["clear set-up"],
                  "improvements": ["finish the algebra"], "next_steps": ["check units"],
                  "corrections": [{"where": "step 2", "wrong": "x = 3", "right": "x = -3"}]}
        draft = tutor.call("project", "record", pid, "--file", tutor.write(result))
        self.assertEqual((draft["passed"], draft["status"]), (False, "submitted"))
        final = tutor.call("project", "record", pid, "--file", tutor.write(dict(result, score=85)))
        self.assertIs(final["passed"], True)
        self.assertIn("first_project", [badge["id"] for badge in final.get("badges", [])])
        with open(os.path.join(tutor.home, final["feedback_path"]), encoding="utf-8") as handle:
            feedback = handle.read()
        self.assertIn("x = -3", feedback)
        self.assertIn("check units", feedback)
        self.assertEqual([entry["status"] for entry in tutor.state()["projects"][pid]["submissions"]],
                         ["pass", "revise"])
        badges = tutor.call("badges")
        earned = {badge["id"] for badge in badges["badges"] if badge["earned"]}
        self.assertIn("first_project", earned)
        self.assertIs(tutor.call("rebuild")["identical"], True)


class PlacedThenChecked(Scenario):
    """Every placement probe right, then the check of a placed prerequisite (SPEC-2 3.6)."""

    def test_the_check_comes_first_and_verifies_the_placed_concept(self):
        tutor = self.begin("Placed", place=True)
        probes = tutor.call("placement", "probes")["probes"]
        quiz = [mc("Placement " + probe["title"], concept_id=probe["id"]) for probe in probes]
        placed = tutor.sit(None, "placement", quiz)
        self.assertEqual(placed["correct"], len(quiz))
        start, check = placed["start"]["id"], placed["check"]
        placed_id = check["id"]
        self.assertEqual((check["kind"], check["for"]), ("check", start))
        self.assertIn(placed_id, CUR.prereqs(start))
        self.assertIn("check of %s" % title(placed_id), placed["say"])
        self.assertTrue(tutor.row(placed_id)["seeded"])

        # The plan: the check, then what builds on it, the check priced like a review.
        plan = tutor.call("session")
        queue = [(item["kind"], item["id"]) for item in plan["queue"]]
        checks = [item for item in plan["queue"] if item["kind"] == "check"]
        self.assertLessEqual(len(checks), C.CHECKS_PER_SESSION)
        self.assertEqual(queue.index(("check", placed_id)) + 1, queue.index(("new", start)))
        self.assertEqual(checks[0]["est_minutes"], C.REVIEW_MINUTES)

        # Placed concepts are counted as such until a quiz checks them.
        status = tutor.call("status")
        by_subject = {entry["domain"]: entry for entry in status["standing"]["by_subject"]}
        seeded = [cid for cid, row in tutor.state()["concepts"].items() if row.get("seeded")]
        self.assertEqual(sum(entry["placed"] for entry in by_subject.values()), len(seeded))
        tutor.call("dashboard")
        with open(os.path.join(tutor.home, "dashboard.html"), encoding="utf-8") as handle:
            self.assertIn("placed, not yet checked", handle.read())

        brief = tutor.call("brief", placed_id, "--for", "check", "--before", start)
        self.assertEqual(brief["plan"]["kind"], "check")
        self.assertEqual(brief["plan"]["for"]["id"], start)
        checked = tutor.check(placed_id)
        self.assertIs(checked["passed"], True)
        row = tutor.row(placed_id)
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(session.status(tutor.state(), CUR, placed_id, tutor.clock.date())["unverified"], False)
        after = tutor.call("status")
        by_subject_after = {entry["domain"]: entry for entry in after["standing"]["by_subject"]}
        self.assertEqual(sum(entry["placed"] for entry in by_subject_after.values()), len(seeded) - 1)
        # The check is done: the plan goes straight to what builds on it.
        plan = tutor.call("session")
        self.assertNotIn(("check", placed_id), [(item["kind"], item["id"]) for item in plan["queue"]])
        self.assertIn(start, [item["id"] for item in plan["queue"]])
        tutor.fails("E_NOT_PLACED", "quiz", "new", placed_id, "--kind", "check",
                    "--file", tutor.write(choice_quiz("Again", C.QUIZ_KINDS["check"][0])))
        self.assertIs(tutor.call("rebuild")["identical"], True)


class PlacementAfterSkipping(Scenario):

    def test_later_placement(self):
        tutor = self.begin("Later")
        self.assertIs(tutor.state()["onboarding"]["placement"]["skipped"], True)
        tutor.day(3)
        tutor.learn(CUR.ids()[0])
        probes = tutor.call("placement", "probes")["probes"]
        self.assertTrue(probes)
        quiz = [mc("Placement " + probe["title"], concept_id=probe["id"]) for probe in probes]
        placed = tutor.sit(None, "placement", quiz, wrong=("q%d" % len(quiz),))
        self.assertGreater(placed["seeded"], 0)
        record = tutor.state()["onboarding"]["placement"]
        self.assertEqual((record["skipped"], record["correct"], record["date"]), (False, len(quiz) - 1, tutor.today))
        # The concept already studied keeps its own record; placement only marks the untouched.
        row = tutor.row(CUR.ids()[0])
        self.assertEqual((row["attempts"], row["seeded"]), (1, False))
        start = placed["start"]["id"]
        self.assertIn(title(start), placed["say"])
        self.assertNotIn(start, tutor.state()["concepts"], "placement starts with something not yet known")
        tutor.fails("E_ALREADY_PLACED", "placement", "skip")
        self.assertStanding(tutor)


class PartOneRecord(Scenario):
    """A folder written by part 1 of the plugin, built by hand from SPEC.md section 2.

    C375: these two tests once had the learner continue in it. Part 1 wrote data format 1,
    and the engine now writes format 2 and reads nothing older: the folder is refused with one
    plain message and left exactly as it is, whichever profile it was kept on, and the
    learner starts a new record in a new folder."""

    def test_is_refused_and_left_as_it_is(self):
        self.refused("etta2")

    def test_a_part_one_record_kept_on_the_retired_profile_is_refused_the_same(self):
        self.refused("exact")

    def write_part_one_home(self, home, profile):
        first, second, third = CUR.ids()[:3]
        os.makedirs(os.path.join(home, "history", "2026-12"))
        state = {
            "schema_version": 1, "skill_version": "1.0.0", "curriculum": {"id": "astrolabe-421", "version": 3},
            "created_at": "2026-12-20T15:00:00Z", "updated_at": "2026-12-28T15:40:00Z", "seq": 0,
            "settings": {"engine_profile": profile, "daily_goal_minutes": 30, "new_concepts_per_session": 3,
                         "days_per_week": 4, "tz": None, "utc_offset_minutes": 0, "quiz_style": "sheet",
                         "math_style": "latex"},
            "learner": {"name": "Pat", "goal": "physics", "target": "trigonometry", "interests": [],
                        "notes": [{"date": "2026-12-20", "text": "likes worked examples"}]},
            "onboarding": {"complete": True, "placement": {"date": "2026-12-20", "correct": 0, "total": 0,
                                                           "passed": [], "rung": 0, "seeded": 0, "skipped": True}},
            "concepts": {
                first: {"mastery": 0.86, "ease": 2.5, "interval": 6, "due": "2027-01-03",
                        "last_correct": "2026-12-28", "last_attempt": "2026-12-28", "attempts": 2, "streak": 2,
                        "window": [1, 1, 1, 1, 1, 0, 1, 1, 3, 3, 1, 1, 1, 1, 3],
                        "mistakes": [{"date": "2026-12-21", "q": "A question", "a": "4", "correct": "5",
                                      "pattern": "off_by_one", "note": "counted the fence posts"}],
                        "awards": "lqm", "lesson_started": "2026-12-21", "lesson_done": "2026-12-21",
                        "explain": {"rungs": 2, "worked": "analogy"}, "review_xp_date": "2026-12-28",
                        "last_quiz": "q-20261228-153000-" + first},
                second: {"mastery": 0.5, "interval": 1, "due": "2026-12-29", "last_attempt": "2026-12-28",
                         "attempts": 1, "window": [1, 0, 1, 0, 1, 0, 1, 1, 0, 3], "awards": "lq",
                         "lesson_started": "2026-12-28", "lesson_done": "2026-12-28",
                         "last_quiz": "q-20261228-160000-" + second},
                third: {"lesson_started": "2026-12-28"},
            },
            "xp": {"total": 130, "modules": [], "domains": [], "projects": []},
            "streak": {"current": 2, "longest": 5, "last_active": "2026-12-28"},
            "activity": {"seconds": {"2026-12-28": 1620}, "last_event_at": "2026-12-28T15:40:00Z",
                         "last_event_kind": "quiz_record"},
            "projects": {},
        }
        state["checksum"] = store.checksum(state)
        with open(os.path.join(home, "state.json"), "w", encoding="utf-8") as handle:
            json.dump(state, handle, indent=2, sort_keys=True)
        marker = {"app": "Etta", "kind": "learner-home", "schema_version": 1,
                  "curriculum": {"id": "astrolabe-421", "version": 3}, "created_at": "2026-12-20T15:00:00Z"}
        with open(os.path.join(home, C.MARKER_FILE), "w", encoding="utf-8") as handle:
            json.dump(marker, handle)
        # One event that carries the whole state, as part 1 wrote after a rebuild or an import.
        patch = {key: value for key, value in state.items() if key not in ("checksum", "seq", "updated_at")}
        event = {"seq": 0, "at": "2026-12-28T15:40:00Z", "date": "2026-12-28", "type": "init",
                 "payload": {}, "patch": patch, "full": True}
        with open(os.path.join(home, "history", "2026-12", "2026-12-28.jsonl"), "w", encoding="utf-8") as handle:
            handle.write(json.dumps(event) + "\n")
        return state

    def refused(self, profile):
        """`profile` is the retired engine_profile setting a part 1 record carries."""
        tutor = self.tutor("PartOne-" + profile)
        self.write_part_one_home(tutor.home, profile)
        first = CUR.ids()[0]
        before = files_of(tutor.home)
        tutor.day(1)

        opened = tutor.fails("E_OLDER_SCHEMA", "open")
        self.assertIn("data format 1", opened["message"])
        self.assertIn("earlier version of Etta", opened["say"])
        self.assertIn("keep it exactly as it is", opened["say"])
        self.assertIn("new record in a new folder", opened["say"])
        found = tutor.fails("E_OLDER_SCHEMA", "open", "--root", os.path.dirname(tutor.home), home=False)
        self.assertEqual(found["say"], opened["say"])
        for command in (("status",), ("session",), ("brief", first, "--for", "review"), ("lesson", "start", first),
                        ("placement", "skip"), ("set", "daily_goal_minutes", 45), ("rebuild", "--apply"),
                        ("export",), ("init",)):
            self.assertEqual(tutor.fails("E_OLDER_SCHEMA", *command)["say"], opened["say"], command)
        doctor = tutor.call("doctor")
        self.assertIs(doctor["healthy"], False)
        self.assertTrue(doctor["home"]["state"].startswith("E_OLDER_SCHEMA: "), doctor["home"])
        self.assertEqual(files_of(tutor.home), before, "a refusal changed the folder")

        # The way on: a new record in a new folder; the old folder stays beside it.
        fresh = self.begin("PartOne-new-" + profile)
        self.assertEqual(fresh.state()["schema_version"], C.SCHEMA_VERSION)
        done = fresh.learn(fresh.call("session")["queue"][0]["id"])
        self.assertIn(done["mastery"]["status_after"], ("completed", "in_progress"))
        self.assertIs(fresh.call("doctor")["healthy"], True)
        self.assertEqual(files_of(tutor.home), before)


def files_of(home):
    """{relative path: (bytes, modification time)} of every file in a folder."""
    files = {}
    for folder, _dirs, names in os.walk(home):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as handle:
                files[os.path.relpath(path, home).replace(os.sep, "/")] = (handle.read(), os.stat(path).st_mtime_ns)
    return files


class CurriculumUpgrade(Scenario):
    """The curriculum gains concepts and prerequisites while a learner is part-way through."""

    def grown_curriculum(self, studied, started, untouched, begun):
        """A copy of the shipped data with two new concepts: one new prerequisite of a concept
        the learner has studied, of one they have quizzed but not yet held and of one whose
        lesson they have only begun; and one more of a concept they have not touched."""
        data = os.path.join(self.tmp, "data")
        shutil.copytree(_paths.DATA_DIR, data)
        folder = os.path.join(data, "curriculum")
        with open(os.path.join(folder, "index.json"), encoding="utf-8") as handle:
            index = json.load(handle)
        domain = index["concepts"][studied]["d"]
        module = index["concepts"][studied]["mod"]
        with open(os.path.join(folder, domain + ".json"), encoding="utf-8") as handle:
            subject = json.load(handle)
        new_ids = ["%s_upgrade_%d" % (domain[:3], n) for n in (1, 2)]
        concepts = {}
        for cid, entry in index["concepts"].items():
            if cid == studied:
                for new in new_ids:
                    concepts[new] = {"d": domain, "mod": module, "t": "Upgrade concept " + new[-1], "tier": 1,
                                     "pre": []}
            entry = dict(entry)
            if cid in (studied, started, begun):
                entry["pre"] = list(entry["pre"]) + [new_ids[0]]
            if cid == untouched:
                entry["pre"] = list(entry["pre"]) + [new_ids[1]]
            concepts[cid] = entry
        index["concepts"] = concepts
        for module_record in subject["modules"]:
            records = []
            for record in module_record.get("concepts", []):
                if record["id"] == studied:
                    for new in new_ids:
                        records.append({"id": new, "title": "Upgrade concept " + new[-1], "prerequisites": [],
                                        "learning_objectives": ["State the new idea"],
                                        "error_patterns": ["confuses_the_new_idea"], "difficulty_tier": 1})
                record = dict(record)
                if record["id"] in (studied, started, untouched, begun):
                    record["prerequisites"] = concepts[record["id"]]["pre"]
                records.append(record)
            module_record["concepts"] = records
        with open(os.path.join(folder, "index.json"), "w", encoding="utf-8") as handle:
            json.dump(index, handle)
        with open(os.path.join(folder, domain + ".json"), "w", encoding="utf-8") as handle:
            json.dump(subject, handle)
        return folder, new_ids

    def test_upgrade(self):
        # Started means any recorded activity (SPEC-2 2.3): one concept completed, one quizzed
        # and not yet held, one whose lesson is only begun, one not touched (locked behind the second).
        tutor = self.begin("Upgrade")
        studied = CUR.ids()[0]
        singles = [cid for cid in CUR.dependents(studied) if CUR.prereqs(cid) == [studied]]
        started, untouched = next((cid, did) for cid in singles for did in CUR.dependents(cid)
                                  if CUR.prereqs(did) == [cid])
        begun = next(cid for cid in singles if cid != started)
        tutor.learn(studied)
        self.assertIs(tutor.learn(started, wrong=("q1", "q2", "q3", "q4", "q5", "q9"))["passed"], False)
        tutor.call("lesson", "start", begun)
        tutor.day(1)
        self.assertIn(untouched, CUR.dependents(started))
        before = tutor.state()
        statuses_before = session.statuses(before, CUR, tutor.clock.date())
        self.assertEqual([statuses_before[cid]["status"] for cid in (studied, started, begun, untouched)],
                         ["completed", "in_progress", "in_progress", "locked"])

        folder, new_ids = self.grown_curriculum(studied, started, untouched, begun)
        grown = curriculum.Curriculum(folder)
        self.assertEqual(len(grown.ids()), len(CUR.ids()) + 2)
        # Ship it: a new release of the skill reads the grown data. The learner's record says
        # it was written against the previous release.
        saved = curriculum._default
        curriculum._default = grown
        self.addCleanup(setattr, curriculum, "_default", saved)
        path = os.path.join(tutor.home, "state.json")
        with open(path, encoding="utf-8") as handle:
            raw = json.load(handle)
        raw["curriculum"] = {"id": C.CURRICULUM_ID, "version": C.CURRICULUM_VERSION - 1}
        raw.pop("checksum")
        raw["checksum"] = store.checksum(raw)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(raw, handle)

        status = tutor.call("status")
        state = tutor.state()
        self.assertEqual(set(state["concepts"]), set(before["concepts"]), "no row lost")
        for cid, row in before["concepts"].items():
            self.assertEqual(state["concepts"][cid], row, cid)
        after = {cid: info["status"] for cid, info in session.statuses(state, grown, tutor.clock.date()).items()}
        self.assertEqual([after[cid] for cid in (studied, started, begun, new_ids[0], new_ids[1], untouched)],
                         ["completed", "in_progress", "in_progress", "available", "available", "locked"],
                         "started work never locks, a begun lesson included; what is new is open; "
                         "untouched work waits")
        self.assertEqual(status["standing"]["total"], len(grown.ids()))
        self.assertTrue(all(cid in state["concepts"] or after[cid] != "in_progress" for cid in grown.ids()))

        # The next committing command records the upgrade once, and the learner continues:
        # the relearn of the concept not yet held, then what the new curriculum added.
        plan = tutor.call("session")
        self.assertTrue(session.status(tutor.state(), grown, started, tutor.clock.date())["review_due"])
        self.assertIn(started, [item["id"] for item in plan["queue"] if item["kind"] in REVIEW_KINDS])
        # The begun lesson keeps its place in the plan, even though it rests on something new.
        self.assertIn((begun, "continue"), [(item["id"], item["kind"]) for item in plan["queue"]])
        tutor.call("brief", begun, "--for", "lesson")
        tutor.review(started)
        events = []
        for base, _, names in os.walk(os.path.join(tutor.home, "history")):
            for name in names:
                with open(os.path.join(base, name), encoding="utf-8") as handle:
                    events += [json.loads(line) for line in handle]
        upgrades = [event for event in events if event["type"] == "curriculum_upgrade"]
        self.assertEqual(len(upgrades), 1)
        self.assertEqual(tutor.state()["curriculum"], {"id": C.CURRICULUM_ID, "version": C.CURRICULUM_VERSION})
        done = tutor.learn(new_ids[0])
        self.assertEqual(done["mastery"]["status_after"], "completed")
        self.assertIn("Upgrade concept 1", done["say"])
        self.assertEqual(tutor.learn(begun)["mastery"]["status_after"], "completed")
        outline = tutor.call("outline", CUR.domain(studied), "--module", CUR.meta(studied)["module"])
        shown = [row["id"] for module in outline["modules"] for row in module["concepts"]]
        self.assertLess(shown.index(new_ids[0]), shown.index(studied))
        self.assertIs(tutor.call("rebuild")["identical"], True)
        self.assertNotIn("unknown_concepts", tutor.call("doctor")["home"])


class FromThePreviousContent(Scenario):
    """A record kept against the previous, 461-concept content. Since then concepts have
    gained prerequisites (graphing quadratics now builds on transformations of functions,
    rationalizing denominators on special products). Built by hand, the way that content's
    engine wrote it; the ids are the older app's, which never change subject or meaning."""

    def write_home(self, home):
        os.makedirs(os.path.join(home, "history", "2026-12"))
        quizzed = {"ease": 2.5, "interval": 6, "due": "2027-01-06", "last_correct": "2026-12-30",
                   "last_attempt": "2026-12-30", "attempts": 1, "streak": 1, "awards": "lq",
                   "lesson_started": "2026-12-30", "lesson_done": "2026-12-30",
                   "window": [1, 1, 1, 1, 1, 1, 1, 1, 3, 3], "mastery": 1.0,
                   "recent": [{"date": "2026-12-30", "kind": "standard", "percent": 100}]}
        concepts = {
            "alg_043": dict(quizzed, last_quiz="q-20261230-150000-alg_043"),
            "alg_044": dict(quizzed, last_quiz="q-20261230-153000-alg_044"),
            # quizzed, not yet held
            "alg_045": dict(quizzed, mastery=0.4, interval=1, due="2026-12-31", streak=0, last_correct=None,
                            window=[1, 0, 1, 0, 1, 0, 0, 1, 2, 2], last_quiz="q-20261230-160000-alg_045",
                            recent=[{"date": "2026-12-30", "kind": "standard", "percent": 50}]),
            "alg_048": dict(quizzed, last_quiz="q-20261230-163000-alg_048"),
            "alg_049": dict(quizzed, last_quiz="q-20261230-170000-alg_049"),
            # a lesson begun, no quiz yet
            "alg_050": {"lesson_started": "2026-12-30"},
        }
        for cid in concepts:
            concepts[cid] = {key: value for key, value in concepts[cid].items() if value is not None}
        state = store.new_state({"daily_goal_minutes": 30}, {"name": "Lee"}, START - timedelta(days=10))
        state["onboarding"] = {"complete": True, "placement": {"date": "2026-12-25", "correct": 0, "total": 0,
                                                               "passed": [], "rung": 0, "seeded": 0,
                                                               "skipped": True}}
        state["concepts"] = concepts
        # The 461-concept content was stamped with the same curriculum version as the content
        # that followed it (it was never released; C314 has the rule that now prevents this), so
        # the record is stamped one release earlier to make the change visible.
        state["curriculum"] = {"id": C.CURRICULUM_ID, "version": C.CURRICULUM_VERSION - 1}
        state["seq"] = 0
        state["updated_at"] = "2026-12-30T17:30:00Z"
        state.pop("checksum", None)
        state["checksum"] = store.checksum(state)
        with open(os.path.join(home, "state.json"), "w", encoding="utf-8") as handle:
            json.dump(state, handle)
        marker = {"app": "Etta", "kind": "learner-home", "schema_version": C.SCHEMA_VERSION,
                  "curriculum": state["curriculum"], "created_at": state["created_at"]}
        with open(os.path.join(home, C.MARKER_FILE), "w", encoding="utf-8") as handle:
            json.dump(marker, handle)
        patch = {key: value for key, value in state.items() if key not in ("checksum", "seq", "updated_at")}
        event = {"seq": 0, "at": "2026-12-30T17:30:00Z", "date": "2026-12-30", "type": "init",
                 "payload": {}, "patch": patch, "full": True}
        with open(os.path.join(home, "history", "2026-12", "2026-12-30.jsonl"), "w", encoding="utf-8") as handle:
            handle.write(json.dumps(event) + "\n")
        return state

    def test_nothing_started_locks_no_row_is_lost_and_the_upgrade_is_recorded(self):
        tutor = self.tutor("Previous")
        old = self.write_home(tutor.home)
        today = tutor.clock.date()
        state = tutor.state()
        # The new content gave some of these concepts prerequisites the learner has not met.
        unmet = [cid for cid in old["concepts"]
                 if any(not session.held(state, CUR, pid, today) for pid in CUR.prereqs(cid))]
        self.assertIn("alg_050", unmet)
        self.assertTrue(set(unmet) - {"alg_050"}, "a quizzed concept gained an unmet prerequisite too")
        for cid in old["concepts"]:
            info = session.status(state, CUR, cid, today)
            self.assertNotEqual(info["status"], "locked", cid)

        opened = tutor.call("open")
        self.assertEqual(opened["curriculum_upgrade"]["from"], old["curriculum"])
        self.assertEqual(opened["curriculum_upgrade"]["concepts_kept"], len(old["concepts"]))
        state = tutor.state()
        self.assertEqual(state["concepts"], old["concepts"], "no row lost or changed")
        status = tutor.call("status")
        self.assertEqual(status["standing"]["total"], len(CUR.ids()))
        plan = status["session"]
        kinds = {item["id"]: item["kind"] for item in plan["queue"]}
        self.assertEqual(kinds.get("alg_045"), "review", "the concept not yet held comes back")
        self.assertEqual(kinds.get("alg_050"), "continue", "the begun lesson keeps its place")
        tutor.review("alg_045")
        self.assertEqual(tutor.learn("alg_050")["mastery"]["status_after"], "completed")
        events = []
        for base, _, names in os.walk(os.path.join(tutor.home, "history")):
            for name in names:
                with open(os.path.join(base, name), encoding="utf-8") as handle:
                    events += [json.loads(line) for line in handle]
        self.assertEqual(len([event for event in events if event["type"] == "curriculum_upgrade"]), 1)
        self.assertIs(tutor.call("rebuild")["identical"], True)
        self.assertNotIn("unknown_concepts", tutor.call("doctor")["home"])


if __name__ == "__main__":
    unittest.main()
