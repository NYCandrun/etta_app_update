"""Etta is in American English, not British English: everything written down, everything the
engine says while it runs, and the standing instruction that makes the tutor write that way.

Four things are checked:

  1. No file of the plugin, the tools, the tests or the design documents holds British
     spelling, British wording or a day-first date ("21 December").
  2. The engine, run the way the tutor runs it through a learner's first day, prints and
     writes nothing British: every reply, every refusal and every file in the learner's folder.
  3. Every date the engine puts into words is month first ("Tuesday, January 5").
  4. The skill and both helper agents tell the tutor, with no exception, to write American
     English. Lessons, quiz questions and feedback are written fresh by the tutor, so this
     fixed instruction is what holds them to it.

What counts as British is defined once, in the engine (ettalib/american.py). The engine also
refuses a quiz the tutor wrote with British wording in it, which is checked here too.
"""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from datetime import date

import _paths

sys.path.insert(0, _paths.TOOLS_DIR)
import american_english  # noqa: E402

import test_cli  # noqa: E402
from test_cli import at  # noqa: E402
from test_quizflow_support import answers_for, mc, standard_quiz  # noqa: E402
from ettalib import brief, dashboard, quizflow, quizschema, session, synccmds, syncjoin, syncload, transfer  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_MD = os.path.join(_paths.SKILL_DIR, "SKILL.md")
AGENTS_DIR = os.path.join(_paths.PLUGIN_DIR, "agents")
MARKETPLACE = os.path.join(os.path.dirname(os.path.dirname(_paths.PLUGIN_DIR)), ".claude-plugin", "marketplace.json")


def british(text):
    """What the checker finds in `text`, as plain strings."""
    return ["line %d: %s -> %s" % problem for problem in american_english.problems_in(text)]


class TheCheckerTest(unittest.TestCase):
    """The checker must catch British English and leave American English alone, or the
    other tests here would prove nothing."""

    def test_british_spelling_is_caught(self):
        for word in ("colour", "centre", "judgement", "behaviour", "normalise", "recognised", "labelled",
                     "learnt", "towards", "practise", "analyse", "grey", "metres", "defence", "modelling",
                     "organisation", "favourite", "neighbouring", "travelled", "enrol", "maths", "whilst"):
            with self.subTest(word=word):
                self.assertTrue(british("Here is the word %s in a sentence." % word), word)

    def test_british_spelling_is_caught_inside_names(self):
        for name in ("E_BAD_JUDGEMENT", "judgements_for", "apply_judgement", "NormaliseTests", "bg_colour"):
            with self.subTest(name=name):
                self.assertTrue(british("x = %s(1)" % name), name)

    def test_british_wording_is_caught(self):
        for phrase in ("The pass mark is 80%.", "You earned part marks on question 3.",
                       "Show your working.", "Put it in round brackets.", "Is this for your GCSE?",
                       "Is this for your A-levels?", "Half marks on question 10.",
                       "I'll match my working to it.", "Simplify the surd.",
                       "How quizzes are marked", "I mark a written answer against a rubric."):
            with self.subTest(phrase=phrase):
                self.assertTrue(british(phrase), phrase)

    def test_day_first_dates_are_caught(self):
        for text in ("back on 21 December", "Tuesday 5 January 2027", "the 3rd of March", "since 12 Dec"):
            with self.subTest(text=text):
                self.assertTrue(british(text), text)

    def test_american_english_passes(self):
        text = ("The color at the center is gray. Your judgment was recognized and the answer normalized. "
                "We learned to factor, practiced the factorization and analyzed the behavior of the model. "
                "The passing score is 80%. You earned partial credit; show your work in parentheses. "
                "Back on Tuesday, January 5, 2027, or December 21. From December 10 to 12. Math is fun. "
                "The analyses agree, the organism is optimistic, and the cancellation of terms is exercise 3. "
                "Otherwise, advise the enrolled student to fulfill the promise and raise the question.")
        self.assertEqual(british(text), [])

    def test_correct_mathematics_and_physics_is_never_called_british(self):
        """The engine refuses a quiz on these rules without reading the sentence, so a rule that
        fires on correct American mathematics or physics would make the tutor change the subject
        matter. Each of these was once refused."""
        for sentence in (
                "Why are the endpoints of a closed interval written in brackets?",
                "An ordered pair is written in parentheses; a matrix is often written in brackets.",
                "A level curve of f(x, y) is a set where f is constant.",
                "A level surface of the potential is called an equipotential.",
                "Trace the working fluid: see the working fluid enter the turbine.",
                "Compare the engine with the working substance of a Carnot cycle.",
                "The car comes to a full stop after 40 m.",
                "The ball moves straight away from the wall.",
                "Find the charge carried on each plate.",
                "Show that cos(x+y) = cosx cosy - sinx siny.",
                "NGC stands for New General Catalogue.",
                "The Trapezium cluster lies in the Orion Nebula.",
                "In American usage a trapezium has no parallel sides.",
                "On the autumn equinox the Sun crosses the celestial equator.",
                "A train timetable gives departure times.",
                "Convert furlongs per fortnight to meters per second.",
                "You will use this in future lessons.",
                "Analysis paralysis is common here.",
                "The force looks different to an observer on the train.",
                "Use a dot to mark the point, then draw a line to mark it clearly.",
                "During the holidays the pendulum clock ran slow.",
                "Shall I differentiate first, or substitute?",
                "The organist plays a note of 440 Hz.",
                "The sixth form of the equation is the easiest to integrate.",
                "The point is marked P on the diagram, and the work is marked W.",
        ):
            with self.subTest(sentence=sentence):
                self.assertEqual(british(sentence), [])

    def test_names_that_only_look_british_pass(self):
        self.assertEqual(british('<svg aria-labelledby="t"> \\mathsf{x} the Ising model'), [])


class NoBritishEnglishInTheFilesTest(unittest.TestCase):

    def check(self, *roots):
        for root in roots:
            self.assertTrue(os.path.exists(root), root)
        report = american_english.scan(roots)
        self.assertEqual(report, [], "British English found:\n" + "\n".join(report[:60]))

    def test_the_plugin(self):
        """The skill, its references, the engine, the curriculum, the commands and the agents:
        everything a learner's copy of Etta holds."""
        self.check(_paths.PLUGIN_DIR)
        self.assertGreater(len(american_english.text_files(_paths.PLUGIN_DIR)), 60)

    def test_the_curriculum_sources_and_the_tools(self):
        self.check(_paths.TOOLS_DIR)

    def test_the_tests(self):
        self.check(TESTS_DIR)

    def test_the_design_documents_and_the_marketplace_file(self):
        self.check(_paths.DESIGN_DIR, MARKETPLACE)

    def test_file_and_folder_names_are_checked_too(self):
        """A name is read like any other text, so a British word in one counts."""
        folder = tempfile.mkdtemp(prefix="etta-names-")
        self.addCleanup(shutil.rmtree, folder, True)
        os.makedirs(os.path.join(folder, "colour-notes"))
        for name in ("judgements.json", "plain.md", os.path.join("colour-notes", "picture.png")):
            with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                handle.write("{}")
        report = american_english.scan([folder])
        self.assertEqual(len(report), 2, report)
        self.assertTrue(any("judgements.json: name: judgements -> judgments" in line for line in report), report)
        self.assertTrue(any("colour-notes: name: colour -> color" in line for line in report), report)
        self.assertGreater(len(american_english.names_under(_paths.PLUGIN_DIR)), 80)


class TheTutorIsToldTest(unittest.TestCase):
    """The tutor writes every lesson and quiz itself, so no test can read them ahead of time.
    What can be fixed is the instruction, and it must be unconditional."""

    def read(self, path):
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def test_the_skill_says_always(self):
        text = self.read(SKILL_MD)
        voice = text[text.index("## Voice"):text.index("## When things go wrong")]
        rule = [paragraph for paragraph in voice.split("\n\n") if "American English" in paragraph]
        self.assertEqual(len(rule), 1, "one rule on American English in the Voice section")
        rule = rule[0]
        self.assertTrue(rule.startswith("Always write in American English yourself"), rule)
        for part in ("spelling", "terms", "dates"):
            self.assertIn(part, rule)
        for escape in ("unless", "except", "preference"):
            self.assertNotIn(escape, rule, "the rule has no exception for the tutor's own writing")
        # The learner's own writing is left alone: British English from them is fine.
        for part in ("A learner may write in British English, and that is fine", "do not correct it",
                     "count it as a mistake", "quote their words as they wrote them"):
            self.assertIn(part, rule)

    def test_both_helper_agents_are_told(self):
        names = sorted(name for name in os.listdir(AGENTS_DIR) if name.endswith(".md"))
        self.assertEqual(names, ["answer-checker.md", "project-reviewer.md"])
        for name in names:
            with self.subTest(agent=name):
                self.assertIn("Always write in American English", self.read(os.path.join(AGENTS_DIR, name)))

    def test_the_skill_describes_itself_in_american_english(self):
        head = self.read(SKILL_MD).split("---")[1]
        self.assertIn("math and physics tutor", head)
        self.assertEqual(british(head), [])
        with open(os.path.join(_paths.PLUGIN_DIR, ".claude-plugin", "plugin.json"), encoding="utf-8") as handle:
            self.assertEqual(british(json.dumps(json.load(handle), ensure_ascii=False)), [])


class QuizzesAreHeldToItTest(unittest.TestCase):
    """A quiz is the tutor's own writing, and it reaches the learner only through the engine,
    so here American English is enforced and not only asked for."""

    def refused(self, quiz):
        with self.assertRaises(EttaError) as caught:
            quizschema.validate(quiz, "standard")
        self.assertEqual(caught.exception.code, "E_BAD_QUIZ")
        return caught.exception.message

    def test_an_american_quiz_is_accepted(self):
        questions, _warnings = quizschema.validate(standard_quiz("American"), "standard")
        self.assertEqual(len(questions), 10)

    def test_british_wording_anywhere_a_learner_reads_is_refused(self):
        for field, text, written, use in (
                ("prompt", "What colour is the sky? (set 1)", "colour", "color"),
                ("explanation", "Factorise the left side first.", "Factorise", "Factorize"),
                ("prompt", "Find the centre of the circle. (set 2)", "centre", "center"),
                ("prompt", "The pass mark is 80%. Is 7 of 10 a pass? (set 3)", "pass mark", "passing score"),
                ("prompt", "A train leaves on 21 December. When does it arrive? (set 4)", "21 December", "December 21")):
            with self.subTest(field=field, text=text):
                quiz = standard_quiz("British")
                quiz[0] = dict(quiz[0], **{field: text})
                said = self.refused(quiz)
                self.assertIn("q1: is not in American English; use: ", said)
                self.assertIn(use, said)
                self.assertNotIn(written, said, "the reply gives the American form and does not repeat the other")
                self.assertEqual(british(said), [], "the engine's own reply stays American")

    def test_a_british_option_is_refused(self):
        quiz = standard_quiz("Options")
        index = next(i for i, question in enumerate(quiz) if question.get("options"))
        options = [dict(option) for option in quiz[index]["options"]]
        options[-1]["text"] = "the grey one"
        quiz[index] = dict(quiz[index], options=options)
        said = self.refused(quiz)
        self.assertIn("gray", said)
        self.assertNotIn("grey", said)

    def test_an_accepted_answer_may_be_british(self):
        """A learner who types "colour" for a blank is still right, so accepted answers are not checked."""
        quiz = standard_quiz("Blanks")
        index = next(i for i, question in enumerate(quiz) if question.get("type") == "fill_in_blank")
        quiz[index] = dict(quiz[index], blanks=list(quiz[index]["blanks"]) + ["colour"])
        questions, _warnings = quizschema.validate(quiz, "standard")
        self.assertEqual(len(questions), 10)


class DatesInWordsTest(unittest.TestCase):
    """Each place the engine turns a date into words, called directly."""

    DAY = date(2027, 1, 5)          # a Tuesday

    def test_every_date_is_month_first(self):
        today = date(2026, 12, 21)
        written = {
            "brief, with the weekday": (brief._day("2027-01-05"), "Tuesday, January 5"),
            "brief, without": (brief._day("2027-01-05", weekday=False), "January 5"),
            "quiz results": (quizflow._when(self.DAY, today), "on Tuesday, January 5"),
            "quiz results, far off": (quizflow._when(date(2028, 1, 25), today), "on Tuesday, January 25, 2028"),
            "the plan": (session._day_text(date(2026, 12, 19), today), "Saturday, December 19"),
            "the plan, another year": (session._day_text(date(2025, 12, 27), today), "Saturday, December 27, 2025"),
            "dashboard, long": (dashboard._long_date(self.DAY), "January 5, 2027"),
            "dashboard, short": (dashboard._short_date("2027-01-05"), "Jan 5"),
            "dashboard, short with year": (dashboard._short_date("2027-01-05", True), "Jan 5, 2027"),
            "dashboard, a day's label": (dashboard._day_label("2027-01-05", 3), "Tue, Jan 5"),
            "shared record, this year": (synccmds._day_words(self.DAY, 2027), "January 5"),
            "shared record, another year": (synccmds._day_words(self.DAY, 2026), "January 5, 2027"),
            "joining a record": (syncjoin._day(self.DAY, True), "January 5, 2027"),
            "loading a record": (syncload._date_words("2026-12-14"), "December 14, 2026"),
            "an export": (transfer.describe_key("quiz-2026-12-3"), "the quiz records of December 15 to 21, 2026"),
        }
        for where, (got, expected) in written.items():
            with self.subTest(where=where):
                self.assertEqual(got, expected)
                self.assertEqual(british(got), [])


class TheEngineRunsInAmericanEnglishTest(test_cli.CliCase):
    """A learner's first day, run through the real command line. Every reply the engine
    prints and every file it writes is read for British English."""

    def setUp(self):
        super().setUp()
        self.said = []

    def etta(self, *args, **kwargs):
        reply = super().etta(*args, **kwargs)
        self.said.append((" ".join(str(arg) for arg in args), json.dumps(reply, ensure_ascii=False, indent=0)))
        return reply

    def refused(self, *args, **kwargs):
        return self.etta(*args, code=kwargs.pop("code", 3), **kwargs)

    def first_day(self):
        self.etta("open", "--root", self.root, home=False)
        profile = self.write("profile.json", {"name": "Sam", "goal": "physics", "target": "astrophysics",
                                              "interests": ["cycling"]})
        self.etta("init", "--goal-minutes", "30", "--utc-offset", "0", "--profile-file", profile)
        probes = self.etta("placement", "probes")["probes"]
        quiz = [dict(mc("Probe: " + probe["title"]), concept_id=probe["id"]) for probe in probes]
        self.etta("quiz", "new", "--kind", "placement", "--file", self.write("placement.json", quiz), now=at(1))
        self.etta("status", now=at(2))
        answers = answers_for(quiz, wrong=("q3", "q4", "q5", "q6"))
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers), now=at(9))
        placed = self.etta("quiz", "record", now=at(11))
        start = placed["start"]["id"]

        self.etta("session", now=at(12))
        self.etta("status", now=at(12))
        self.etta("brief", start, "--for", "lesson", now=at(13))
        self.etta("lesson", "start", start, now=at(14))
        notes = self.write("notes.md", "## Key idea\n\nWork inside the parentheses first.\n\n$3(x-2) = 3x - 6$\n")
        self.etta("lesson", "done", start, "--rungs", "2", "--worked", "analogy", "--notes-file", notes, now=at(30))
        self.etta("note", "--file", self.write("note.json", {"text": "Cycling examples land well."}), now=at(31))
        self.etta("brief", start, "--for", "quiz", now=at(32))

        quiz = standard_quiz("Day one")
        self.etta("quiz", "new", start, "--kind", "standard", "--file", self.write("quiz.json", quiz), now=at(33))
        self.etta("quiz", "status", now=at(34))
        self.etta("quiz", "submit", "--file", self.write("answers.json", answers_for(quiz, ("q3", "q10"))), now=at(50))
        judgments = {"judgments": {"q8": {"score": 0.5, "feedback": "Half of the reasoning is there."},
                                   "q10": {"error_pattern": "misapplies_in_context", "note": "used the wrong unit"}},
                     "felt": "ok"}
        result = self.etta("quiz", "record", "--file", self.write("judgments.json", judgments), now=at(55))
        self.etta("quiz", "review", result["quiz_id"], now=at(56))
        changes = self.write("changes.json", {"q10": {"verdict": "correct", "basis": "key_error"}})
        self.etta("quiz", "amend", result["quiz_id"], "--file", changes, now=at(57))

        self.etta("progress", now=at(58))
        self.etta("dashboard", now=at(59))
        self.etta("status", now=at(60))
        for purpose in ("lesson", "quiz", "review", "retry", "explain", "testout", "check"):
            self.etta("brief", start, "--for", purpose, now=at(61))
        self.etta("forecast", "--days", "7", now=at(62))
        self.etta("outline", "algebra", now=at(62))
        self.etta("rebuild", now=at(63))
        self.etta("doctor", now=at(64))
        # A later day: reviews are due and dates are put into words.
        self.etta("status", now="2026-12-29T15:00:00Z")
        self.etta("session", now="2026-12-29T15:00:00Z")
        return start

    def refusals(self, start):
        for arguments in (("init", "--goal-minutes", "30"), ("brief", "alg_999", "--for", "lesson"),
                          ("brief", start, "--for", "fun"), ("outline", "alchemy"),
                          ("quiz", "review", "q-20200101-000000-alg_001"), ("quiz", "discard"),
                          ("project", "brief", "alg_proj_99"), ("placement", "skip"),
                          ("note", "--file", self.write("empty.json", {"text": "  "}))):
            reply = self.fails(None, *arguments)
            self.assertTrue(reply["message"] and reply["fix"])

    def fails(self, code, *args, **kwargs):
        """One refused command, whatever its exit code; the reply is kept like any other."""
        last = None
        for exit_code in (3, 2, 1):
            try:
                return self.etta(*args, code=exit_code, **kwargs)
            except AssertionError as error:
                last = error
        raise last

    def test_a_first_day_from_start_to_finish(self):
        start = self.first_day()
        self.refusals(start)
        self.assertGreaterEqual(len(self.said), 45, "the whole day was run")

        problems = []
        for command, reply in self.said:
            problems += ["`%s` reply, %s" % (command, problem) for problem in british(reply)]
        files = american_english.text_files(self.home)
        self.assertGreater(len(files), 8)
        names = set(os.path.basename(path) for path in files)
        for expected in ("dashboard.html", "PROGRESS.md", "state.json"):
            self.assertIn(expected, names)
        problems += american_english.scan([self.home])
        self.assertEqual(problems, [], "the engine said or wrote British English:\n" + "\n".join(problems[:60]))

        # The words a learner actually sees, spot-checked: American terms are in use.
        everything = "\n".join(reply for _command, reply in self.said)
        self.assertIn("partial credit", everything)
        self.assertRegex(everything, r"(Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day, (December|January) \d")
        self.assertNotRegex(everything, re.compile(r"\bmaths\b", re.I))


if __name__ == "__main__":
    unittest.main()
