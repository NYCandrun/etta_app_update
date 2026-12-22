"""The instructions Claude follows (SKILL.md, references/, commands/, agents/, README.md)
agree with the engine and with the decisions taken after review.

- every engine command, action and flag the instructions mention exists;
- every error code they name is one the engine raises, and the codes a tutor must act
  on in a particular way are in SKILL.md's table;
- every front matter is plain YAML (tools/package.py refuses a build otherwise);
- step references inside onboarding.md point at the right step;
- the decisions the instructions must reflect (a check comes alone rather than being
  skipped; a capstone test-out leaves later subjects' concepts for later; learner words
  for set name and set goal go in a file; the record goes where it lasts, whatever the
  product is called; the quiz file holds the key);
- the shared record's notes (references/sync.md) explain every field and placeholder a
  sync step prints and every sync error code, give the words the design asks for, name no
  argument of Claude Code's own tools, and SKILL.md stays small while pointing to them;
- the rules SKILL.md gained after the teaching test with simulated learners stay in it.

These tests show that the words are there, not that a tutor acts on them: tools/teaching_check
plays whole conversations with a model for that.

Standard library only.
"""

import ast
import glob
import importlib.util
import os
import re
import sys
import unittest

import _paths

SKILL_DIR = _paths.SKILL_DIR
PLUGIN_DIR = _paths.PLUGIN_DIR
if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from test_hardening import code_names, codes_in, engine_files, error_sites, parse  # noqa: E402

REPLIES = os.path.join(_paths.DESIGN_DIR, "REPLIES.md")       # the reply contract, with every error code


def _engine():
    spec = importlib.util.spec_from_file_location("etta_cli_for_docs",
                                                  os.path.join(_paths.SCRIPTS_DIR, "etta.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _package_tool():
    spec = importlib.util.spec_from_file_location("etta_package_for_docs",
                                                  os.path.join(_paths.TOOLS_DIR, "package.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read(path):
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def doc_paths():
    paths = [os.path.join(SKILL_DIR, "SKILL.md"), os.path.join(PLUGIN_DIR, "README.md")]
    paths += sorted(glob.glob(os.path.join(SKILL_DIR, "references", "*.md")))
    paths += sorted(glob.glob(os.path.join(PLUGIN_DIR, "commands", "*.md")))
    paths += sorted(glob.glob(os.path.join(PLUGIN_DIR, "agents", "*.md")))
    return paths


def docs():
    return {os.path.relpath(path, PLUGIN_DIR): read(path) for path in doc_paths()}


def code_spans(text):
    """Inline code spans and the lines of fenced blocks."""
    spans = []
    for block in re.findall(r"```[^\n]*\n(.*?)```", text, re.DOTALL):
        spans.extend(line for line in block.split("\n") if line.strip())
    without_blocks = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    spans.extend(re.findall(r"`([^`\n]+)`", without_blocks))
    return spans


def parser_tree():
    """{command: (option strings, {action: option strings} or None)} from the engine's parser."""
    import argparse
    parser = _engine().build_parser()
    commands = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))
    tree = {}

    def options(sub):
        return {opt for action in sub._actions for opt in action.option_strings}

    for name, sub in commands.choices.items():
        groups = [a for a in sub._actions if isinstance(a, argparse._SubParsersAction)]
        actions = None
        if groups:
            actions = {act: options(parser_) for act, parser_ in groups[0].choices.items()}
        tree[name] = (options(sub), actions)
    return tree


class CommandsAndFlags(unittest.TestCase):
    """Every `ETTA <command> [<action>] --flag` the instructions show is one the engine takes."""

    def test_every_command_action_and_flag_exists(self):
        tree = parser_tree()
        wrong = []
        for rel, text in docs().items():
            for span in code_spans(text):
                words = span.split()
                if words and words[0] == "ETTA":
                    words = words[1:]
                elif words[:2] == ["python3", "-B"]:
                    continue                               # the full form, shown once
                if not words or words[0] not in tree:
                    continue
                command, rest = words[0], words[1:]
                allowed, actions = tree[command]
                if actions is not None and rest and re.match(r"^[a-z]+$", rest[0]):
                    if rest[0] not in actions:
                        wrong.append("%s: %r has no action %r" % (rel, command, rest[0]))
                        continue
                    allowed = allowed | actions[rest[0]]
                for flag in re.findall(r"(?<![\w-])(--[a-z][a-z-]*)", " ".join(rest)):
                    if flag not in allowed and flag not in ("--home", "--now"):
                        wrong.append("%s: `%s` - %s does not take %s" % (rel, span, command, flag))
        self.assertEqual(wrong, [])

    def test_every_etta_span_names_a_command_the_engine_has(self):
        # The check above skips a span whose first word is not a command, so a span such as
        # `ETTA mistakes` would pass unnoticed before the engine had that command. A span
        # written with ETTA in front must name a real command (or a placeholder in <>).
        tree = parser_tree()
        wrong = []
        for rel, text in docs().items():
            for span in code_spans(text):
                words = span.split()
                if len(words) > 1 and words[0] == "ETTA" and words[1] not in tree and not words[1].startswith("<"):
                    wrong.append("%s: `%s`" % (rel, span))
        self.assertEqual(wrong, [])

    def test_never_tells_the_tutor_to_pass_now(self):
        tree = parser_tree()
        for rel, text in docs().items():
            for span in code_spans(text):
                words = span.split()
                if words[:1] == ["ETTA"] or (words and words[0] in tree):
                    self.assertNotIn("--now", span, "%s shows --now (tests only): %s" % (rel, span))

    def test_learner_words_for_name_and_goal_go_in_a_file(self):
        # `set name Sam` is refused with E_USAGE (learner words travel in files); only
        # `set name --file <file>` works.
        for rel, text in docs().items():
            for span in code_spans(text):
                match = re.search(r"\bset (name|goal) (?!--file)\S", span)
                self.assertIsNone(match, "%s shows %r with the text inline" % (rel, span))


class ErrorCodes(unittest.TestCase):
    ENGINE_CODES = None
    RAISED = None           # C160: the codes an EttaError is built with, read from the source

    @classmethod
    def setUpClass(cls):
        codes = set()
        for path in glob.glob(os.path.join(_paths.SCRIPTS_DIR, "**", "*.py"), recursive=True):
            codes.update(re.findall(r"[\"'](E_[A-Z_]+)[\"']", read(path)))
        cls.ENGINE_CODES = codes
        # ENGINE_CODES holds every quoted code anywhere in the engine, a table or a comparison
        # included, so a code left only in such a place would still count as the engine's.
        # RAISED holds only what an error is built with. E_INTERNAL is built by etta.run itself.
        cls.RAISED = set().union(*[found for _, found, _ in error_sites()]) | {"E_INTERNAL"}

    def test_the_codes_read_from_the_source_are_the_engines_own(self):
        self.assertGreater(len(self.RAISED), 60)
        self.assertEqual(sorted(code for code in self.RAISED if not re.match(r"E_[A-Z_]+$", code)), [])
        self.assertEqual(sorted(self.RAISED - self.ENGINE_CODES), [])

    def test_every_code_the_instructions_name_is_built_into_an_error(self):
        wrong = []
        for rel, text in docs().items():
            wrong += ["%s: %s" % (rel, code) for code in set(re.findall(r"\bE_[A-Z_]+\b", text)) - self.RAISED]
        self.assertEqual(sorted(wrong), [])

    def test_the_replays_tables_name_only_codes_the_engine_raises(self):
        # C160: the replay of a sitting decides by code what a refused step means. A code
        # renamed where it is raised would have left its old name in these tables unnoticed.
        from ettalib import replay
        self.assertGreater(len(replay._STOP_CODES), 4)
        self.assertGreater(len(replay.QUIZ_REFUSALS), 8)
        self.assertEqual(sorted(set(replay._STOP_CODES) - self.RAISED), [])
        self.assertEqual(sorted(set(replay.QUIZ_REFUSALS) - self.RAISED), [])

    def test_every_code_the_engine_compares_an_error_with_is_one_it_raises(self):
        names, compared = code_names(), {}
        for path in engine_files():
            for node in ast.walk(parse(path)):
                if not isinstance(node, ast.Compare):
                    continue
                sides = [node.left] + list(node.comparators)
                if any(isinstance(side, ast.Attribute) and side.attr == "code" for side in sides):
                    for side in sides:
                        for code in codes_in(side, names):
                            compared.setdefault(code, os.path.basename(path))
        self.assertGreater(len(compared), 8)
        self.assertEqual({code: where for code, where in compared.items() if code not in self.RAISED}, {})

    def test_the_contract_lists_every_code_and_no_other(self):
        # C160: errors.py promises a stable code; docs/design/REPLIES.md is where they are listed.
        table = [line for line in read(REPLIES).split("### The codes", 1)[1].splitlines() if line.startswith("|")]
        listed = re.findall(r"`(E_[A-Z_]+)`", "\n".join(table))
        self.assertEqual(sorted(code for code in set(listed) if listed.count(code) > 1), [], "listed twice")
        self.assertEqual(sorted(self.RAISED - set(listed)), [], "raised and not listed")
        self.assertEqual(sorted(set(listed) - self.RAISED), [], "listed and not raised")

    def test_every_code_named_is_one_the_engine_raises(self):
        wrong = []
        for rel, text in docs().items():
            for code in set(re.findall(r"\bE_[A-Z_]+\b", text)):
                if code not in self.ENGINE_CODES:
                    wrong.append("%s: %s" % (rel, code))
        self.assertEqual(sorted(wrong), [])

    def test_codes_the_tutor_must_act_on_are_in_the_table(self):
        # The codes whose right response is not obvious from the fix alone, including those
        # added after review (E_BUSY, E_ANSWERS_IN, E_TESTOUT_LIMIT, E_TESTOUT_TOO_FAR,
        # E_PENDING_CORRUPT, E_BAD_JUDGMENT, E_STATE_UNRECOVERABLE, E_UNKNOWN_QUIZ), and the
        # three shared record codes whose response is to stop or to read alone
        # (E_SYNC_WRONG_RECORD, E_SYNC_NEWER_FORMAT, E_SYNC_TOO_LARGE).
        table = read(os.path.join(SKILL_DIR, "SKILL.md")).split("## When things go wrong", 1)[1]
        for code in ("E_BUSY", "E_ANSWERS_IN", "E_TESTOUT_LIMIT", "E_TESTOUT_TOO_FAR", "E_PENDING_CORRUPT",
                     "E_BAD_JUDGMENT", "E_STATE_UNRECOVERABLE", "E_UNKNOWN_QUIZ",
                     "E_STALE_QUIZ", "E_USAGE", "E_LOCKED", "E_QUIZ_PENDING", "E_INTERNAL",
                     "E_SYNC_WRONG_RECORD", "E_SYNC_NEWER_FORMAT", "E_SYNC_TOO_LARGE"):
            self.assertIn(code, self.ENGINE_CODES)
            self.assertRegex(table, r"\|[^\n]*`%s`[^\n]*\|" % code, "%s is not in SKILL.md's table" % code)


class FrontMatter(unittest.TestCase):
    def test_every_front_matter_is_plain_yaml(self):
        # commands/progress.md once had an unquoted ": " in its description, which a strict
        # YAML reader refuses.
        self.assertEqual(_package_tool().frontmatter_problems(PLUGIN_DIR), [])

    def test_skill_description_limits(self):
        text = read(os.path.join(SKILL_DIR, "SKILL.md"))
        description = re.search(r"^description: (.*)$", text, re.MULTILINE).group(1)
        self.assertLessEqual(len(description), 1024)
        self.assertNotRegex(description, r"[<>]")
        self.assertLess(text.count("\n"), 500)


class EngineNotes(unittest.TestCase):
    """engine.md states the rules the engine gained after review, with constants.py's values
    (test_hardening checks that every number in it is a constant)."""

    def test_rules_added_after_review_are_stated(self):
        from ettalib import constants as C
        text = " ".join(read(os.path.join(SKILL_DIR, "references", "engine.md")).split())
        for phrase in (
                "a share of %d or more questions passes with %d wrong answer"
                % (C.MIXED_SHARE_MIN_QUESTIONS, C.MIXED_SHARE_SLIPS),        # a mixed share allows a slip
                "At most %d test-out per concept per local day" % C.TESTOUTS_PER_DAY,   # test-out limit
                "At most %d check a day" % C.CHECKS_PER_SESSION,               # checks are a daily limit
                "the check comes alone",                                       # never a lesson without it
                "completed by a quiz",                                         # milestone
                # a milestone slip halves the interval (the owner's decision; it used to reset it)
                "review interval by %s, halving it (never below %d day)"
                % (C.MILESTONE_SLIP_INTERVAL_FACTOR, C.INTERVAL_MIN),
                "within the goal plus %d minutes" % C.REVIEW_MINUTES,          # one more review
                "away with more than half the goal",                           # catch-up
                "does not add to the pass streak",                             # same-day pass
                "never a concept that rests on a later subject",               # capstone credit
                "its last quiz was a pass and its mastery is %d%% or more"
                % round(C.THROTTLE_HELD_MASTERY * 100),                        # who loads the throttle
                "the throttle exists for genuinely weak ones",
                # the weekly new-topic rule, in the owner's terms
                "no lesson has been started or finished in the last %d days" % C.WEEKLY_NEW_AFTER_DAYS,
                "at least %d%% of at least %d quizzes" % (round(C.WEEKLY_NEW_PASS_SHARE * 100),
                                                         C.WEEKLY_NEW_MIN_QUIZZES),
                "the newest %d quizzes kept per concept" % C.RECENT_QUIZZES_KEPT,
                # the weekly rule is steady through the day
                "as it stood at the start of the learner's day",
                "those taken in the %d days before today" % C.WEEKLY_NEW_AFTER_DAYS,
                "never in catch-up",
                "the weak topics that hold new material back may be passing only about half the time",
                # no daily limit on quizzes; advice after two misses on one day
                "No daily limit on quizzes",
                "the plan offers %d short retry that day" % C.RETRIES_OFFERED_PER_DAY,
                # the advice comes in the second miss's own result as well as in the brief
                "and the concept's brief advise re-teaching it from a different angle, a break, or switching",
                # urgent reviews by time waited; the milestone priced
                "the one that has waited longest first",
                "the plan prices it at %d minutes a concept" % C.MILESTONE_MINUTES_PER_CONCEPT):
            self.assertIn(phrase, text)

    def test_the_daily_quiz_limit_is_gone_from_the_instructions(self):
        # The owner removed the daily limit on quizzes: no instruction may tell the tutor
        # that a quiz will be refused for being one too many today.
        for rel, text in docs().items():
            self.assertNotIn("E_RETRY_LIMIT", text, rel)
            self.assertNotIn("one more quiz a day", " ".join(text.split()).lower(), rel)


class Onboarding(unittest.TestCase):
    def test_step_references_name_the_step(self):
        # "create the home (step 3)" once pointed at the welcome questions.
        text = read(os.path.join(SKILL_DIR, "references", "onboarding.md"))
        headings = dict(re.findall(r"^## (\d+)\. (.+)$", text, re.MULTILINE))
        found = re.findall(r"([A-Za-z][A-Za-z ]+?) \(step (\d+)", text)
        self.assertTrue(found, "onboarding.md refers to no step by number")
        for phrase, number in found:
            self.assertIn(number, headings, phrase)
            self.assertIn(" ".join(phrase.lower().split()[-3:]), headings[number].lower(),
                          "%r (step %s) is under %r" % (phrase, number, headings[number]))


class ExplainItAnotherWay(unittest.TestCase):
    """The desktop apps had an always-visible "I don't get it" button; the plugin has the
    same explanation ladder, so the learner is told, once and early in the first lesson,
    that they can ask."""

    def test_the_first_lesson_tells_the_learner_they_can_say_i_dont_get_it(self):
        onboarding = read(os.path.join(SKILL_DIR, "references", "onboarding.md"))
        step = " ".join(onboarding.split("## 7. First lesson", 1)[1].split("\n## ", 1)[0].split())
        skill = read(os.path.join(SKILL_DIR, "SKILL.md"))
        new_concept = " ".join(skill.split("### A new concept", 1)[1].split("\n### ", 1)[0].split())
        for name, text in (("onboarding.md step 7", step), ("SKILL.md, a new concept", new_concept)):
            self.assertIn('say "I don\'t get it" at any point', text, name)
            self.assertIn("explain it a different way each time", text, name)
            self.assertIn("a specific question gets a direct answer", text, name)
            self.assertIn("first lesson", text, name)
        teaching = read(os.path.join(SKILL_DIR, "references", "teaching.md"))
        self.assertIn("## The explanation ladder", teaching)


class Decisions(unittest.TestCase):
    def test_a_check_comes_alone_rather_than_being_skipped(self):
        # A new concept is never planned without its check.
        skill = read(os.path.join(SKILL_DIR, "SKILL.md"))
        teaching = read(os.path.join(SKILL_DIR, "references", "teaching.md"))
        for name, text in (("SKILL.md", skill), ("teaching.md", teaching)):
            self.assertNotIn("no room for the check", text, name)
            self.assertNotIn("leave no room for one", text, name)
            self.assertNotIn("offer the new concept without it", text, name)
        self.assertIn('"alone": true', skill)
        self.assertIn("next sitting", skill.split("### Checks", 1)[1].split("\n## ", 1)[0])

    def test_the_prerequisite_check_comes_before_lesson_start(self):
        # C086: a lesson the learner has started never locks, so `lesson start` before the
        # check of a placed prerequisite let a lesson with nothing taught escape the lock a
        # failed check applies. The step has the check first, and the brief's note says so.
        step = skill_section("### A new concept").split(" 2. Teach", 1)[0]
        self.assertIn("`check_first`", step)
        self.assertLess(step.index("`check_first`"), step.index("ETTA lesson start"))
        self.assertIn("before `ETTA lesson start`", step)

    def test_the_key_of_a_test_out_is_checked_again_before_the_sheet_is_presented(self):
        # C026: an answer that matches a wrong key is credited and nothing notices, and a
        # test-out places topics that will never be taught. Ordinary quizzes are left alone.
        quizzes = " ".join(read(os.path.join(SKILL_DIR, "references", "quizzes.md")).split())
        rule = [line for line in read(os.path.join(SKILL_DIR, "references", "quizzes.md")).splitlines()
                if line.startswith("- **A test-out's key is checked twice")]
        self.assertEqual(len(rule), 1)
        for words in ("before you present the sheet", "without looking at your key", "`answer-checker`",
                      "`quiz discard`", "seal it again", "An ordinary quiz does not need this"):
            self.assertIn(words, rule[0])
        self.assertIn("Check a test-out's key again before presenting",
                      skill_section("### The quiz protocol"))
        agent = " ".join(read(os.path.join(PLUGIN_DIR, "agents", "answer-checker.md")).split())
        self.assertIn("before a test-out is presented", agent)
        self.assertIn("not_given", agent.split("learner_answer_is:", 1)[1].split("key_is:", 1)[0])
        self.assertIn("A test-out's key is checked twice", quizzes)

    def test_a_capstone_test_out_leaves_later_subjects_for_later(self):
        # No quantum statistics in a thermodynamics test-out; nothing waiting for a later
        # subject is credited.
        quizzes = read(os.path.join(SKILL_DIR, "references", "quizzes.md"))
        onboarding = read(os.path.join(SKILL_DIR, "references", "onboarding.md"))
        teaching = read(os.path.join(SKILL_DIR, "references", "teaching.md"))
        self.assertNotIn("include a quantum-statistics question", quizzes)
        self.assertNotIn("places those quantum concepts", quizzes)
        self.assertNotIn("in any subject", quizzes)
        self.assertNotIn("reaches forward into quantum mechanics", onboarding)
        self.assertNotIn("would place the quantum concepts", teaching)
        for name, text in (("quizzes.md", quizzes), ("onboarding.md", onboarding)):
            self.assertIn("leave_out", text, name)

    def test_the_record_goes_where_it_lasts(self):
        # Durability depends on where Claude Code runs, not on its name.
        skill = read(os.path.join(SKILL_DIR, "SKILL.md"))
        onboarding = read(os.path.join(SKILL_DIR, "references", "onboarding.md"))
        self.assertNotIn("durable (Claude Code)", skill)
        for name, text in (("SKILL.md", skill), ("onboarding.md", onboarding)):
            self.assertRegex(text, r"Claude Code on the web or in (any|a) cloud session", name)

    def test_the_quiz_file_is_known_to_hold_the_key(self):
        # Some hosts show a written file to the learner; the tutor must know that.
        quizzes = read(os.path.join(SKILL_DIR, "references", "quizzes.md"))
        section = quizzes.split("## The quiz file", 1)[1].split("\n## ", 1)[0]
        self.assertIn("answer key", section)
        self.assertRegex(section, r"before (you )?present")

    def test_no_desktop_prototypes(self):
        # Nobody used the desktop prototypes: nothing offers or names them.
        for rel, text in docs().items():
            for word in ("desktop app", "Astrolabe", "import-etta", "import-astrolabe", "Tauri"):
                self.assertNotIn(word, text, rel)


class WorkedQuizExample(unittest.TestCase):
    """C097: quizzes.md shows one written question, one answer to it and one judgment of
    that answer. They are what a tutor copies, so they must obey the rules beside them: a
    wrong final answer stays under the passing score and is kept as a mistake."""

    @classmethod
    def setUpClass(cls):
        from ettalib import constants, grading
        cls.passing_score = constants.FREE_RESPONSE_PASS
        cls.grading = grading
        cls.text = read(os.path.join(SKILL_DIR, "references", "quizzes.md"))
        cls.question = [q for q in cls.example("## The quiz file") if q["type"] == "free_response"][0]
        cls.points = [(int(count), what) for count, what
                      in re.findall(r"(\d+) points?: ([^.]+)\.", cls.question["rubric"])]
        cls.total = sum(count for count, _ in cls.points)
        cls.answer = cls.example("## Collecting answers")["answers"]["q3"]
        cls.judgments = cls.example("## The judgments file")["judgments"]

    @classmethod
    def example(cls, heading):
        """The first fenced JSON example of one section of quizzes.md."""
        import json
        section = cls.text.split("\n" + heading + "\n", 1)[1].split("\n## ", 1)[0]
        return json.loads(section.split("```json\n", 1)[1].split("```", 1)[0])

    def points_for(self, word):
        found = [count for count, what in self.points if what.startswith("finds the " + word)]
        self.assertEqual(len(found), 1, "the example rubric has no single point for the " + word)
        return found[0]

    def test_the_rule_states_the_engines_passing_score(self):
        self.assertIn("weighted so that a wrong final answer cannot reach %s." % self.passing_score, self.text)
        self.assertIn("%s or above counts as right." % self.passing_score, self.text)

    def test_the_example_rubric_has_a_point_for_each_thing_asked(self):
        # "Find the fee and the rate, showing your reasoning."
        self.assertIn("Find the fee and the rate, showing your reasoning.", self.question["prompt"])
        self.assertGreater(self.points_for("rate"), 0)
        self.assertGreater(self.points_for("fee"), 0)
        self.assertTrue(any("reasoning" in what for _, what in self.points))
        # every sentence of the rubric is one enumerated point
        self.assertEqual(len(self.points), self.question["rubric"].count(". ") + 1)

    def test_the_example_rubric_keeps_a_wrong_final_answer_under_the_passing_score(self):
        for word in ("rate", "fee"):
            best = (self.total - self.points_for(word)) / self.total   # everything else right
            self.assertLess(best, self.passing_score,
                            "an answer with the wrong %s can score %.2f, which counts as right" % (word, best))

    def test_the_example_judgment_grades_the_example_answer_by_the_example_rubric(self):
        # The answer has the rate right and the fee wrong, and the judgment says so.
        right_fee = re.search(r"finds the fee \((\d+)\)", self.question["rubric"]).group(1)
        given_fee = re.search(r"fee is (\d+)", self.answer).group(1)
        self.assertNotEqual(given_fee, right_fee)
        judgment = self.judgments["q3"]
        self.assertIn("fee", judgment["feedback"])
        self.assertEqual(judgment["score"], round((self.total - self.points_for("fee")) / self.total, 2))
        result = self.grading.apply_judgment(self.question, None, judgment)
        self.assertEqual(result["verdict"], "incorrect")
        self.assertTrue(result["pattern"])
        self.assertTrue(result["note"])

    def test_every_wrong_answer_in_the_example_judgments_is_kept_as_a_mistake(self):
        # "Every answer that ends up wrong gets an error_pattern and a one-line note."
        for qid, judgment in sorted(self.judgments.items()):
            if judgment.get("override") == "correct" or judgment.get("verdict") == "correct":
                continue
            if "score" in judgment and judgment["score"] >= self.passing_score:
                continue
            with self.subTest(question=qid):
                self.assertTrue(judgment.get("error_pattern"))
                self.assertTrue(judgment.get("note"))


def skill_section(heading):
    """The text of one SKILL.md section, up to the next heading of the same or a higher
    level, with its whitespace collapsed so a rewrapped line still matches."""
    text = read(os.path.join(SKILL_DIR, "SKILL.md"))
    marker = "\n" + heading + "\n"
    if marker not in text:
        raise AssertionError("SKILL.md has no section headed %r" % heading)
    body = text.split(marker, 1)[1]
    level = len(heading.split(" ", 1)[0])
    end = re.search(r"\n#{1,%d} " % level, body)
    if end:
        body = body[:end.start()]
    return " ".join(body.split())


class RulesAddedAfterTheTeachingTest(unittest.TestCase):
    """Rules SKILL.md gained after the test with simulated learners, so a later edit cannot
    drop them: each engine command in a call of its own, a host's refusal of one call is not
    a broken engine, no teaching or example answers beside an open quiz, every quiz review
    asks which answers were guesses, honesty about the conversation itself, every direct
    question answered, and a ten-question sheet is one message, not two."""

    def test_each_engine_command_runs_in_a_call_of_its_own(self):
        self.assertIn("in a call of its own", skill_section("## Running the engine"))

    def test_a_refusal_from_the_host_is_not_a_broken_engine(self):
        self.assertIn("A refusal from the host", skill_section("## When things go wrong"))

    def test_the_tutor_is_honest_about_the_conversation_and_answers_every_question(self):
        voice = skill_section("## Voice")
        self.assertIn("what was said in this conversation", voice)
        self.assertIn("Answer every direct question", voice)

    def test_nothing_is_taught_or_hinted_beside_an_open_quiz(self):
        rules = skill_section("## Ground rules, and why")
        self.assertIn("no example answers", rules)
        self.assertIn("no teaching beside the sheet", rules)

    def test_every_quiz_review_asks_which_answers_were_guesses(self):
        self.assertIn("Any of those a guess?", skill_section("### The quiz protocol"))

    def test_a_stated_guess_is_gone_over_keeps_its_credit_and_leaves_a_note_when_it_shows_a_gap(self):
        # C038 (the owner's decision): a right answer the learner says was a guess keeps full
        # credit; when going over it shows they cannot do it, a note is saved, on any quiz.
        text = read(os.path.join(SKILL_DIR, "references", "quizzes.md"))
        reviewing = " ".join(text.split("\n## Reviewing results\n")[1].split("\n## ")[0].split())
        self.assertIn("Any of those a guess?", reviewing)
        self.assertIn("keeps its credit", reviewing)
        self.assertIn("never lower or amend an answer because it was a guess", reviewing)
        self.assertIn("If going over it shows they cannot do it, save a `note`", reviewing)
        self.assertIn("on any kind of quiz", reviewing)
        self.assertIn("not a note for every guess", reviewing)
        self.assertNotIn("On a test-out or check, also save", reviewing)
        protocol = skill_section("### The quiz protocol")
        self.assertIn("go over a stated guess", protocol)
        self.assertNotIn("a stated guess is never knowing it", protocol)

    def test_a_dispute_over_a_placement_check_has_its_own_route(self):
        # C041: a placement check is never amended or relabeled, and "Amending" says what
        # to do instead, for missing credit and for credit given too generously.
        text = read(os.path.join(SKILL_DIR, "references", "quizzes.md"))
        amending = " ".join(text.split("\n## Amending\n")[1].split("\n## ")[0].split())
        self.assertIn("A placement check is never amended or relabeled", amending)
        self.assertIn("offer a test-out of that concept", amending)
        self.assertIn("teach that concept and quiz it", amending)
        self.assertIn("do not promise that a check will come", amending)
        self.assertNotIn("works on any recorded quiz still on file, and", amending)

    def test_a_ten_question_sheet_is_not_split_into_two_messages(self):
        for rel, text in docs().items():
            self.assertNotIn("two messages of five", " ".join(text.split()), rel)


class SharedRecord(unittest.TestCase):
    """The tutor's notes on the shared record (references/sync.md and SKILL.md) agree with
    what the sync commands print and with the words the design asks for (SYNC.md, section 6)."""

    SLUG = "5f0c2a1e-0000-4000-8000-00000000e77a"

    @classmethod
    def setUpClass(cls):
        cls.sync = read(os.path.join(SKILL_DIR, "references", "sync.md"))
        cls.skill = read(os.path.join(SKILL_DIR, "SKILL.md"))
        cls.engine = read(os.path.join(SKILL_DIR, "references", "engine.md"))
        cls.storage = read(os.path.join(SKILL_DIR, "references", "storage.md"))

    def steps(self):
        """One step of each kind, as `sync next` prints it for Claude Code (the fullest form)."""
        from ettalib import syncsteps
        documents = [{"path": "etta/rec1/p/head", "from_file": os.path.abspath(os.sep + "head.json"),
                      "expect_version": 3, "sha256": "0" * 64},
                     {"path": "etta/rec1/p/a1", "from_file": os.path.abspath(os.sep + "a1.json"),
                      "expect_version": syncsteps.NEW, "sha256": "1" * 64}]
        return [syncsteps.list_step(self.SLUG, "etta", cursor="next-page"),
                syncsteps.query_step(self.SLUG, "etta/rec1/p", [["k", "==", "a1"]]),
                syncsteps.get_step(self.SLUG, "etta/rec1/p/head"),
                syncsteps.write_step(self.SLUG, documents),
                syncsteps.wait_step(),
                syncsteps.say_step("Some words."),
                syncsteps.ready_step()]

    def test_skill_points_to_the_notes_and_stays_small(self):
        # SKILL.md is read at the start of every sitting: the shared record added about 1.2 KB
        # to it, and the rest lives in references/sync.md. The rules added after the teaching
        # test with simulated learners took about 5 KB more.
        self.assertIn("`references/sync.md`", self.skill)
        self.assertLess(len(self.skill.split("\n")), 500)
        self.assertLessEqual(len(self.skill.encode("utf-8")), 38000)

    def test_the_shared_record_is_raised_only_when_the_learner_asks(self):
        for name, text in (("SKILL.md", self.skill), ("sync.md", self.sync)):
            self.assertTrue(re.search(r"only (if|when) the learner asks", text),
                            "%s does not say to raise the shared record only when the learner asks" % name)

    def test_every_field_a_step_prints_is_explained(self):
        missing = set()
        for step in self.steps():
            for field in step:
                if field != "step" and "`%s`" % field not in self.sync:
                    missing.add(field)
            self.assertIn("**`%s`**" % step["step"], self.sync)
        self.assertEqual(sorted(missing), [])

    def test_every_placeholder_a_step_prints_is_explained(self):
        from ettalib import syncsteps
        missing = set()
        for step in self.steps():
            for field in ("then", "if_more", "if_nothing", "if_refused", "if_no_reply"):
                for placeholder in re.findall(r"<[^<>]+>", step.get(field, "")):
                    words = placeholder.split(" for ")[0] if "the version" in placeholder else placeholder
                    if words.rstrip(">") not in self.sync:
                        missing.add(placeholder)
        self.assertEqual(sorted(missing), [])
        for command in (syncsteps.IF_NOTHING_SAVED, syncsteps.IF_NO_REPLY):
            self.assertNotIn("<", command)

    def test_no_argument_of_claude_codes_own_tools_is_named(self):
        # In a chat the step leaves out Claude Code's tool and its arguments, and the notes
        # describe each operation in words that fit any tool.
        for name, text in (("SKILL.md", self.skill), ("sync.md", self.sync)):
            for word in ("ifVersion", "idempotencyKey", "as_file", "file_path"):
                self.assertNotIn(word, text, name)

    def test_every_sync_error_code_is_explained(self):
        codes = set()
        for path in glob.glob(os.path.join(_paths.SCRIPTS_DIR, "**", "*.py"), recursive=True):
            codes.update(re.findall(r"[\"'](E_SYNC_[A-Z_]+)[\"']", read(path)))
        self.assertIn("E_SYNC_WRONG_RECORD", codes)
        self.assertEqual(sorted(code for code in codes if "`%s`" % code not in self.sync), [])

    def test_the_words_the_design_asks_for_are_given(self):
        for words in (
                "Have you used Etta before, on any device?",
                "Do you have your Etta record link? It's the page called 'Etta learner record' in your artifacts.",
                "Have you used Etta on another device or in a Claude chat?",
                "Today's work is saved on this computer; it will join your shared record next time you study "
                "in Claude Code.",
                "This chat's workspace was reset. Your record is safe up to",
                "Your record was last saved by a newer version of Etta than the one in this chat",
                "This folder belongs to a different learner's record, so I haven't touched either.",
                "Are you still in the middle of a session on your other device?",
                "Please keep that page private: don't share or publish it.",
                "Loading your record"):
            self.assertIn(words, self.sync)

    def test_the_page_is_never_shared_and_a_whole_copy_is_offered_monthly(self):
        self.assertIn("Never share or publish the record's page", self.sync)
        section = self.sync.split("## The monthly copy", 1)[1].split("\n## ", 1)[0]
        for words in ("`ETTA export`", "`ETTA sync status`", "`last_whole_export`", "`offer_due`"):
            self.assertIn(words, section)

    def test_saving_comes_before_the_result_and_says_nothing_when_it_works(self):
        # The result goes in the message that ends the turn, after the save: on some hosts text
        # written between tool calls never reaches the learner, so a score given before the
        # save could be lost.
        for name, text in (("SKILL.md", self.skill), ("sync.md", self.sync)):
            self.assertTrue(re.search(r"(?i)then give the (learner the )?result", text),
                            "%s does not say to save and then give the result" % name)
            self.assertIsNone(re.search(r"(?i)give the (learner the )?result first|first give the (learner the )?result",
                                        text), "%s still says to give the result before saving" % name)
            self.assertTrue(re.search(r"(?i)say nothing (about saving )?when (saving|it) works", text),
                            "%s does not say to stay silent when saving works" % name)

    def test_exports_are_zip_files(self):
        # Since export version 4 an export is a zip; a .json export is only an older one.
        self.assertIn("`exports/etta-export-<date>.zip`", self.storage)
        for rel, text in docs().items():
            for line in text.split("\n"):
                if "etta-export-<date>.json" in line:
                    self.assertIn("earlier version", line, rel)

    def test_the_replay_rules_use_the_engines_numbers(self):
        import ettalib.constants as C
        section = self.engine.split("## Work from two devices", 1)[1]
        self.assertIn("%d seconds after the newest event" % C.REPLAY_GAP_SECONDS, section)
        self.assertIn("within the last %d minutes" % C.PRESENCE_WINDOW_MINUTES, section)
        self.assertIn("the last %d study days" % C.KEPT_CORES, section)
        self.assertIn("the later change stands", section)


class PlainEnglish(unittest.TestCase):
    """The owner asked for the writing to be in plain English. Shorthand that only makes
    sense to someone who read the internal review reports must not come back into the
    shipped plugin or the design documents: review finding codes (QZ-, ENG-, REC- or INST-
    followed by a number), the lead's decision codes (L1 to L8) and abbreviations of study
    days such as "x4/wk" (write "four days a week").

    Checked: every text file of the shipped plugin except the curriculum content, where L1
    to L5 are the Lagrange points of physics, and the design documents: SPEC-2.md, SPEC.md
    and the audits and panel folders. The research folder is left out: it reports on the
    earlier apps' source files, and its L1, L3 and so on are line numbers in them."""

    PATTERNS = (
        (re.compile(r"\b(?:QZ|ENG|REC|INST)-[0-9]+\b"), "a review finding code"),
        (re.compile(r"\bL[1-8]\b"), "a lead decision code"),
        (re.compile(r"\bx ?[0-9]+ ?/ ?wk\b|\b[0-9]+ ?x ?/ ?wk\b|/ ?wk\b", re.IGNORECASE),
         "an abbreviation of days a week"),
    )
    TEXT_ENDINGS = (".md", ".py", ".json", ".txt", ".html")

    def shipped_files(self):
        content = os.path.join(SKILL_DIR, "data", "curriculum")
        found = []
        for root, dirs, files in os.walk(PLUGIN_DIR):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            if os.path.abspath(root).startswith(os.path.abspath(content)):
                continue
            found.extend(os.path.join(root, name) for name in files if name.endswith(self.TEXT_ENDINGS))
        return found

    def design_files(self):
        design = _paths.DESIGN_DIR
        specs = [os.path.join(design, "SPEC-2.md"), os.path.join(design, "SPEC.md")]
        for path in specs:
            self.assertTrue(os.path.isfile(path), "design document missing: %s" % path)
        for folder in ("audits", "panel"):
            specs.extend(sorted(glob.glob(os.path.join(design, folder, "*.md"))))
        return specs

    def test_no_review_codes_decision_codes_or_day_abbreviations(self):
        files = self.shipped_files()
        self.assertIn(os.path.join(SKILL_DIR, "SKILL.md"), files)
        found = []
        for path in files + self.design_files():
            for number, line in enumerate(read(path).split("\n"), 1):
                for pattern, what in self.PATTERNS:
                    for match in pattern.finditer(line):
                        found.append("%s:%d: %s (%s)" % (path, number, match.group(0), what))
        self.assertEqual(found, [], "\n".join(found))


if __name__ == "__main__":
    unittest.main()
