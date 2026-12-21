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
  product is called; the quiz file holds the key).

Standard library only.
"""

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

    def test_never_tells_the_tutor_to_pass_now(self):
        tree = parser_tree()
        for rel, text in docs().items():
            for span in code_spans(text):
                words = span.split()
                if words[:1] == ["ETTA"] or (words and words[0] in tree):
                    self.assertNotIn("--now", span, "%s shows --now (tests only): %s" % (rel, span))

    def test_learner_words_for_name_and_goal_go_in_a_file(self):
        # L5: `set name Sam` is refused with E_USAGE; only `set name --file <file>` works.
        for rel, text in docs().items():
            for span in code_spans(text):
                match = re.search(r"\bset (name|goal) (?!--file)\S", span)
                self.assertIsNone(match, "%s shows %r with the text inline" % (rel, span))


class ErrorCodes(unittest.TestCase):
    ENGINE_CODES = None

    @classmethod
    def setUpClass(cls):
        codes = set()
        for path in glob.glob(os.path.join(_paths.SCRIPTS_DIR, "**", "*.py"), recursive=True):
            codes.update(re.findall(r"[\"'](E_[A-Z_]+)[\"']", read(path)))
        cls.ENGINE_CODES = codes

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
        # E_PENDING_CORRUPT, E_BAD_JUDGEMENT, E_STATE_UNRECOVERABLE, E_UNKNOWN_QUIZ).
        table = read(os.path.join(SKILL_DIR, "SKILL.md")).split("## When things go wrong", 1)[1]
        for code in ("E_BUSY", "E_ANSWERS_IN", "E_TESTOUT_LIMIT", "E_TESTOUT_TOO_FAR", "E_PENDING_CORRUPT",
                     "E_BAD_JUDGEMENT", "E_STATE_UNRECOVERABLE", "E_UNKNOWN_QUIZ", "E_RETRY_LIMIT",
                     "E_STALE_QUIZ", "E_USAGE", "E_LOCKED", "E_QUIZ_PENDING", "E_INTERNAL"):
            self.assertIn(code, self.ENGINE_CODES)
            self.assertRegex(table, r"\|[^\n]*`%s`[^\n]*\|" % code, "%s is not in SKILL.md's table" % code)


class FrontMatter(unittest.TestCase):
    def test_every_front_matter_is_plain_yaml(self):
        # INST-5: commands/progress.md had an unquoted ": " in its description.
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
                % (C.MIXED_SHARE_MIN_QUESTIONS, C.MIXED_SHARE_SLIPS),        # ENG-4
                "At most %d test-out per concept per local day" % C.TESTOUTS_PER_DAY,   # QZ-4
                "At most %d check a day" % C.CHECKS_PER_SESSION,               # ENG-3 (tutor), L1
                "the check comes alone",                                       # L1
                "completed by a quiz",                                         # milestone
                "starting again from %d day" % C.INTERVAL_MIN,                 # ENG-6
                "within the goal plus %d minutes" % C.REVIEW_MINUTES,          # ENG-8
                "away with more than half the goal",                           # ENG-3
                "does not add to the pass streak",                             # ENG-2
                "never a concept that rests on a later subject",               # L2
                "its last quiz was a pass and its mastery is %d%% or more"
                % round(C.THROTTLE_HELD_MASTERY * 100),                        # throttle, option C
                "the throttle exists for genuinely weak ones"):
            self.assertIn(phrase, text)


class Onboarding(unittest.TestCase):
    def test_step_references_name_the_step(self):
        # INST-9: "create the home (step 3)" pointed at the welcome questions.
        text = read(os.path.join(SKILL_DIR, "references", "onboarding.md"))
        headings = dict(re.findall(r"^## (\d+)\. (.+)$", text, re.MULTILINE))
        found = re.findall(r"([A-Za-z][A-Za-z ]+?) \(step (\d+)", text)
        self.assertTrue(found, "onboarding.md refers to no step by number")
        for phrase, number in found:
            self.assertIn(number, headings, phrase)
            self.assertIn(" ".join(phrase.lower().split()[-3:]), headings[number].lower(),
                          "%r (step %s) is under %r" % (phrase, number, headings[number]))


class Decisions(unittest.TestCase):
    def test_a_check_comes_alone_rather_than_being_skipped(self):
        # L1: a new concept is never planned without its check.
        skill = read(os.path.join(SKILL_DIR, "SKILL.md"))
        teaching = read(os.path.join(SKILL_DIR, "references", "teaching.md"))
        for name, text in (("SKILL.md", skill), ("teaching.md", teaching)):
            self.assertNotIn("no room for the check", text, name)
            self.assertNotIn("leave no room for one", text, name)
            self.assertNotIn("offer the new concept without it", text, name)
        self.assertIn('"alone": true', skill)
        self.assertIn("next sitting", skill.split("### Checks", 1)[1].split("\n## ", 1)[0])

    def test_a_capstone_test_out_leaves_later_subjects_for_later(self):
        # L2: no quantum statistics in a thermodynamics test-out; nothing waiting for a later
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
        # INST-8: durability depends on where Claude Code runs, not on its name.
        skill = read(os.path.join(SKILL_DIR, "SKILL.md"))
        onboarding = read(os.path.join(SKILL_DIR, "references", "onboarding.md"))
        self.assertNotIn("durable (Claude Code)", skill)
        for name, text in (("SKILL.md", skill), ("onboarding.md", onboarding)):
            self.assertRegex(text, r"Claude Code on the web or in (any|a) cloud session", name)

    def test_the_quiz_file_is_known_to_hold_the_key(self):
        # QZ-6: some hosts show a written file to the learner; the tutor must know that.
        quizzes = read(os.path.join(SKILL_DIR, "references", "quizzes.md"))
        section = quizzes.split("## The quiz file", 1)[1].split("\n## ", 1)[0]
        self.assertIn("answer key", section)
        self.assertRegex(section, r"before (you )?present")

    def test_no_desktop_prototypes(self):
        # Nobody used the desktop prototypes: nothing offers or names them.
        for rel, text in docs().items():
            for word in ("desktop app", "Astrolabe", "import-etta", "import-astrolabe", "Tauri"):
                self.assertNotIn(word, text, rel)


if __name__ == "__main__":
    unittest.main()
