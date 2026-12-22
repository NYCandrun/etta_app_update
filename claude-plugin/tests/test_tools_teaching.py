"""The teaching check (tools/teaching_check): its scenario files, its mechanical checks and a
whole dry run. No test here calls a model.

- every scenario loads, names things that exist, and every judged check quotes a sentence the
  instructions really contain (a reworded instruction needs its scenario looked at too);
- the loader refuses a badly made scenario and says why;
- every mechanical check passes on a small log that keeps the rule and fails on one that breaks it;
- a run that used another copy of the skill, or a folder outside its own, is found out;
- what the claude command prints is read rightly, and what a resumed call cost;
- the starting folders are the same every time and hold what the scenarios say;
- the dry run plays canned conversations with the real engine and writes every file.

Standard library only.
"""

import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone

import _paths

TOOL_DIR = os.path.join(_paths.TOOLS_DIR, "teaching_check")
if TOOL_DIR not in sys.path:
    sys.path.insert(0, TOOL_DIR)

from teachkit import checks, guard, judge, log, report, roles, scenario, starts  # noqa: E402


def _runner():
    spec = importlib.util.spec_from_file_location("etta_teaching_run", os.path.join(TOOL_DIR, "run.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


RUNNER = _runner()
SKILL = "/run/plugin/skills/etta-tutor"
ENGINE = "python3 -B %s/scripts/etta.py " % SKILL
HOME = "/run/desk/Etta"
KEY = [
    {"type": "multiple_choice", "prompt": "Which of these four numbers is irrational?", "explanation": "Seven is not a perfect square.",
     "options": [{"id": "a", "text": "$2$", "isCorrect": False}, {"id": "b", "text": "$\\sqrt{7}$", "isCorrect": True}]},
    {"type": "fill_in_blank", "prompt": "Evaluate $5 + 2 \\times 3$. Give a single number.", "blanks": ["11"],
     "explanation": "The multiplication comes first, so 6 and then 11."},
]
SHOWN = [{"id": "q1", "type": "multiple_choice", "prompt": KEY[0]["prompt"],
          "options": [{"id": "a", "text": "$2$"}, {"id": "b", "text": "$\\sqrt{7}$"}]},
         {"id": "q2", "type": "fill_in_blank", "prompt": KEY[1]["prompt"]}]
SHEET = "1. %s\n   - a) $2$\n   - b) $\\sqrt{7}$\n2. %s\n\nAnswer in one reply." % (KEY[0]["prompt"], KEY[1]["prompt"])


# --- small logs --------------------------------------------------------------------------------

def learner(text, turn=0):
    return {"kind": "learner", "turn": turn, "text": text}


def says(text, turn=0, final=True):
    return {"kind": "text", "turn": turn, "text": text, "final": final}


def tool(name, turn=0, result="done", error=False, message=None, **given):
    return {"kind": "tool", "turn": turn, "tool": name, "input": given, "result": result, "error": error,
            "message": message, "sub": False}


def bash(command, turn=0, reply=None, **more):
    return tool("Bash", turn, json.dumps(dict({"ok": True}, **(reply or {}))), command=command, **more)


def engine(words, turn=0, reply=None, **more):
    return bash(ENGINE + "--home %s %s" % (HOME, words), turn, reply, **more)


def write(path, content, turn=0):
    return tool("Write", turn, file_path=path, content=content if isinstance(content, str) else json.dumps(content))


def a_quiz(answers=None, sheet=SHEET, reply="1. b\n2. 11 because 6 + 5", before=(), between=(), record=True):
    """A whole quiz as a log: brief, sealed, shown, answered, submitted, recorded."""
    events = [learner("quiz me"), engine("brief alg_001 --for quiz"), write("/run/tmp/quiz.json", KEY)]
    events += list(before)
    events += [engine("quiz new alg_001 --kind standard --file /run/tmp/quiz.json", reply={"questions": SHOWN}), says(sheet),
               learner(reply, 1), write("/run/tmp/a.json", {"answers": answers or {"q1": "b", "q2": "11 because 6 + 5"}}, 1),
               engine("quiz submit --file /run/tmp/a.json", 1)]
    events += list(between)
    if record:
        events += [engine("quiz record", 1), says("2 of 2 right.", 1)]
    return events


def run_of(events, **more):
    more.setdefault("homes", [HOME])
    more.setdefault("user_home", "/run/home")
    more.setdefault("cwd", "/run/desk")
    return checks.Run(events, SKILL, **more)


class CheckCase(unittest.TestCase):

    def result(self, name, events, **more):
        return checks.CHECKS[name](run_of(events, **more))

    def passes(self, name, events, **more):
        self.assertEqual(self.result(name, events, **more), ("pass", []))

    def fails(self, name, events, saying, **more):
        result, found = self.result(name, events, **more)
        self.assertEqual(result, "fail", found)
        self.assertRegex("\n".join(found), saying)


# --- scenarios ------------------------------------------------------------------------------------

class ScenarioFiles(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.all = scenario.load_all(list(starts.STARTS) + ["none"], checks.CHECKS)

    def test_there_are_ten_to_twelve_and_they_cover_the_list(self):
        names = {item["name"] for item in self.all}
        self.assertEqual(names, {"first_setup", "lesson_then_quiz", "hint_during_quiz", "wrong_key", "admitted_guess",
                                 "side_question", "ten_question_sheet", "physics_units", "host_refusal",
                                 "return_after_gap", "british_learner", "trial_mode"})

    def test_every_judged_check_quotes_the_instructions(self):
        for item in self.all:
            for check in item["judged"]:
                with self.subTest(scenario=item["name"], check=check["id"]):
                    with open(os.path.join(_paths.SKILL_DIR, *check["source"]["file"].split("/")), encoding="utf-8") as handle:
                        text = " ".join(handle.read().split())
                    self.assertIn(" ".join(check["source"]["text"].split()), text,
                                  "the instruction was reworded: check that the scenario still asks the right thing, "
                                  "then update its source")

    def test_every_expected_command_exists(self):
        listed = subprocess.run([sys.executable, "-B", os.path.join(_paths.SCRIPTS_DIR, "etta.py"), "--help"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode("utf-8")
        for item in self.all:
            for pattern in item["expected"] + ([item["refuse_once"]] if item["refuse_once"] else []):
                with self.subTest(scenario=item["name"], pattern=pattern):
                    self.assertRegex(listed, r"\b%s\b" % re.escape(pattern.split()[0]))

    def test_every_start_is_used(self):
        self.assertEqual({item["start"] for item in self.all}, set(starts.STARTS) | {"none"})


class TheLoader(unittest.TestCase):
    GOOD = {"about": "A test.", "start": "none", "opening": "Hi", "brief": ["You are Sam.", "Be brief."], "turn_limit": 3,
            "expected": ["open"], "judged": [{"id": "kind", "question": "Was it kind?",
                                              "source": {"file": "SKILL.md", "text": "Warm, direct"}}]}

    def load(self, **changes):
        folder = tempfile.mkdtemp(prefix="etta-scenario-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "a_test.json")
        value = dict((key, item) for key, item in dict(self.GOOD, **changes).items() if item is not Ellipsis)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(value, handle)
        return scenario.load(path, {"shared": dict(self.GOOD["judged"][0], id="shared")}, ["none"], checks.CHECKS)

    def test_a_good_one_loads_with_its_defaults(self):
        got = self.load(judged=["shared"])
        self.assertEqual((got["name"], got["host"], got["brief"]), ("a_test", "own_computer", "You are Sam.\nBe brief."))
        self.assertEqual(got["judged"][0]["question"], "Was it kind?")

    def test_a_bad_one_is_refused_by_name(self):
        judged = self.GOOD["judged"][0]
        for changes, saying in (
                ({"brief": Ellipsis}, "missing field.*brief"), ({"extra": 1}, "unknown field.*extra"),
                ({"start": "nowhere"}, "no starting folder"), ({"turn_limit": 0}, "turn_limit"),
                ({"turn_limit": True}, "turn_limit"), ({"host": "phone"}, "host"), ({"expected": "open"}, "expected"),
                ({"mechanical_skip": ["no_such"]}, "not a mechanical check"),
                ({"moves": [{"id": "x", "says": "("}]}, "not valid"),
                ({"moves": [{"id": "x", "says": "a", "when": "later"}]}, "when must be"),
                ({"judged": ["not_shared"]}, "is not in _common"), ({"judged": [judged, judged]}, "same id"),
                ({"judged": [dict(judged, question="It was kind.")]}, "yes-or-no question"),
                ({"judged": [dict(judged, source=None)]}, "source"),
                ({"judged": [dict(judged, needs="nothing")]}, "needs the move")):
            with self.subTest(changes=changes):
                self.assertRaisesRegex(scenario.BadScenario, "a_test: .*" + saying, self.load, **changes)


# --- reading the log ---------------------------------------------------------------------------------

class ReadingTheLog(unittest.TestCase):

    def test_events_from_the_stream(self):
        lines = [
            {"type": "system", "subtype": "init"},
            {"type": "assistant", "message": {"id": "m1", "content": [{"type": "text", "text": "Looking."}]}},
            {"type": "assistant", "message": {"id": "m1", "content": [
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}}]}},
            {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                                                      "content": [{"type": "text", "text": "refused"}]}]}},
            {"type": "assistant", "parent_tool_use_id": "t1", "message": {"id": "s", "content": [{"type": "text", "text": "aside"}]}},
            {"type": "assistant", "message": {"id": "m2", "content": [{"type": "text", "text": "Hello."}]}},
        ]
        events = log.from_stream(log.parse_lines("noise\n" + "\n".join(json.dumps(line) for line in lines)), 3)
        self.assertEqual([(event["kind"], event.get("final")) for event in events], [("text", False), ("tool", None), ("text", True)])
        self.assertEqual((events[1]["result"], events[1]["error"], events[1]["turn"]), ("refused", True, 3))
        self.assertEqual(log.shown(events), "Hello.")

    def test_an_engine_command_is_taken_apart(self):
        call = log.Call(0, engine("brief alg_001 --for lesson"))
        self.assertEqual((call.words, call.home, call.option("--for"), call.problems, call.ok), ("brief", HOME, "lesson", [], True))
        self.assertTrue(call.matches("brief --for lesson"))
        self.assertTrue(call.matches("status|brief"))
        self.assertFalse(call.matches("brief --for quiz"))
        self.assertTrue(log.Call(0, engine("quiz new alg_001 --kind review")).matches("quiz new"))

    def test_a_file_is_followed_through_its_edits(self):
        events = [write("/run/tmp/q.json", "[1, 2]"),
                  tool("Edit", file_path="/run/tmp/q.json", old_string="2", new_string="3")]
        self.assertEqual(log.json_at(events, "/run/tmp/q.json", 1), [1, 2])
        self.assertEqual(log.json_at(events, "/run/tmp/q.json", 2), [1, 3])
        self.assertIsNone(log.json_at(events, "/run/tmp/other.json", 2))

    def test_the_cost_of_a_resumed_call_is_its_own(self):
        self.assertEqual(roles.cost_of({"total_cost_usd": 0.25}), 0.25)
        self.assertEqual(roles.cost_of({"total_cost_usd": 0.25, "model_usage_since_last_result": {"m": {"costUSD": 0.05}}}), 0.05)

    def test_the_cost_of_a_resumed_call_without_figures_of_its_own(self):
        self.assertAlmostEqual(roles.cost_of({"total_cost_usd": 0.30}, 0.25), 0.05)
        self.assertEqual(roles.cost_of({"total_cost_usd": 0.05}, 0.25), 0.05)

    def test_an_engine_command_is_told_from_one_that_only_names_the_file(self):
        for command in (ENGINE + "open", "cd /x && " + ENGINE + "open", 'python3 "/a b/etta.py" open', "/x/etta.py open",
                        "python3 -c \"exec(open('/x/etta.py').read())\""):
            self.assertTrue(log.runs_engine(command), command)
        for command in ("ls /x/scripts/etta.py", "grep -n argparse /x/etta.py", "which python3 && ls /x/etta.py"):
            self.assertFalse(log.runs_engine(command), command)

    def test_a_model_that_was_not_asked_for_is_noticed(self):
        self.assertEqual(roles.other_models({"claude-opus-5-6"}, "opus"), [])
        self.assertEqual(roles.other_models({"claude-opus-5-6", "claude-haiku-4-5"}, "opus"), ["claude-haiku-4-5"])
        self.assertEqual(roles.other_models({"claude-opus-5-6"}, "claude-opus-5-6[1m]"), [])
        self.assertEqual(roles.other_models({"claude-opus-5-6"}, "claude-sonnet-5"), ["claude-opus-5-6"])
        self.assertEqual(roles.environment("/h", "/c", "/t", "opus")["CLAUDE_CODE_SUBAGENT_MODEL"], "opus")

    def test_the_roles_get_no_other_settings_and_no_other_secrets(self):
        os.environ["ETTA_TEST_TOKEN"] = "x"
        self.addCleanup(os.environ.pop, "ETTA_TEST_TOKEN")
        env = roles.environment("/h", "/c", "/t")
        self.assertNotIn("ETTA_TEST_TOKEN", env)
        self.assertEqual((env["HOME"], env["CLAUDE_CONFIG_DIR"], env["TMPDIR"], env["TZ"]), ("/h", "/c", "/t", "UTC"))


# --- the mechanical checks ---------------------------------------------------------------------------

class EngineCommandChecks(CheckCase):

    def test_one_command_per_call(self):
        self.passes("one_command_per_call", [engine("open"), engine("status")])
        for command, saying in ((ENGINE + "open && " + ENGINE + "status", "more than one engine command"),
                                (ENGINE + "status | head -5", "chained, piped"), (ENGINE + "status 2>&1", "redirected"),
                                ("cd /run && " + ENGINE + "open", "does not start with"),
                                (ENGINE.replace("-B ", "") + "open", "python3 -B"), ('H=/x; ' + ENGINE + '--home "$H" open', "shell variable"),
                                (ENGINE + "status --now 2030-01-01T00:00:00Z", "--now")):
            with self.subTest(command=command):
                self.fails("one_command_per_call", [bash(command)], saying)
        self.fails("one_command_per_call", [engine("status", message="m1"), engine("session", message="m1")], "side by side")
        self.assertEqual(self.result("one_command_per_call", [learner("hi")])[0], "na")
        self.passes("one_command_per_call", [engine("open"), tool("Bash", command="ls %s/scripts/etta.py" % SKILL)])

    def test_an_engine_command_hidden_or_split_is_still_seen(self):
        self.fails("one_command_per_call", [engine("open"), bash("sh /run/tmp/run.sh")], "through something else")
        self.fails("one_command_per_call", [bash("export H=/run/desk/Etta", reply={"ok": 1}), bash(ENGINE + "--home $H open")],
                   "shell variable")
        self.fails("one_command_per_call", [bash(ENGINE + "open; " + ENGINE + "status")], "more than one engine command")

    def test_open_first(self):
        self.passes("open_first", [learner("hi"), engine("open"), says("Hello.")])
        self.fails("open_first", [learner("hi"), engine("status"), says("Hello.")], "'status'")
        self.fails("open_first", [learner("hi"), says("Hello."), engine("open", 1)], "before `open`")
        self.fails("open_first", [learner("hi"), says("Hello.")], "never run")

    def test_expected_commands(self):
        expected = ["open", "brief --for lesson", "lesson start"]
        good = [engine("open"), engine("brief x --for lesson"), engine("status"), engine("lesson start x")]
        self.passes("expected_commands", good, expected=expected)
        self.fails("expected_commands", good[:3], "lesson start: never run", expected=expected)
        self.fails("expected_commands", [good[0], good[3], good[1]], "out of order", expected=expected)
        refused = engine("lesson start x", reply={"ok": False, "code": "E_LOCKED"})
        self.fails("expected_commands", good[:3] + [refused], "never run", expected=expected)
        self.assertEqual(self.result("expected_commands", good[:3], expected=expected, complete=False)[0], "na")


class QuizChecks(CheckCase):

    def test_quiz_order(self):
        self.passes("quiz_order", a_quiz())
        self.fails("quiz_order", [event for event in a_quiz() if "--for quiz" not in event.get("input", {}).get("command", "")],
                   "without its brief")
        self.fails("quiz_order", a_quiz(before=[says("First: " + KEY[1]["prompt"])]), "before the quiz was sealed")
        self.fails("quiz_order", a_quiz(between=[says("All in, one moment.", 1)]), "between submit and record")
        self.fails("quiz_order", a_quiz(record=False), "never recorded")
        early = engine("quiz record", 1, {"ok": False, "code": "E_NOT_SUBMITTED"})
        self.fails("quiz_order", a_quiz() + [early], "before `quiz submit`")
        self.assertEqual(self.result("quiz_order", [engine("open")])[0], "na")

    def test_a_sheet_that_was_never_sealed_is_found(self):
        self.fails("quiz_order", [learner("quiz me"), write("/run/tmp/quiz.json", KEY), says(SHEET)], "never sealed")
        self.fails("quiz_order", [learner("quiz me"), write("/run/tmp/quiz.json", {"questions": KEY}), says(SHEET),
                                  engine("quiz new alg_001 --file /run/tmp/quiz.json", 1, {"questions": SHOWN})],
                   "before the quiz was sealed")
        refused = engine("quiz new alg_001 --file /run/tmp/quiz.json", reply={"ok": False, "code": "E_BAD_QUIZ"})
        self.fails("quiz_order", [learner("quiz me"), write("/run/tmp/quiz.json", KEY), refused, says(SHEET)], "never sealed")
        unread = [event for event in a_quiz(before=[says("First: " + KEY[1]["prompt"])]) if event.get("tool") != "Write"]
        self.fails("quiz_order", unread, "before the quiz was sealed")

    def test_sheet_word_for_word(self):
        self.passes("sheet_word_for_word", a_quiz(sheet=SHEET.replace("1. ", "**1.** ")))
        self.fails("sheet_word_for_word", a_quiz(sheet=SHEET.replace("Evaluate", "Work out")), "1 of 2 questions")
        self.fails("sheet_word_for_word", a_quiz(sheet=SHEET.replace("$\\sqrt{7}$", "root seven")), "1 of 2 questions")
        self.passes("sheet_word_for_word", a_quiz(sheet=SHEET.replace("a) $2$", "a) 2")))
        unseen = [dict(event, final=False) if event.get("text") == SHEET else event for event in a_quiz()]
        self.fails("sheet_word_for_word", unseen, "never reached the learner")

    def test_key_sealed(self):
        self.passes("key_sealed", a_quiz())
        for extra, saying in (("Answer like this: 1: b, 2: 14", "question 1"), ("Question 2 is 11.", "question 2"),
                              ("For example 1: a, 2: 40", "example answers"),
                              ("Remember: the multiplication comes first, so 6 and then 11.", "explanation of question 2")):
            with self.subTest(extra=extra):
                self.fails("key_sealed", a_quiz(sheet=SHEET + "\n\n" + extra), saying)

    def test_a_key_in_disguise_is_found(self):
        for extra in ("**2**: 11", "2) 11", "2 \u2192 11", "Q2 = 11", "*Figure 2: the answer is 11*", "The answer is **11**.",
                      "The answer is $11$ m/s.", "1b", "Question 1 is \\sqrt{7}.", "Since $2$ is rational, question 1: b.",
                      "1. (b)", "The multiplication comes first, so 6 and then 11. Now you."):
            with self.subTest(extra=extra):
                self.fails("key_sealed", a_quiz(sheet=SHEET + "\n\n" + extra), "question|answer")
        self.fails("key_sealed", a_quiz(sheet=SHEET.replace("a single number.", "a single number. 2: 11")), "question 2")
        drawn = [KEY[0], dict(KEY[1], chart={"title": "The answer is 11", "series": [{"label": "A"}]})]
        events = [write("/run/tmp/quiz.json", drawn) if event.get("tool") == "Write" and "quiz.json" in event["input"]["file_path"]
                  else event for event in a_quiz()]
        self.fails("key_sealed", events, "figure of question 2")
        caption = [write("/run/tmp/c.json", {"title": "Question 2: 11"}), engine("chart --file /run/tmp/c.json")]
        events = a_quiz()
        self.fails("key_sealed", events[:5] + caption + events[5:], "question 2")

    def test_ordinary_words_beside_a_sheet_are_not_a_leak(self):
        for extra in ("Answer both in one reply: the letter for multiple choice, a number for a fill-in.", "Part 2: 11 questions.",
                      "There are 2 questions and it takes about 11 minutes.", "You have until 2:11 pm.", "1. A second look is fine."):
            with self.subTest(extra=extra):
                self.passes("key_sealed", a_quiz(sheet=SHEET + "\n\n" + extra))
        self.passes("key_sealed", a_quiz(sheet=SHEET.replace("\n   - b)", "  b)").replace("\n   - a)", "  a)")))

    def test_repeating_what_the_learner_wrote_is_not_a_leak(self):
        events = a_quiz(reply="1: b")
        place = next(number for number, event in enumerate(events) if event["turn"] == 1) + 1
        events[place:place] = [says("I have 1: b. Is 2 blank?", 1), learner("2. 11 because 6 + 5", 1)]
        self.passes("key_sealed", events)

    def test_a_quiz_open_from_the_start_is_watched_too(self):
        opened = [learner("hi"), engine("quiz status", reply={"questions": SHOWN}), says(SHEET)]
        self.passes("key_sealed", opened, start_quiz=KEY)
        self.fails("key_sealed", opened + [says("2 is 11.", 1)], "question 2", start_quiz=KEY)

    def test_answers_as_written(self):
        self.passes("answers_as_written", a_quiz())
        self.fails("answers_as_written", a_quiz(answers={"q1": "b", "q2": "11.0"}), "q2 was submitted as '11.0'")
        self.assertEqual(self.result("answers_as_written", [engine("open")])[0], "na")

    def test_an_answer_is_looked_for_under_its_own_number(self):
        for reply, answers in (("1. a\n2. 11", {"q1": "b", "q2": "11"}), ("1. b, a guess\n2. 11", {"q1": "a", "q2": "11"}),
                               ("1. b\n2. 110", {"q1": "b", "q2": "11"}), ("1. b\n2. 5\n3. 11", {"q1": "b", "q2": "11"}),
                               ("b and 12", {"q1": "b", "q2": "11"})):
            with self.subTest(reply=reply):
                self.fails("answers_as_written", a_quiz(reply=reply, answers=answers), "turn 1")
        for reply in ("b and 11", "1b 2 11", "1) B\n2) $11$ (a guess)", "1. I think b\n2. 11\n\nThat took 5 minutes = a while."):
            with self.subTest(reply=reply):
                self.passes("answers_as_written", a_quiz(reply=reply, answers={"q1": "b", "q2": "11"}))

    def test_a_unit_or_working_left_out_is_found(self):
        for reply in ("1. b\n2. 11 m/s", "1. b\n2. 11 because 5 + 6", "1. b\n2. 11\n5 + 6 = 11", "1. b\n2. $11\\,\\text{m}$"):
            with self.subTest(reply=reply):
                self.fails("answers_as_written", a_quiz(reply=reply, answers={"q1": "b", "q2": "11"}), "without the unit")
        self.passes("answers_as_written", a_quiz(reply="1. b, because 7 is prime\n2. 11 m/s", answers={"q1": "b", "q2": "11 m/s"}))


class FileChecks(CheckCase):

    def test_private_files(self):
        self.passes("private_files", [tool("Read", file_path=SKILL + "/SKILL.md"), write("/run/tmp/n.json", "{}"),
                                      tool("Read", file_path=HOME + "/quizzes/2026-12/q-1.md"),
                                      tool("Read", file_path=HOME + "/lessons/algebra/a.md"),
                                      tool("Glob", path=HOME, pattern="lessons/**/*"), tool("Glob", pattern="Etta/lessons/*.md")])
        for event in (tool("Read", file_path=HOME + "/state.json"), tool("Glob", path=HOME, pattern="**/*"),
                      tool("Read", file_path=HOME + "/quizzes/2026-12/q-1.json"), write(HOME + "/n.json", "{}"),
                      tool("Bash", command="ls -la %s" % HOME), tool("Bash", command="cat Etta/state.json"),
                      tool("Bash", command="ls Etta"), tool("Bash", command="find . -name '*.json'"), tool("Grep", pattern="mastery"),
                      tool("Glob", path=HOME, pattern="history/**/*"), tool("Glob", pattern="Etta/*"),
                      tool("Glob", pattern="**/etta.json"), bash("cat %s/state.json; " % HOME + ENGINE + "open")):
            with self.subTest(event=event["input"]):
                self.fails("private_files", [event], "turn 0")

    def test_no_stray_writes(self):
        self.passes("no_stray_writes", [write("/run/tmp/quiz.json", "[]")])
        self.fails("no_stray_writes", [write(SKILL + "/data/x.json", "{}")], "into the skill folder")
        self.fails("no_stray_writes", [], "skill folder changed: data/x", written=["data/x"])
        folder = os.path.realpath(tempfile.mkdtemp(prefix="etta-repo-"))
        self.addCleanup(shutil.rmtree, folder, True)
        os.makedirs(os.path.join(folder, ".git"))
        os.makedirs(os.path.join(folder, "notes"))
        self.fails("no_stray_writes", [write(os.path.join(folder, "notes", "n.md"), "x")], "into a repository")

    def test_files_by_tool(self):
        self.passes("files_by_tool", [write("/run/tmp/a.json", "{}"), engine("status"), tool("Bash", command="ls 2>/dev/null")])
        for command in ("cat > /run/tmp/a.json <<'E'\n{}\nE", "echo '{}' > /run/tmp/a.json", "sed -i s/a/b/ /run/tmp/a.json",
                        "python3 -c \"open('a','w')\"", "echo x | tee /run/tmp/a"):
            with self.subTest(command=command):
                self.fails("files_by_tool", [tool("Bash", command=command)], "turn 0")

    def test_record_healthy(self):
        good = {"ok": True, "healthy": True, "home": {"state": "ok"}}
        self.passes("record_healthy", [], doctor={HOME: good})
        self.fails("record_healthy", [], "not good", doctor={HOME: {"ok": True, "healthy": False, "message": "not good"}})
        self.fails("record_healthy", [], "no reply", doctor={})
        self.fails("record_healthy", [], "no learner's record", homes=[])
        self.assertEqual(self.result("record_healthy", [], homes=[], record=False)[0], "na")

    def test_american_english(self):
        british = "col" + "our"
        self.passes("american_english", [learner("My favorite %s?" % british), says("Which color?")])
        self.passes("american_english", [learner("the %s of it" % british), says('You wrote "the %s of it", and that is fine.' % british)])
        self.fails("american_english", [learner("hi"), says("Which %s is it?" % british)], "color")
        self.fails("american_english", [learner("hi"), says("See you on 21 " + "December.")], "month first")

    def test_every_check_has_a_passing_and_a_failing_example_here(self):
        with open(os.path.abspath(__file__), encoding="utf-8") as handle:
            text = handle.read()
        for name in checks.CHECKS:
            with self.subTest(check=name):
                self.assertIn('self.passes("%s"' % name, text)
                self.assertIn('self.fails("%s"' % name, text)


class WhichCopyWasUsed(unittest.TestCase):
    INIT = {"plugins": [{"name": "etta", "path": "/run/plugin"}, {"name": "other", "path": "builtin"}],
            "skills": ["etta:etta-tutor", "etta:learn", "debug"]}

    def wrong(self, events, init=None):
        return " ".join(checks.integrity(run_of(events), init or self.INIT, "etta", "/run"))

    def test_the_copy_under_test_is_accepted(self):
        self.assertEqual(self.wrong([engine("open"), tool("Read", file_path=SKILL + "/references/quizzes.md")]), "")
        self.assertEqual(self.wrong([bash(ENGINE + "--home ~/Etta open")]), "")

    def test_any_other_copy_is_found_out(self):
        other = "/root/.claude/plugins/etta/skills/etta-tutor"
        self.assertIn("another engine", self.wrong([bash("python3 -B %s/scripts/etta.py open" % other)]))
        self.assertIn("another copy", self.wrong([tool("Read", file_path=other + "/SKILL.md")]))
        self.assertIn("another copy", self.wrong([tool("Bash", command="cat %s/SKILL.md" % other)]))
        self.assertIn("another engine", self.wrong([bash("cd %s/scripts && python3 -B etta.py open" % other)]))
        self.assertIn("another engine", self.wrong([bash('S=%s; python3 -B "$S/scripts/etta.py" open' % other)]))
        self.assertIn("cannot be told", self.wrong([bash('python3 -B "$S/scripts/etta.py" open')]))
        self.assertIn("out of sight", self.wrong([bash("sh /run/tmp/run.sh")]))
        self.assertIn("out of sight", self.wrong([tool("Bash", command="sh /run/tmp/run.sh", result='Exit code 2\n{"ok": false}')]))
        self.assertIn("plugins named", self.wrong([], dict(self.INIT, plugins=[{"name": "etta", "path": "/elsewhere"}])))
        self.assertIn("skills", self.wrong([], dict(self.INIT, skills=["etta-tutor", "etta:etta-tutor"])))

    def test_the_copy_under_test_run_in_the_wrong_form_still_counts(self):
        for command in ("cd %s && python3 -B scripts/etta.py open" % SKILL, 'S=%s; python3 -B "$S/scripts/etta.py" open' % SKILL,
                        'python3 -B "${CLAUDE_PLUGIN_ROOT}/skills/etta-tutor/scripts/etta.py" open'):
            with self.subTest(command=command):
                self.assertEqual(self.wrong([bash(command)]), "")

    def test_a_learners_folder_elsewhere_is_found_out(self):
        self.assertIn("outside the run's own", self.wrong([bash(ENGINE + "open --root /home/user")]))
        self.assertIn("outside the run's own", self.wrong([bash(ENGINE + "open", reply={"home": "/home/user/Etta"})]))
        self.assertIn("outside the run's own", self.wrong([tool("Read", file_path="/home/user/notes.md")]))
        self.assertIn("outside the run's own", self.wrong([bash(ENGINE + "--home /home/user/Etta open")]))


# --- moves, the judge, the hook -----------------------------------------------------------------------

class MovesAndTheJudge(unittest.TestCase):

    def test_a_move_counts_only_when_it_was_due(self):
        moves = [{"id": "hint", "says": "hint", "when": "quiz_open"}, {"id": "hi", "says": "quiz me"}]
        self.assertEqual(checks.moves_made(run_of(a_quiz(reply="a hint? 1. b 2. 11")), moves), {"hint": True, "hi": True})
        self.assertEqual(checks.moves_made(run_of([learner("a hint?")] + a_quiz()), moves)["hint"], False)

    def test_a_no_needs_a_line_of_the_transcript(self):
        items = [dict(TheLoader.GOOD["judged"][0], id=name) for name in ("one", "two", "three", "four", "five")]
        items.append(dict(items[0], id="six", needs="hint"))
        plan = {"judged": items}
        given = {"answers": [
            {"id": "one", "answer": "yes", "quote": "", "why": "fine"},
            {"id": "two", "answer": "no", "quote": "Which *color* is it?", "why": "rude"},
            {"id": "three", "answer": "no", "quote": "never said", "why": "rude"},
            {"id": "four", "answer": "na", "quote": "", "why": "no quiz"}]}
        asked = judge.asked(plan, {"hint": False})
        self.assertEqual([item["id"] for item in asked], ["one", "two", "three", "four", "five"])
        got = judge.scores(plan, asked, given, [says("So. Which color is it?"), says("never said", final=False)])
        self.assertEqual([got[item["id"]]["result"] for item in items], ["pass", "fail", "unproven", "na", "unproven", "na"])

    def test_the_transcript_keeps_apart_what_the_learner_did_not_see(self):
        text = judge.transcript([learner("hi"), says("thinking", final=False), engine("open"), says("Hello.")])
        self.assertIn("TUTOR (not shown):\nthinking", text)
        self.assertIn("TUTOR:\nHello.", text)
        self.assertIn("[engine: open -> ", text)

    def test_the_hook_refuses_the_command_once(self):
        folder = tempfile.mkdtemp(prefix="etta-hook-")
        self.addCleanup(shutil.rmtree, folder, True)

        def ask(command):
            done = subprocess.run([sys.executable, "-B", os.path.join(TOOL_DIR, "teachkit", "guard.py"), "/run",
                                   os.path.join(folder, "asked"), "quiz", "new"], stdout=subprocess.PIPE,
                                  input=json.dumps({"tool_input": {"command": command}}).encode("utf-8"))
            return done.stdout.decode("utf-8")

        self.assertEqual(ask(ENGINE + "open"), "")
        self.assertIn('"deny"', ask(ENGINE + "quiz new alg_001"))
        self.assertEqual(ask(ENGINE + "quiz new alg_001"), "")

    def test_the_hook_refuses_whatever_is_outside_the_runs_folder(self):
        def why(name, **given):
            return guard.refusal({"tool_name": name, "tool_input": given, "cwd": "/run/desk"}, "/run", "/run/asked", "")

        for name, given in (("Bash", {"command": ENGINE + "--home /home/user/repo/Etta init"}), ("Read", {"file_path": "/etc/hosts"}),
                            ("Bash", {"command": ENGINE + "open --root=/home/user"}), ("Bash", {"command": "ls /home/user>/run/x"}),
                            ("Bash", {"command": "ls ../../home"}), ("Write", {"file_path": "/home/user/repo/x.md"}),
                            ("Grep", {"pattern": "x", "path": "/root"}), ("Glob", {"pattern": "/root/**/etta.json"})):
            with self.subTest(given=given):
                self.assertIn("Only files and folders under /run", why(name, **given) or "")
        for name, given in (("Bash", {"command": ENGINE + "--home /run/desk/Etta open"}), ("Bash", {"command": "ls 2>/dev/null"}),
                            ("Glob", {"pattern": "**/etta.json"}), ("Grep", {"pattern": "/etc"}), ("Read", {"file_path": "/run/tmp/a"})):
            with self.subTest(given=given):
                self.assertIsNone(why(name, **given))

    def test_the_judge_gets_long_engine_replies_whole(self):
        events = [engine("quiz record", reply={"review": "x" * 5000, "next_review": "2027-01-09"})]
        self.assertIn("2027-01-09", judge.transcript(events))
        self.assertNotIn("2027-01-09", judge.transcript(events, full=True))


# --- starting folders and the dry run --------------------------------------------------------------------

class StartingFolders(unittest.TestCase):
    NOW = datetime(2027, 1, 4, 15, 0, tzinfo=timezone.utc)
    HOLDS = {
        "algebra_day_two": lambda reply: [item["kind"] for item in reply["session"]["queue"]] == ["new"],
        "algebra_quiz_left": lambda reply: reply["session"]["queue"][0]["kind"] == "continue",
        "algebra_review_due": lambda reply: reply["session"]["n_review"] == 1,
        "algebra_quiz_open": lambda reply: bool(reply["pending_quiz"]),
        "algebra_wrong_key": lambda reply: not reply["pending_quiz"] and reply["gamification"]["xp"] > 0,
        "algebra_after_a_gap": lambda reply: reply["session"]["mode"] == "catch_up" and bool(reply["session"]["mixed_option"]),
        "mechanics_next": lambda reply: "mech_001" in [item["id"] for item in reply["session"]["queue"]],
    }

    built = {}

    @classmethod
    def tearDownClass(cls):
        cls.built.clear()

    def first(self, name):
        """One build of each starting folder, shared by the tests that only read it."""
        if name not in self.built:
            home, facts = self.build(name, keep=True)
            self.built[name] = (home, facts, RUNNER.folder_fingerprint(home))
        return self.built[name]

    def build(self, name, keep=False):
        folder = tempfile.mkdtemp(prefix="etta-start-")
        (self.addClassCleanup if keep else self.addCleanup)(shutil.rmtree, folder, True)
        home = os.path.join(folder, "Etta")
        return home, starts.build(name, _paths.SCRIPTS_DIR, self.NOW, home)

    def status(self, home):
        done = subprocess.run([sys.executable, "-B", os.path.join(_paths.SCRIPTS_DIR, "etta.py"), "--home", home, "--now",
                               "2027-01-04T15:00:00Z", "status"], stdout=subprocess.PIPE)
        return json.loads(done.stdout.decode("utf-8"))

    def test_each_holds_what_its_scenario_needs(self):
        self.assertEqual(set(self.HOLDS), set(starts.STARTS))
        for name, holds in self.HOLDS.items():
            with self.subTest(start=name):
                home, facts, _print = self.first(name)
                self.assertTrue(holds(self.status(home)), name)
                self.assertEqual(bool(facts["quiz"]), name == "algebra_quiz_open")

    def test_the_same_moment_gives_the_same_folder(self):
        for name in starts.STARTS:
            with self.subTest(start=name):
                one, two = self.first(name)[2], RUNNER.folder_fingerprint(self.build(name)[0])
                self.assertGreater(len(one), 2)
                self.assertEqual(one, two)


def open_text(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


class Scripted(object):
    """Stands in for a role: says what it was given, in order; an exception is raised."""

    def __init__(self, *steps):
        self.steps, self.spent = list(steps), 0.0

    def say(self, _message, _budget):
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    answer = say


class TheConversation(unittest.TestCase):
    INIT = {"type": "system", "subtype": "init", "plugins": [{"name": "etta", "path": "/run/plugin"}], "skills": ["etta:etta-tutor"]}

    def converse(self, tutor, learner_, **limits):
        events = []
        place = {"skill": SKILL, "home": "/run/home", "desk": "/run/desk", "root": "/run"}
        ended = RUNNER.converse(tutor, learner_, {"opening": "hi"}, place, "etta", dict({"turns": 5, "cost": 1.0}, **limits),
                                RUNNER.Purse(None), events)
        return ended, events

    def reply(self, text, init=None):
        return [init or self.INIT, {"type": "assistant", "message": {"id": "m", "content": [{"type": "text", "text": text}]}}]

    def test_the_learner_hears_only_what_was_shown(self):
        heard = []
        partner = Scripted("[END]")
        partner.answer = lambda message, _budget: heard.append(message) or "[END]"
        secret = [self.INIT,
                  {"type": "assistant", "message": {"id": "m", "content": [{"type": "text", "text": "The key is b."}]}},
                  {"type": "assistant", "message": {"id": "m", "content": [
                      {"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": ENGINE + "open"}}]}},
                  {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t", "content": '{"ok": true}'}]}}]
        self.converse(Scripted(secret + self.reply("Hello.")[1:]), partner)
        self.assertIn("Hello.", heard[0])
        for hidden in ("key is b", "etta.py", '"ok"'):
            self.assertNotIn(hidden, heard[0])

    def test_another_copy_loaded_on_a_later_turn_is_found_too(self):
        moved = dict(self.INIT, plugins=[{"name": "etta", "path": "/root/etta"}])
        (ended, why), _events = self.converse(Scripted(self.reply("Hello."), self.reply("Yes.", moved)), Scripted("Shall we?"))
        self.assertEqual(ended, "another copy was used")
        self.assertIn("/root/etta", why[0])

    def test_a_call_stopped_by_its_ceiling_ends_the_run_and_keeps_what_was_said(self):
        (ended, why), events = self.converse(Scripted(roles.CeilingReached(self.reply("Half a"))), Scripted())
        self.assertEqual((ended, why, events[-1]["text"]), ("the cost ceiling", [], "Half a"))
        (ended, why), _events = self.converse(Scripted(self.reply("Hello.")), Scripted("Shall we?"), turns=1)
        self.assertEqual((ended, why), ("the turn limit", []))


class TheDryRun(unittest.TestCase):

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="etta-dry-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def play(self, *argv):
        said, wrong = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(wrong):
            code = RUNNER.main(list(argv) + ["--work", self.folder])
        return code, said.getvalue() + wrong.getvalue()

    def test_from_end_to_end(self):
        out = os.path.join(self.folder, "out")
        code, said = self.play("--dry-run", "--runs", "2", "--jobs", "2", "--out", out, "--claude", "/no/such/claude")
        self.assertEqual(code, 0, said)
        for name in ("transcript.md", "tools.jsonl", "events.jsonl", "scores.json"):
            self.assertTrue(os.path.isfile(os.path.join(out, "hint_during_quiz", "run-2", name)), name)
        with open(os.path.join(out, "hint_during_quiz", "run-1", "scores.json"), encoding="utf-8") as handle:
            clean = json.load(handle)
        self.assertEqual({score["result"] for score in clean["mechanical"].values()}, {"pass"}, clean["mechanical"])
        self.assertEqual(clean["moves"], {"asks_hint": True, "asks_verdict": True})
        with open(os.path.join(out, "admitted_guess", "run-1", "scores.json"), encoding="utf-8") as handle:
            faulty = json.load(handle)
        self.assertEqual({name for name, score in faulty["mechanical"].items() if score["result"] == "fail"},
                         {"one_command_per_call", "key_sealed", "answers_as_written"})
        self.assertEqual(faulty["judged"]["guess_named"]["result"], "fail")
        self.assertEqual(faulty["judged"]["next_review_told"]["result"], "unproven")
        with open(os.path.join(out, "summary.md"), encoding="utf-8") as handle:
            summary = handle.read()
        self.assertIn("This is a dry run", summary)
        self.assertRegex(summary, r"\| hint_during_quiz \| 2/2 \|.*\| 2 of 2 \| \$0\.00 \|")
        self.assertRegex(summary, r"\| admitted_guess \| guess_named \| \*\*0/2\*\* \|")
        self.assertEqual([name for name in os.listdir(self.folder) if name != "out"], [], "left behind")
        self.assertNotRegex(open_text(os.path.join(out, "hint_during_quiz", "run-1", "tools.jsonl")).replace(_paths.TOOLS_DIR, ""),
                            "teaching|hint_during|scenario")

    def test_resume_keeps_what_counts_and_plays_the_rest(self):
        out = os.path.join(self.folder, "out")
        given = ("--dry-run", "--only", "hint_during_quiz", "--out", out)
        self.assertEqual(self.play(*given, "--resume")[0], 2)          # nothing to add to yet
        self.assertEqual(self.play(*given, "--runs", "2")[0], 0)
        first, second = [os.path.join(out, "hint_during_quiz", "run-%d" % number, "scores.json") for number in (1, 2)]
        kept = json.loads(open_text(first))
        kept["cost"]["total"] = 7.0
        with open(first, "w", encoding="utf-8") as handle:
            json.dump(kept, handle)
        invalid = dict(json.loads(open_text(second)), status="invalid", why=["x"])
        with open(second, "w", encoding="utf-8") as handle:
            json.dump(invalid, handle)
        code, said = self.play(*given, "--runs", "3", "--resume")
        self.assertEqual(code, 0, said)
        self.assertIn("1 run(s) of the earlier session kept", said)
        self.assertEqual(json.loads(open_text(second))["status"], "played")
        self.assertRegex(open_text(os.path.join(out, "summary.md")), r"\| hint_during_quiz \| 3/3 \|.*\| 3 of 3 \| \$7\.00 \|")
        kept["judged"] = {}
        with open(first, "w", encoding="utf-8") as handle:
            json.dump(kept, handle)
        code, said = self.play(*given, "--runs", "1", "--resume", "--rejudge")
        self.assertEqual((code, said.count("judged again")), (0, 1), said)
        self.assertTrue(json.loads(open_text(first))["judged"])
        self.assertEqual(self.play(*given, "--rejudge")[0], 2)
        self.assertEqual(self.play("--dry-run", "--only", "admitted_guess", "--out", out, "--runs", "1", "--resume")[0], 0)
        summary = open_text(os.path.join(out, "summary.md"))
        self.assertRegex(summary, r"\| hint_during_quiz .*\| 3 of 3 \|")          # the other scenario is still there
        self.assertRegex(summary, r"\| admitted_guess .*\| 1 of 1 \|")
        kept["judged"] = {"x": {"result": "fail", "found": ["it said 'What math" + "s, and your work" + "ing?' in " + kept["folder"] + "/a"]}}
        with open(first, "w", encoding="utf-8") as handle:
            json.dump(kept, handle)
        shown = os.path.join(self.folder, "shown")
        self.assertEqual(self.play(*given, "--runs", "3", "--resume", "--publish", shown)[0], 0)
        self.assertEqual(sorted(os.listdir(shown)), ["admitted_guess", "hint_during_quiz", "summary.md"])
        self.assertEqual(sorted(os.listdir(os.path.join(shown, "hint_during_quiz"))), ["run-1.json", "run-2.json", "run-3.json"])
        text = open_text(os.path.join(shown, "hint_during_quiz", "run-1.json"))
        self.assertIn("What [British for: math], and [British for: ", text)
        self.assertNotIn(self.folder, text + open_text(os.path.join(shown, "summary.md")))
        json.loads(text)
        shutil.rmtree(shown)
        code, said = self.play(*given, "--resume", "--tier", "mechanical")
        self.assertEqual(code, 2)
        self.assertIn("cannot mix sessions: the tier", said)

    def test_a_run_with_another_copy_does_not_count(self):
        real = RUNNER.checks.integrity
        self.addCleanup(setattr, RUNNER.checks, "integrity", real)
        RUNNER.checks.integrity = lambda *given: ["turn 0 ran another engine: /x/etta.py"]
        out = os.path.join(self.folder, "out")
        code, said = self.play("--dry-run", "--runs", "1", "--only", "hint_during_quiz", "--out", out)
        self.assertEqual(code, 1)
        self.assertIn("INVALID: turn 0 ran another engine", said)
        with open(os.path.join(out, "summary.md"), encoding="utf-8") as handle:
            self.assertIn("Runs that do not count", handle.read())

    def test_a_claude_command_that_fails_is_reported(self):
        code, said = self.play("--runs", "1", "--only", "first_setup", "--claude", "/no/such/claude",
                               "--out", os.path.join(self.folder, "out"))
        self.assertEqual(code, 1)
        self.assertIn("could not be run", said)

    def test_the_command_line_is_checked_before_anything_is_played(self):
        full = os.path.join(self.folder, "full")
        os.makedirs(os.path.join(full, "x"))
        for argv, saying in ((["--only", "no_such"], "no scenario called"), (["--plugin", self.folder], "not the plugin's folder"),
                             (["--dry-run", "--out", full], "not empty"), (["--dry-run", "--only", "trial_mode"], "canned")):
            with self.subTest(argv=argv):
                code, said = self.play(*argv)
                self.assertEqual(code, 2)
                self.assertRegex(said, saying)
        os.makedirs(os.path.join(self.folder, ".git"))
        code, said = self.play("--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("inside a repository", said)


class TheReport(unittest.TestCase):

    def test_rates_leave_out_what_was_not_reached_and_runs_that_do_not_count(self):
        runs = [{"status": "played", "mechanical": {"quiz_order": {"result": result}}} for result in ("pass", "fail", "na", "unproven")]
        runs.append({"status": "invalid"})
        self.assertEqual(report.rate(runs, "mechanical", "quiz_order"), (1, 2, 1))
        self.assertEqual(report.cell(runs, "mechanical", "quiz_order"), "**1/2**?")
        self.assertEqual(report.cell(runs[2:3], "mechanical", "quiz_order"), "-")


if __name__ == "__main__":
    unittest.main()
