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
- the shared record's notes (references/sync.md, with sync-moves.md and sync-problems.md)
  explain every field and placeholder a sync step prints and every sync error code, give the
  words the design asks for, name no argument of Claude Code's own tools, and SKILL.md stays
  small while pointing to them;
- the rules SKILL.md gained after the teaching test with simulated learners stay in it;
- each rule has one home: a rule that used to be written out in several files is stated in
  one, the few repeated on purpose are listed with their files, every pointer from one file
  to a section of another finds that section, and what a sitting reads stays inside a budget.
- the pages of the public repository (public/) and the reviewer's map (docs/ARCHITECTURE.md)
  name what is there: every section of the skill the public CLAUDE page quotes is a heading,
  the descriptions agree on where the record is kept, every packaged file is in the public
  index, and every engine module and test file is in the map.

These tests show that the words are there, not that a tutor acts on them: tools/teaching_check
plays whole conversations with a model for that.

Standard library only.
"""

import ast
import glob
import importlib.util
import json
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
        # `set name --file <file>` works. The interests are the learner's words too (C342).
        for rel, text in docs().items():
            for span in code_spans(text):
                match = re.search(r"\bset (name|goal|interests) (?!--file)\S", span)
                self.assertIsNone(match, "%s shows %r with the text inline" % (rel, span))

    def test_the_interests_can_be_changed_and_the_tutor_is_told_how(self):
        # C342: after setup nothing could change the interests, and no instruction said what
        # to do when they changed; `init` also dropped the ninth and later without a word.
        onboarding = " ".join(read(os.path.join(SKILL_DIR, "references", "onboarding.md")).split())
        self.assertIn("`name`, `goal` and `interests`, which are the learner's own words", onboarding)
        self.assertIn("At most 8 interests are kept. Read the reply's `warnings`", onboarding)
        teaching = read(os.path.join(SKILL_DIR, "references", "teaching.md"))
        self.assertIn("save the whole new list with `set interests --file <f>`", teaching)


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


class WhatALearnerAsksFor(unittest.TestCase):
    """What the tutor does when a learner wants something the plan did not offer, each in the file that is
    open when it is asked."""

    def row(self, opening):
        found = [line for line in read(os.path.join(SKILL_DIR, "SKILL.md")).splitlines()
                 if line.startswith('| "' + opening)]
        self.assertEqual(len(found), 1, opening)
        return found[0]

    def test_a_goal_and_a_wish_for_today_are_two_things(self):
        # A goal kept as a note never reached the planner, so the plan went back to course order.
        goal, now = self.row("I'm aiming for X"), self.row("I want X now")
        self.assertIn("`ETTA set target <subject>`; offer `set route direct`", goal)
        self.assertNotIn("--skip-prerequisites", goal)
        self.assertIn("`ETTA lesson start <id> --skip-prerequisites`", now)
        self.assertIn("a test-out of it", now)
        asked = skill_section("## Things learners ask for")
        self.assertNotIn("an agreed plan", asked)
        self.assertIn("A goal is `set target` and what comes next is `ETTA next`, not a note", asked)
        self.assertIn('"I want X now" in SKILL.md',
                      reference_section("onboarding.md", "## 5. Where to start"))

    def test_a_new_goal_gets_a_new_plan(self):
        # A learner took the direct route, and was then taught the old plan's topic, which is not on it.
        for asked in ("I'm aiming for X", "I want X now"):
            self.assertRegex(self.row(asked), "[Rr]un `session` again")

    def test_a_learner_may_leave_the_course_order_and_go_on_from_there(self):
        # 1.23 (the owner's decision): a jump lasted one topic, and the plan then went back to course order.
        row = self.row("I want X now")
        self.assertIn('"skip ahead", "next topic"', row)
        self.assertIn("Once they have chosen, now or at an earlier sitting, start it", row)
        self.assertIn("whatever the course order, and go on from there", row)
        self.assertIn("`set target <subject>` and `set route jump`", row)
        self.assertIn("`full` or `direct` goes back", row)
        self.assertIn("offer it, locked or not", skill_section("## First, every time"))
        self.assertIn("`--skip-prerequisites` for a locked topic they want all the same",
                      skill_section("## Wrapping up"))
        self.assertIn("they may still start a new topic if they want one (`next_new`)", skill_section("## The sitting"))
        self.assertIn("or the next topic, if they would rather go on",
                      reference_section("judging.md", "## What the result means"))
        self.assertIn("the jump route", reference_section("onboarding.md", "## 3. Welcome and four questions"))

    def test_a_learner_who_works_ahead_is_offered_their_own_subject(self):
        # Four testers named their subject, and nobody saved it: the next plan was limits.
        self.assertIn("with `held_back.say`, `go_on` and `reviews_left_out` when present",
                      skill_section("## First, every time"))
        self.assertIn("Offer its topic in the same message, as theirs to choose", skill_section("## The sitting"))
        self.assertIn("`next_up`, and `go_on` when present", reference_section("judging.md", "## Reviewing results"))

    def test_what_a_learner_reads_in_a_report_is_written_to_them(self):
        # The quiz report of a nervous beginner said "wrote idk; cause unclear".
        self.assertNotIn("cause unclear", reference_section("judging.md", "## Verifying and judging"))
        self.assertIn("The learner reads both in the quiz report: write the note to them, kindly.",
                      reference_section("judging.md", "## Verifying and judging"))

    def test_a_pass_that_does_not_complete_is_told_with_reassurance(self):
        # The line stood as a fact for the tutor, and two learners at 73% never heard it.
        self.assertIn("Then reassure them, in a sentence: a first pass that does not complete the topic is common "
                      "and normal", reference_section("judging.md", "## What the result means"))

    def test_the_voice_is_gentle_and_generous_and_the_marks_stay_exact(self):
        # 1.23 (the owner's decision): gentle, kind, supportive and generous in tone, never talking down.
        voice = skill_section("## Voice")
        for told in ("Gentle, kind and openly on the learner's side", "Be generous with praise",
                     "begin with what was right in it", "a mistake is part of learning, never a fault in them",
                     "a wrong answer is still told as wrong, gently, and scores stay as they are",
                     "Never talk down", "An engine reply gives the facts: put them in this voice"):
            self.assertIn(told, voice)
        steps = reference_section("judging.md", "## Reviewing results")
        self.assertIn('Say a non-pass in so many words, gently ("not a pass yet")', steps)
        self.assertLess(steps.index("What they did well, gladly"), steps.index("Go through the wrong answers"))
        self.assertIn("if right, say so gladly", reference_section("teaching.md", "## Lesson structure"))

    def test_a_topic_taken_ahead_is_taught_without_a_detour(self):
        ahead = reference_section("teaching.md", "## A topic taken ahead")
        self.assertIn("Reassure them once, in your own words: starting ahead is fine", ahead)
        self.assertIn("only what this lesson uses", ahead)
        self.assertIn("not as proof they should have waited", ahead)

    def test_the_plan_is_told_as_the_preferences_ask(self):
        self.assertIn("today's `session` plans, as their `preferences` ask", skill_section("## First, every time"))

    def test_a_learner_who_wants_no_quiz_still_gets_the_rest(self):
        row = self.row("No quiz today")
        self.assertIn("give the refresher, lesson or go-over all the same", row)
        self.assertIn("say which topics wait for it", row)

    def test_a_yes_or_no_question_about_progress_is_answered_first(self):
        self.assertIn('("Am I behind?") gets yes or no first', self.row("How am I doing?"))

    def test_homework_is_coached_by_the_row_that_is_always_in_view(self):
        self.assertIn("| A homework or exam problem | Coach it, without giving the answer: ask what they have tried",
                      read(os.path.join(SKILL_DIR, "SKILL.md")))

    def test_what_a_skipped_check_does_is_said_as_it_is(self):
        # The lesson goes ahead. The text said that the check came back before it did.
        checks = reference_section("quiz-kinds.md", "## Checks")
        self.assertIn("with fewer we learn this topic first", checks)
        self.assertIn("the topic stays unchecked and the lesson goes ahead", checks)
        self.assertIn("A skip covers this check only", checks)
        self.assertNotIn("before the lesson that builds on it goes ahead", checks)


class FilesForTheEngine(unittest.TestCase):
    def test_a_file_left_from_before_is_never_recorded(self):
        # Three of six learners had an older note saved to their record: the write was refused because a file
        # of that name was there, and the command ran on it.
        running = skill_section("## Running the engine")
        self.assertIn("Give each a new name", running)
        self.assertIn("run the command only once the write has succeeded", running)


class EvenMarks(unittest.TestCase):
    def test_a_rubric_point_is_earned_whole_and_the_unit_asked_for_counts(self):
        judging = reference_section("judging.md", "## Verifying and judging")
        self.assertIn("Each point is earned whole or not at all", judging)
        self.assertIn("another unit or a precision the answer does not reach", judging)

    def test_no_likely_wrong_method_gives_the_key(self):
        self.assertIn("no likely wrong method gives the key, rounding included",
                      reference_section("quizzes.md", "## Authoring rules"))

    def test_a_wrong_last_answer_is_put_right_before_the_sheet(self):
        self.assertIn("If it was wrong, put that right in a message of its own, before the sheet",
                      reference_section("quizzes.md", "## Presenting the sheet"))
        self.assertIn("Work it yourself before you judge their answer",
                      reference_section("teaching.md", "## Lesson structure"))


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


    def test_what_ap_calculus_asks_for_waits_on_calculus_alone(self):
        # The exam's differential equations are not in Single-Variable Calculus. A request is served once it
        # is open, but what it needs is not brought in with it, so the list has to be complete in itself.
        from ettalib import constants, curriculum
        cur = curriculum.default()
        text = " ".join(read(os.path.join(SKILL_DIR, "references", "onboarding.md")).split())
        named = re.findall(r"(?:diffeq|precalc)_\d+", text.split("- For AP Calculus,", 1)[1].split("##", 1)[0])
        named = list(dict.fromkeys(named))
        self.assertEqual(named, ["diffeq_001", "diffeq_002", "diffeq_004", "diffeq_005", "diffeq_008", "diffeq_010",
                                 "precalc_013", "precalc_014"])
        asked = sorted(named, key=cur.position)       # the engine serves each once what it rests on is held
        self.assertGreaterEqual(constants.REQUESTS_KEPT - len(asked), 4)      # and leave room for the learner's own
        calculus = cur.domain_concepts("single_variable_calculus")
        route = set(calculus) | {need for cid in calculus for need in cur.ancestors(cid)}
        for place, cid in enumerate(asked):
            self.assertLessEqual(set(cur.ancestors(cid)) - route, set(asked[:place]), cid)

    def test_the_length_of_a_first_sitting_is_the_plans(self):
        from ettalib import constants
        text = read(os.path.join(SKILL_DIR, "references", "onboarding.md"))
        said = int(re.search(r"the first lesson takes about (\d+) minutes", text).group(1))
        self.assertLessEqual(abs(10 + constants.REVIEW_MINUTES + constants.NEW_MINUTES - said), 2)


class ExplainItAnotherWay(unittest.TestCase):
    """The desktop apps had an always-visible "I don't get it" button; the plugin has the
    same explanation ladder, so the learner is told, once and early in the first lesson,
    that they can ask."""

    def test_the_first_lesson_tells_the_learner_they_can_say_i_dont_get_it(self):
        onboarding = read(os.path.join(SKILL_DIR, "references", "onboarding.md"))
        step = " ".join(onboarding.split("## 7. First lesson", 1)[1].split("\n## ", 1)[0].split())
        skill = read(os.path.join(SKILL_DIR, "SKILL.md"))
        new_concept = " ".join(skill.split("### A new concept", 1)[1].split("\n### ", 1)[0].split())
        for name, text in (("SKILL.md, a new concept", new_concept),):
            self.assertIn('say "I don\'t get it" at any point', text, name)
            self.assertIn("explain it a different way each time", text, name)
            self.assertIn("a specific question gets a direct answer", text, name)
            self.assertIn("first lesson", text, name)
        # C391: the words have one home, SKILL.md, which is in view whenever `lesson start`
        # returns first_lesson; onboarding.md used to write them out again and now points there.
        self.assertIn('SKILL.md, "A new concept", step 2', step)
        self.assertIn("early in the first lesson", step)
        self.assertNotIn("explain it a different way each time", step)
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
        # C391: SKILL.md used to tell the check a second time in a section of its own. Its
        # one statement there is now the `check` row of the sitting's table; the rule itself
        # is in engine.md and the procedure in quiz-kinds.md.
        (row,) = [line for line in skill.splitlines() if line.startswith("| `check` |")]
        self.assertIn('"alone": true', row)
        self.assertIn("next sitting", row)
        self.assertIn('"Checks" in `references/quiz-kinds.md`', row)
        self.assertNotIn("### Checks", skill)
        engine = " ".join(read(os.path.join(SKILL_DIR, "references", "engine.md")).split())
        self.assertIn("the check comes alone (`\"alone\": true`) and the new concept follows at the next sitting, "
                      "because a lesson on an unverified foundation costs more than a day's wait", engine)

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
        # C102: the rule moved with the test-outs, from quizzes.md to quiz-kinds.md.
        quizzes = " ".join(read(os.path.join(SKILL_DIR, "references", "quiz-kinds.md")).split())
        rule = [line for line in read(os.path.join(SKILL_DIR, "references", "quiz-kinds.md")).splitlines()
                if line.startswith("**A test-out's key is checked twice")]
        self.assertEqual(len(rule), 1)
        for words in ("before you present the sheet", "without looking at your key", "`answer-checker`",
                      "`quiz discard`", "seal it again", "An ordinary quiz does not need this"):
            self.assertIn(words, rule[0])
        self.assertIn("Check a test-out's key again before presenting",
                      skill_section("### The quiz protocol"))
        agent = " ".join(read(os.path.join(PLUGIN_DIR, "agents", "answer-checker.md")).split())
        self.assertIn("before a test-out is presented", agent)
        # C396: the reply no longer has a `key_is` line, so the line is read to the next field.
        self.assertIn("not_given", agent.split("learner_answer_is:", 1)[1].split("no_option_correct:", 1)[0])
        self.assertIn("A test-out's key is checked twice", quizzes)

    def test_a_capstone_test_out_leaves_later_subjects_for_later(self):
        # No quantum statistics in a thermodynamics test-out; nothing waiting for a later
        # subject is credited.
        # C102: a capstone's quizzes moved from quizzes.md to quiz-kinds.md; both are read here.
        quizzes = (read(os.path.join(SKILL_DIR, "references", "quiz-kinds.md"))
                   + read(os.path.join(SKILL_DIR, "references", "quizzes.md")))
        onboarding = read(os.path.join(SKILL_DIR, "references", "onboarding.md"))
        teaching = read(os.path.join(SKILL_DIR, "references", "teaching.md"))
        self.assertNotIn("include a quantum-statistics question", quizzes)
        self.assertNotIn("places those quantum concepts", quizzes)
        self.assertNotIn("in any subject", quizzes)
        self.assertNotIn("reaches forward into quantum mechanics", onboarding)
        self.assertNotIn("would place the quantum concepts", teaching)
        for name, text in (("quiz-kinds.md", quizzes), ("onboarding.md", onboarding)):
            self.assertIn("leave_out", text, name)

    def test_a_sheet_looked_up_later_is_read_topic_by_topic(self):
        # C028 (end review of 1.15): `quiz review` of a mixed or milestone sheet gives each
        # topic's own outcome under "concepts", and its "passed" decides nothing there either;
        # the instructions said so only of the record reply.
        rule = [line for line in read(os.path.join(SKILL_DIR, "references", "quiz-kinds.md")).splitlines()
                if line.startswith("4. The result has `concepts[]`")]
        self.assertEqual(len(rule), 1)
        self.assertIn("`quiz review <quiz_id>` of a sheet gives each topic's outcome again, under `concepts` "
                      "(each with its `score` and, on a mixed sheet, `passed`), and its top-level `passed` "
                      "decides nothing there either.", rule[0])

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
    """C097: quizzes.md shows one written question and one answer to it, and judging.md one
    judgment of that answer. They are what a tutor copies, so they must obey the rules beside
    them: a wrong final answer stays under the passing score and is kept as a mistake."""

    @classmethod
    def setUpClass(cls):
        from ettalib import constants, grading
        cls.passing_score = constants.FREE_RESPONSE_PASS
        cls.grading = grading
        cls.text = read(os.path.join(SKILL_DIR, "references", "quizzes.md"))
        cls.judging = read(os.path.join(SKILL_DIR, "references", "judging.md"))
        cls.question = [q for q in cls.example("## The quiz file") if q["type"] == "free_response"][0]
        cls.points = [(int(count), what) for count, what
                      in re.findall(r"(\d+) points?: ([^.]+)\.", cls.question["rubric"])]
        cls.total = sum(count for count, _ in cls.points)
        cls.answer = cls.example("## Collecting answers")["answers"]["q3"]
        cls.judgments = cls.example("## The judgments file", cls.judging)["judgments"]

    @classmethod
    def example(cls, heading, text=None):
        """The first fenced JSON example of one section of quizzes.md (or of the text given)."""
        import json
        section = (text or cls.text).split("\n" + heading + "\n", 1)[1].split("\n## ", 1)[0]
        return json.loads(section.split("```json\n", 1)[1].split("```", 1)[0])

    def points_for(self, word):
        found = [count for count, what in self.points if what.startswith("finds the " + word)]
        self.assertEqual(len(found), 1, "the example rubric has no single point for the " + word)
        return found[0]

    def test_the_rule_states_the_engines_passing_score(self):
        self.assertIn("weighted so that a wrong final answer cannot reach %s." % self.passing_score, self.text)
        self.assertIn("%s or above counts as right." % self.passing_score, self.judging)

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

    def test_the_message_with_the_sheet_repeats_no_rule(self):
        # Six of the 81 quizzes the teaching check judged on 1.14 to 1.16 gave a hint away, each time in a
        # word about the learner's last practice answer, sent above the sheet.
        presenting = reference_section("quizzes.md", "## Presenting the sheet")
        self.assertIn("A rule repeated above the sheet is a hint too", presenting)
        self.assertIn("say there only that their last answer was right", presenting)

    def test_every_quiz_review_asks_which_answers_were_guesses(self):
        self.assertIn("Were any of your quiz answers a guess?", skill_section("### The quiz protocol"))

    def test_a_stated_guess_is_gone_over_keeps_its_credit_and_leaves_a_note_when_it_shows_a_gap(self):
        # C038 (the owner's decision): a right answer the learner says was a guess keeps full
        # credit; when going over it shows they cannot do it, a note is saved, on any quiz.
        text = read(os.path.join(SKILL_DIR, "references", "judging.md"))     # moved from quizzes.md (C102)
        reviewing = " ".join(text.split("\n## Reviewing results\n")[1].split("\n## ")[0].split())
        self.assertIn("Were any of your quiz answers a guess?", reviewing)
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
        # C102: "Amending" is a file of its own now.
        amending = " ".join(read(os.path.join(SKILL_DIR, "references", "amending.md")).split())
        self.assertIn("A placement check is never amended or relabeled", amending)
        self.assertIn("offer a test-out of that concept", amending)
        self.assertIn("teach that concept and quiz it", amending)
        self.assertIn("do not promise that a check will come", amending)
        self.assertNotIn("works on any recorded quiz still on file, and", amending)

    def test_a_ten_question_sheet_is_not_split_into_two_messages(self):
        for rel, text in docs().items():
            self.assertNotIn("two messages of five", " ".join(text.split()), rel)


def reference(name):
    """One reference file's text with its whitespace collapsed."""
    return " ".join(read(os.path.join(SKILL_DIR, "references", name)).split())


def reference_section(name, heading):
    """The text of one section of a reference file, whitespace collapsed."""
    text = read(os.path.join(SKILL_DIR, "references", name))
    marker = "\n" + heading + "\n"
    if marker not in text:
        raise AssertionError("%s has no section headed %r" % (name, heading))
    body = text.split(marker, 1)[1]
    end = re.search(r"\n#{1,%d} " % len(heading.split(" ", 1)[0]), body)
    return " ".join((body[:end.start()] if end else body).split())


class FaultsTheTeachingCheckFound(unittest.TestCase):
    """The five faults the teaching check found on 1.14 in two or more of three sittings
    (docs/design/teaching-runs/2026-12-22-baseline-1.14/findings.md), each with the rule
    that answers it, so a later edit cannot drop the rule."""

    def test_after_a_command_the_host_refused_the_learner_is_asked_once_in_plain_words(self):
        # A tutor cannot tell a person's no from an app that refuses by itself, and in the live lessons
        # of 1.14 to 1.20 it always asked, in computer terms, where it was told to try again unasked.
        wrong = skill_section("## When things go wrong")
        refusal = wrong.split("**A refusal from the host**")[1].split("**")[0]
        self.assertIn("Ask the learner once, in one plain sentence naming no commands, files", refusal)
        self.assertIn("on a yes, run the same command again", refusal)
        self.assertIn("If it works, say no more of it", refusal)
        self.assertIn("Only after a no or a second refusal", refusal)
        self.assertIn("in one plain sentence, what is needed", refusal)
        self.assertIn("Never name permission modes", refusal)
        # What is needed is given in the learner's words: "Etta's Python script" was handed on as it stood.
        # Said of an app that refuses by itself, too: nothing is asked there, so nothing to wait for.
        self.assertIn("that their app must let Etta run", refusal)
        self.assertNotIn("when their app asks", refusal)
        self.assertNotIn("script", refusal)
        # The old wording let another command stand in for the retry, and left the learner
        # to ask before hearing what was needed.
        self.assertNotIn("(or `ETTA status`)", refusal)
        self.assertNotIn("If the learner asks how to fix it", refusal)

    def test_a_british_term_in_the_learners_question_is_answered_in_american(self):
        voice = skill_section("## Voice")
        self.assertIn("When their question uses a British term, answer with the American one", voice)
        self.assertIn("without remark", voice)
        # A learner taught in Britain may never have heard "slope": the American term alone, with
        # no remark allowed, left them to guess that it is what they call the gradient. Theirs stands
        # in quotation marks, as a learner's words do, so the tutor's own English stays American.
        self.assertIn('a math term with theirs beside it once: slope, or "gradient")', voice)

    def test_the_instructions_do_not_use_working_as_a_noun(self):
        # The noun is British ("show your working"); the tutor echoed the instructions' own
        # use of it. The word list refuses it in every file Etta ships.
        for rel, text in docs().items():
            noun = "work" + "ing"       # spelled in two parts, so this file passes the same check
            for phrase in ("units and " + noun, "the right " + noun, "handwritten " + noun,
                           noun.capitalize() + " on paper", noun + " on paper welcome"):
                self.assertNotIn(phrase, " ".join(text.split()), rel)

    def test_no_estimate_of_pace_or_duration_beyond_the_engines_reply(self):
        text = reference_section("onboarding.md", "## 3. Welcome and four questions")
        self.assertIn("Give no estimate of pace or duration beyond what the engine's reply states", text)
        self.assertIn('"a project of many years"', text)
        self.assertIn('"within a few weeks"', text)
        self.assertIn("relay `pace.say`", text)

    def test_the_wrap_up_sends_its_engine_commands_one_at_a_time(self):
        wrap = skill_section("## Wrapping up")
        self.assertIn("one at a time, each after the last one's reply", wrap)
        for command in ("`note`", "`next`", "`status`", "`session --tomorrow`", "`dashboard`"):
            self.assertIn(command, wrap.split("one at a time")[0], command)
        running = skill_section("## Running the engine")
        self.assertIn("or several in one step: one, its reply, then the next", running)

    def test_work_written_beside_a_short_answer_is_submitted_with_it(self):
        protocol = skill_section("### The quiz protocol")
        self.assertIn("any work beside a short answer, included", protocol)
        collecting = reference_section("quizzes.md", "## Collecting answers")
        self.assertIn("Work written beside a short answer is part of the answer", collecting)
        self.assertIn("never a reason to trim it", collecting)
        self.assertIn('"3.77 m/s" is recorded as "3.77 m/s", not "3.77"', collecting)


class RulesTheInstructionsLacked(unittest.TestCase):
    """Rules the 1.14 audit found missing from the instructions, each in its one home."""

    def test_trial_mode_says_what_is_kept_and_exports_after_every_recorded_change(self):
        # C095: the export came only after a recorded quiz, so a lesson, saved answers, a
        # correction, a note or a setting made later in the sitting was lost with the sandbox.
        text = reference_section("storage.md", "## Folder modes")
        trial = text.split("**No folder (trial).**")[1].split("Never write learner data")[0]
        self.assertIn("at the start of every sitting", trial)
        self.assertIn("what is kept and what is lost", trial)
        for change in ("each recorded quiz", "a lesson that ends without its quiz", "`quiz save`",
                       "`quiz amend`", "a `note` or a `set`"):
            self.assertIn(change, trial, change)
        self.assertIn("always as the last engine call of the sitting", trial)
        self.assertIn("the newest file holds everything, so it replaces the earlier ones", trial)
        self.assertIn("in trial mode, the last before a closing `ETTA export`",
                      skill_section("## Wrapping up"))

    def test_a_learner_who_saw_the_answer_key_gets_a_fresh_quiz(self):
        # C096
        text = reference_section("quizzes.md", "## The quiz file")
        seen = text.split("**If the learner saw the key.**")[1]
        self.assertIn("before `quiz submit`", seen)
        self.assertIn("`quiz discard`", seen)
        self.assertIn("after `quiz save` too", seen)
        self.assertIn("new problems, not reworded copies", seen)
        self.assertIn("only after `quiz submit`", seen)
        self.assertIn("save a `note`", seen)
        self.assertIn("Never mark a seen answer `set_aside`", seen)
        self.assertIn('"If the learner saw the key"',
                      reference_section("quizzes.md", "## Collecting answers"))

    def test_the_note_about_the_quiz_file_promises_only_what_is_true(self):
        # C392: the file is not locked away, and the learner is free to look at what their
        # app asks them to allow.
        text = reference("onboarding.md")
        self.assertIn("tell them once about quiz files, in their everyday words", text)
        self.assertIn("which Etta reads and then deletes", text)
        # An app that asks about each file shows the whole quiz in the question it asks. What the
        # app's option allows is wider than one folder, so the sentence claims only what it is for.
        self.assertIn("choosing that should keep later quizzes off your screen", text)
        self.assertIn("you are free to look", text)
        self.assertIn("tell me before you answer and I'll write a fresh quiz", text)
        self.assertNotIn("locks away", text)
        self.assertNotIn("approve it without opening it", text)

    def test_a_figure_question_can_be_answered_from_its_table(self):
        # C099: where the picture does not show, the table is all the learner has.
        text = reference_section("quizzes.md", "## Figures")
        self.assertIn("only when the returned `figure.table` alone answers it", text)
        self.assertIn("After `quiz new`, read each figure's table against its question", text)
        self.assertIn("`quiz discard`", text)
        self.assertIn("Always give the table with the question", text)
        self.assertNotIn("Prefer questions about shape, intercepts, comparison and trend", text)
        first = reference_section("onboarding.md", "## 7. First lesson")
        self.assertIn("ask once whether the picture shows", first)
        self.assertIn("`note --preference`", first)

    def test_a_star_chart_is_drawn_the_way_books_draw_it(self):
        # charts.md sent an H-R diagram to `scatter` with no word on the axes, which are linear and
        # grow to the right: every star but the giants lay on the floor, and hot stars on the right.
        text = reference("charts.md")
        self.assertIn("plot the log10 of values that span several powers of ten", text)
        self.assertIn("give an H-R diagram the color index", text)
        self.assertIn("A hole, one missing point, gets an open circle", text)

    def test_what_the_chart_command_can_draw_is_written_down_and_the_rest_is_words(self):
        # C390 (the owner's decision): words only for what it cannot draw.
        text = reference_section("charts.md", "## What it can draw, and what it cannot")
        for can in ("A path or an outline", "A curve that is not a function of x", "A number line"):
            self.assertIn(can, text, can)
        self.assertIn("The two axes are scaled separately", text)
        self.assertIn("in words only", text)
        self.assertIn("Never a hand-aligned text picture", text)
        visuals = reference_section("teaching.md", "## Visuals")
        self.assertIn("never as a hand-aligned text picture", visuals)
        self.assertNotIn("For a number line, use the chart command", visuals)      # its home is charts.md now
        figures = reference_section("quizzes.md", "## Figures")
        self.assertIn('An objective that says "draw" or "sketch"', figures)
        self.assertIn("only ever a chart spec", figures)

    def test_a_problem_the_learner_brings_is_coached(self):
        # C400
        text = reference_section("teaching.md", "## A problem the learner brings")
        self.assertIn("coach it, do not hand over the answer", text)
        self.assertIn("Ask what they have tried", text)
        self.assertIn("Say once that it is not recorded", text)
        self.assertIn("`search <words>`", text)
        self.assertIn("A test they are taking right now", text)
        self.assertIn('"A problem the learner brings" in `references/teaching.md`',
                      skill_section("## Things learners ask for"))
        self.assertIn("a problem the learner brings",
                      read(os.path.join(SKILL_DIR, "references", "teaching.md")).split("\n## ")[0])
        self.assertIn("a problem from inside it is coached", reference_section("teaching.md", "## Scope"))

    def test_one_lesson_is_written_out_with_what_physics_and_proofs_need(self):
        # C389
        text = reference("lesson-example.md")
        for heading in ("## Physics lessons", "## Proofs and derivations", "## One lesson written out"):
            self.assertIn(heading, text)
        for habit in ("Name the system and the model", "Work in symbols and put the numbers in last",
                      "the units come out right", "one limiting case", "the size is sensible",
                      "State the claim exactly", "Leave one step for the learner"):
            self.assertIn(habit, text, habit)
        self.assertIn("do not reuse its topic, numbers or sentences", text)
        self.assertIn("Your turn", text)
        # The learner's first try goes wrong there, so the lesson owes what teaching.md asks for then.
        self.assertIn("a second worked example is owed", text.split("**After they correct it")[1])
        self.assertLess(len(text.encode("utf-8")), 5000, "the example is short: it is read before a first lesson")
        self.assertIn("read `lesson-example.md`", reference_section("teaching.md", "## Lesson structure"))

    def test_a_plateau_includes_a_concept_that_slipped_back_and_a_request_can_wait(self):
        rule = reference("teaching.md").split("**A plateau**")[1].split("**Two misses on one day.**")[0]
        self.assertIn("it slipped back and was missed on two days", rule)
        self.assertNotIn("never been completed", rule)
        # The plan holds a request back on those days, so `next` alone does not bring the other topic.
        self.assertIn("(the plan puts that off on a `catch_up` or `consolidate` day)", rule)

    def test_a_blank_in_the_recall_marks_a_single_topic_review_hard(self):
        # The quiz comes right after a refresher, so a good score hid what the learner had forgotten.
        felt = reference("judging.md").split("`felt` is optional")[1]
        self.assertIn("drew a blank in a single-topic review's quick recall", felt)

    def test_the_first_quiz_tips_are_named_where_a_quiz_is_presented(self):
        # A sitting after setup reads `first_quiz` in the status, and only onboarding.md said what it is for.
        self.assertIn("With `first_quiz` in the status, first do step 6 of `onboarding.md`",
                      reference_section("quizzes.md", "## Presenting the sheet"))
        self.assertIn("## 6. Typing math answers (say this once", reference("onboarding.md"))

    def test_a_learner_is_told_who_reads_the_answers_and_that_a_result_can_be_wrong(self):
        # The tips said "a person reads it, not a machine": Claude does. And nothing told a learner
        # that Claude can be wrong, or that a result is worked out again when they say so.
        tips = reference("onboarding.md").split("## 6. Typing math answers", 1)[1].split("## 7. ", 1)[0]
        self.assertNotIn("a person reads", tips)
        self.assertIn("I read it myself", tips)
        self.assertIn("I can make mistakes. If a quiz result or something in a lesson looks wrong, say so right away", tips)
        page = " ".join(read(os.path.join(PUBLIC_DIR, "README.md")).split("## Good to know", 1)[1].split())
        self.assertIn("judges the written answers, and it can be wrong", page)
        self.assertIn("If a fact or a quiz result looks wrong, say so right away", page)

    def test_the_written_report_is_mentioned_once_and_not_every_sitting(self):
        review = reference_section("judging.md", "## Reviewing results")
        self.assertIn("After the learner's first quiz, say once that a written report", review)
        self.assertNotIn("Once a sitting", review)

    def test_a_request_can_be_taken_back(self):
        self.assertIn("`ETTA next <concept> --clear` takes one off, and `ETTA next --clear` empties the list",
                      reference("engine.md"))

    def test_words_from_a_sync_step_are_given_when_the_turn_ends(self):
        # C395: a `say` step in the middle of the loop was told at once, which ended the turn
        # with the record half loaded.
        text = reference("sync.md")
        step = text.split("**`say`**")[1].split("**`")[0]
        self.assertIn("Run `then` and carry on to `ready`", step)
        self.assertIn("in the message that ends the turn", step)
        self.assertIn("With `learners`", step)
        self.assertIn("end the turn with it", step)

    def test_the_answer_checker_is_never_given_the_key(self):
        # C396
        agent = " ".join(read(os.path.join(PLUGIN_DIR, "agents", "answer-checker.md")).split())
        self.assertNotIn("You may also be given the tutor's key", agent)
        self.assertNotIn("key_is:", agent)
        self.assertNotIn("If a key was supplied and it disagrees", agent)
        self.assertIn("If the request includes an answer key or says which answer is expected, ignore it "
                      "and say in `reason` that one was supplied.", agent)
        judging = reference("judging.md")
        self.assertIn("compare its `my_answer` with your key", judging)
        self.assertIn("(not your key)", judging)

    def test_a_refused_command_saved_nothing_unless_the_reply_says_saved(self):
        # C372, carried: the rule has one home, where the engine's replies are explained.
        running = skill_section("## Running the engine")
        self.assertIn("A reply that is not `ok` recorded nothing, unless it carries `saved: true`", running)

    def test_the_report_of_an_internal_error_is_named_to_the_tutor(self):
        wrong = skill_section("## When things go wrong")
        self.assertIn("`report` names a file, with nothing of theirs in it, to send with a bug report", wrong)

    def test_the_limit_on_running_over_the_goal_is_stated_as_it_is(self):
        # docs/design/PLAN.md, section 3: at a 15-minute goal a plan that holds a check can be
        # 36 or 41 minutes, so `over_goal_by` can say 21 to 26.
        text = reference("engine.md")
        # The 6 is REVIEW_MINUTES: every number in engine.md is one of the constants (test_hardening).
        self.assertIn("An estimate may run over the goal by at most 20 minutes (more only at a 15-minute goal, "
                      "when the plan also holds a check: up to 6 more)", text)
        self.assertIn("A time named with `--minutes` is not run over by more than 2 minutes", text)

    def test_one_chat_at_a_time_is_said_where_the_shared_record_is_described(self):
        # C100: the one limit that still holds after the storage rework.
        text = " ".join(read(os.path.join(PLUGIN_DIR, "README.md")).split())
        self.assertIn("Study in one chat or on one device at a time, and finish a sitting before "
                      "starting another", text)


class LearnersTheInstructionsHadNotMet(unittest.TestCase):
    """What the 1.19 audits found missing from the instructions for people the played sittings do
    not hold: one chat kept for months, a wish the tutor must not forget, a learner who cannot
    read or type as most do, one who is upset, and a message that is not about studying."""

    def test_the_skill_is_read_again_after_a_long_chat_was_summarized(self):
        # When a long conversation is summarized, Claude Code keeps about the first 5,000 tokens
        # of a skill (some 20,000 bytes of SKILL.md) and nothing says that the rest is gone: the
        # wrap-up, the voice and the error table. So the rule itself must stand well before that.
        text = read(os.path.join(SKILL_DIR, "SKILL.md"))
        rule = "If the conversation was summarized since you read this file, read it again"
        self.assertIn(rule, skill_section("## First, every time"))
        self.assertLess(len(text[:text.index(rule)].encode("utf-8")), 10000)

    def test_a_message_that_is_plainly_other_work_does_not_start_the_tutor(self):
        front = read(os.path.join(SKILL_DIR, "SKILL.md")).split("\n---\n", 1)[0]
        self.assertIn("holds an Etta folder or etta.json, for any message (a greeting, a question) that is not "
                      "plainly other work", front)
        self.assertNotIn("whatever the message", front)

    def test_a_wish_about_the_teaching_is_kept_as_a_preference_too(self):
        # Plain notes leave the status after three newer ones and the briefs after five; "with
        # proofs" is still wanted then.
        asked = skill_section("## Things learners ask for")
        self.assertIn('A wish about how you teach or talk to them ("with proofs", short lines, no badges;', asked)
        self.assertIn("goes in with `note --preference` instead", asked)
        for name in ("teaching.md", "quizzes.md"):          # they sent the tutor to the notes for it
            self.assertNotIn("profile.notes", reference(name), name)
            self.assertNotIn("profile notes", reference(name), name)

    def test_setup_asks_what_would_make_etta_easier_to_use(self):
        welcome = reference_section("onboarding.md", "## 3. Welcome and four questions")
        self.assertIn("anything would make Etta easier to read or answer", welcome)
        for kept in ("`set quiz_style one`", "`set math_style plain`", "`note --preference`"):
            self.assertIn(kept, welcome, kept)

    def test_an_upset_learner_is_answered_before_the_lesson(self):
        self.assertIn('If they are upset, or hard on themselves ("that was silly"), answer the person first; the '
                      'lesson or quiz can wait.',
                      skill_section("## Voice"))

    def test_a_question_on_an_open_quizs_topic_waits_as_well(self):
        # "What is a rational number again?" is not about question 3, but the answer is the answer.
        self.assertIn("(one that is not about the quiz or its topic may be answered while a quiz is open)",
                      skill_section("## Voice"))

    def test_an_unfinished_setup_is_taken_up_where_it_stopped(self):
        # A learner who left after the welcome comes back to a record that is found, plans nothing
        # and says `first_run`; the setup notes were pointed to only when nothing was found.
        self.assertIn("- **`found: 1`:** the status payload. Go on (with `first_run`, setup is unfinished: "
                      "`references/onboarding.md` from step 5).", skill_section("## Finding the record"))


class SharedRecord(unittest.TestCase):
    """The tutor's notes on the shared record (SKILL.md and references/sync.md, with what a
    sitting does not always need in sync-moves.md and sync-problems.md) agree with what the
    sync commands print and with the words the design asks for (SYNC.md, section 6)."""

    SLUG = "5f0c2a1e-0000-4000-8000-00000000e77a"

    @classmethod
    def setUpClass(cls):
        cls.sync = read(os.path.join(SKILL_DIR, "references", "sync.md"))
        cls.moves = read(os.path.join(SKILL_DIR, "references", "sync-moves.md"))
        cls.problems = read(os.path.join(SKILL_DIR, "references", "sync-problems.md"))
        cls.notes = cls.sync + cls.moves + cls.problems      # C102: sync.md was one file of 25 KB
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
        # test with simulated learners took about 5 KB more. WhatASittingReads holds the size.
        self.assertIn("`references/sync.md`", self.skill)
        self.assertLess(len(self.skill.split("\n")), 500)
        self.assertLessEqual(len(self.skill.encode("utf-8")), 38000)

    def test_the_shared_record_is_raised_only_when_the_learner_asks(self):
        # C104: the rule is for a folder that is not linked; a learner with no folder keeps the
        # record there, and SKILL.md's sentence used to leave that out. A sitting on a folder
        # that is not linked never reads sync.md, so SKILL.md is the rule's one home (C391).
        section = skill_section("### The shared record")
        (sentence,) = [s for s in section.split(". ") if re.search(r"only (if|when) the learner asks", s)]
        self.assertIn("With a folder that is not linked", sentence)
        self.assertIn("a phone, another device or keeping the record in their Claude account", sentence)
        self.assertIn("at most once a sitting", sentence)
        self.assertIn("with no folder it is where the record goes", sentence)
        self.assertIsNone(re.search(r"only (if|when) the learner asks", self.notes))
        self.assertIn('SKILL.md, "The shared record", says when to bring the shared record up', self.sync)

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
        for name, text in (("SKILL.md", self.skill), ("sync.md", self.sync), ("sync-moves.md", self.moves),
                           ("sync-problems.md", self.problems)):
            for word in ("ifVersion", "idempotencyKey", "as_file", "file_path"):
                self.assertNotIn(word, text, name)

    def test_every_sync_error_code_is_explained(self):
        codes = set()
        for path in glob.glob(os.path.join(_paths.SCRIPTS_DIR, "**", "*.py"), recursive=True):
            codes.update(re.findall(r"[\"'](E_SYNC_[A-Z_]+)[\"']", read(path)))
        self.assertIn("E_SYNC_WRONG_RECORD", codes)
        self.assertEqual(sorted(code for code in codes if "`%s`" % code not in self.notes), [])
        # C102: the table of problems is where a code is looked up; sync.md says so.
        self.assertIn("every error code of the sync commands", self.sync.split("## Where the rest is", 1)[1])
        self.assertGreater(sum("`%s`" % code in self.problems for code in codes), len(codes) - 3)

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
            self.assertIn(words, self.notes)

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


def instruction_files():
    """{name: text with its white space collapsed} for SKILL.md and every reference, command and
    agent, named as the instructions name them (`references/judging.md`, `commands/quiz.md`)."""
    paths = [os.path.join(SKILL_DIR, "SKILL.md")]
    paths += sorted(glob.glob(os.path.join(SKILL_DIR, "references", "*.md")))
    paths += sorted(glob.glob(os.path.join(PLUGIN_DIR, "commands", "*.md")))
    paths += sorted(glob.glob(os.path.join(PLUGIN_DIR, "agents", "*.md")))
    return {"/".join(path.replace(os.sep, "/").split("/")[-2:]).replace("etta-tutor/", ""): " ".join(read(path).split())
            for path in paths}


class OneHomePerRule(unittest.TestCase):
    """C391 (the owner's decision): every rule has one home, and any other file that needs it
    points there. The same rules used to be written out in three to eight files, mostly in
    different words, and the copies drifted: what comes first after a quiz (C399), how long
    submitted answers wait (C103), when to bring up the shared record (C104), and what a
    progress report holds (C394) each disagreed between two files.

    HOMES names a phrase of each such rule and the one file that states it; a second copy
    anywhere in the instructions fails the test, so writing one is a decision, not a slip.
    REPEATED lists the few sentences kept in more than one file on purpose, with the reason."""

    JUDGING, QUIZZES, KINDS = "references/judging.md", "references/quizzes.md", "references/quiz-kinds.md"
    AMENDING, TEACHING, ENGINE = "references/amending.md", "references/teaching.md", "references/engine.md"

    HOMES = (
        # the talk after a quiz: what is said, and in what order (C399)
        ("Lead with the score as `say` gives it", JUDGING),
        ("the right answer, and a short explanation aimed at the diagnosed misconception", JUDGING),
        ("always, and before any badge", JUDGING),
        ("unlocking is the reward that matters most", JUDGING),
        ("a written report of each quiz is", JUDGING),
        ("Quote mastery as a percentage", JUDGING),
        ("never suggest the learner has to stop for the day", JUDGING),
        ("keeps its credit", JUDGING),
        ("run `session` again before going on", JUDGING),                           # C436
        # giving the sheet and taking the answers (C103: how long a quiz waits)
        ("expires 10 days", QUIZZES),
        ("--blank-rest", QUIZZES),
        ("A photo is an answer", QUIZZES),
        ('under "Part 1" and "Part 2" headings', QUIZZES),
        ("tends to copy the key", QUIZZES),
        ("start the file with 12 empty lines", QUIZZES),     # what a host prints of a new file
        ("whole, under a new name, never as an edit", QUIZZES),
        # the quizzes with rules of their own
        ("six quick questions to confirm before we build on it", KINDS),
        ("The learner may skip it", KINDS),
        ("marked `in_mixed`", KINDS),
        ("already in the plan's estimate", KINDS),
        ("`plan.modules`. With more modules than questions", KINDS),
        ("A fail is still information", KINDS),
        # a dispute after a quiz
        ("your tool, not something to offer the learner", AMENDING),
        ("as their account, not as the real cause", AMENDING),
        ("A placement check is never amended or relabeled", AMENDING),
        # teaching
        ("Send the refresher as its own message", TEACHING),
        ("measures the same gap twice", TEACHING),
        ("even when time is nearly up", TEACHING),
        ("Planck's distribution", TEACHING),
        ("at the next natural stopping point", TEACHING),
        # the engine's rules, for explaining them
        ("a lesson on an unverified foundation costs more than a day's wait", ENGINE),
        ("a sitting of measurements teaches nothing", ENGINE),
        ("Never promise a check the plan has not queued", ENGINE),
        # a progress report (C394: these were in the /etta:progress command only)
        ("one habit can sit under several labels", ENGINE),
        ("`patterns_more`", ENGINE),
        ("only once some topics are completed", ENGINE),
        ("unless they ask how they are doing or about badges", "references/extras.md"),
        # always in view
        ("explain it a different way each time", "SKILL.md"),
        ("raise it only if the learner asks", "SKILL.md"),                           # C104
        ("so the gap does not look like something they failed", "SKILL.md"),
        # the shared record
        ("Never share or publish the record's page", "references/sync.md"),
        ("Please keep that page private", "references/sync-moves.md"),
        ("This chat's workspace was reset", "references/sync-problems.md"),
    )

    # (a pattern, the files that hold it, why it is in each)
    REPEATED = (
        (r"Were any of your quiz answers a guess\?", ("SKILL.md", JUDGING),
         "the one line that ends every review: SKILL.md is in view at the tenth quiz of a sitting as at the first"),
        (r"(?i)say nothing (about saving )?when (saving|it) works", ("SKILL.md", "references/sync.md"),
         "saving comes before the result on every recorded change, so the rule is in view all sitting"),
        (r"Claude Code on the web or in any cloud session", ("SKILL.md", "references/onboarding.md"),
         "where to look for a record, and where to make one"),
        (r"some hosts show what a tool writes", ("SKILL.md", QUIZZES),
         "the key must not be quoted: said where the quiz is sealed and where its file is described"),
        (r"(?i)a test-out's key (is checked twice|again before presenting)", ("SKILL.md", KINDS),
         "a step of the protocol that an ordinary quiz does not have"),
        (r"quantum-statistics", ("SKILL.md", ENGINE),
         "what the tutor tells the learner about the subject that is left, and the engine's rule"),
        (r"Always write in American English", ("SKILL.md", "agents/answer-checker.md", "agents/project-reviewer.md"),
         "a helper agent reads its own file only"),
        (r"(?i)do not inflate the score to be kind", ("references/extras.md", "agents/project-reviewer.md"),
         "a helper agent reads its own file only"),
        (r"2,000 characters", ("references/extras.md", "agents/project-reviewer.md"),
         "a helper agent reads its own file only"),
        (r"made in an earlier sitting", ("references/extras.md", "commands/project.md"),
         "the command must not have the given data made a second time"),
    )

    @classmethod
    def setUpClass(cls):
        cls.files = instruction_files()

    def test_the_files_are_the_ones_expected(self):
        for name in ("SKILL.md", self.JUDGING, self.QUIZZES, self.KINDS, self.AMENDING, "references/sync.md",
                     "references/sync-moves.md", "references/sync-problems.md", "commands/progress.md",
                     "agents/answer-checker.md"):
            self.assertIn(name, self.files)

    def test_each_rule_is_stated_in_one_file(self):
        for phrase, home in self.HOMES:
            with self.subTest(rule=phrase):
                self.assertEqual(sorted(name for name, text in self.files.items() if phrase in text), [home])

    def test_each_rule_repeated_on_purpose_is_in_exactly_its_files(self):
        for pattern, homes, why in self.REPEATED:
            with self.subTest(rule=pattern):
                self.assertTrue(why)
                self.assertEqual(sorted(name for name, text in self.files.items() if re.search(pattern, text)),
                                 sorted(homes))

    def test_a_queue_that_holds_what_was_locked_again_is_asked_for_afresh(self):
        # C436: a review that missed lowered mastery, and the next item of the sitting's queue
        # was locked again. The engine refused its quiz, as it should, but nothing told the
        # tutor that the queue it held from the start of the sitting was out of date. The
        # rule is with the next step after a quiz, which every kind of quiz comes to.
        steps = self.files[self.JUDGING].split("## Reviewing results", 1)[1]
        step = steps.split(" 4. What the result means", 1)[1].split(" 5. ", 1)[0]
        self.assertIn("the next step (`retry`, `next_up`, and `go_on` when present). If `relocked` names an item on your queue, "
                      "run `session` again before going on.", step)
        # The pointer to amending.md that closed the file made room for it (the reading budget
        # of WhatASittingReads); the file still opens with the same pointer.
        self.assertIn("A dispute after the review is in `amending.md`.", self.files[self.JUDGING])

    def test_what_opened_is_not_said_to_come_first(self):
        # C399: SKILL.md said to give what the quiz opened "first", against its own step 7,
        # quizzes.md and the engine's `say`, which all lead with the score.
        for name, text in self.files.items():
            self.assertNotIn("(`unlocked`, `projects_unlocked`) first", text, name)
        steps = self.files[self.JUDGING].split("## Reviewing results", 1)[1]
        self.assertLess(steps.index("1. Lead with the score"), steps.index("then what opened"))
        self.assertIn("give what to say and in what order", skill_section("### The quiz protocol"))

    def test_submitted_answers_are_not_said_to_expire(self):
        # C103: "answers already submitted to the engine stay open for 48 hours" was untrue;
        # only a quiz that has not been submitted expires, ten days after it was written.
        refusal = skill_section("## When things go wrong")
        self.assertNotIn("stay open", refusal)
        self.assertIn("a quiz whose answers were already submitted does not expire, and waits to be recorded", refusal)
        collecting = self.files[self.QUIZZES].split("## Collecting answers", 1)[1]
        self.assertIn("An unsubmitted quiz expires 10 days after it was written", collecting)
        self.assertIn("saving answers does not extend that", collecting)
        self.assertIn("Submitted answers are a measurement already taken: the quiz never expires", collecting)

    def test_a_progress_report_is_the_same_by_either_route(self):
        # C394: the /etta:progress command held rules the skill lacked, so "how am I doing?" in
        # plain words, or with only the skill installed, got a thinner answer; and it asked for
        # badges again where extras.md said never in a later sitting.
        command = self.files["commands/progress.md"]
        self.assertIn('"How am I doing?" row', command)
        for words in ("since last time", "first weeks", "several labels", "as a count"):
            self.assertNotIn(words, command)
        (row,) = [line for line in read(os.path.join(SKILL_DIR, "SKILL.md")).splitlines()
                  if line.startswith('| "How am I doing?"')]
        self.assertIn('"Placed concepts and checks" in `references/engine.md`', row)
        section = self.files[self.ENGINE].split("## Placed concepts and checks", 1)[1].split(" ## ", 1)[0]
        for words in ("`patterns_to_watch`", "Read the notes as well as the labels", "say that the list was cut",
                      "talk about this week and the next topic instead"):
            self.assertIn(words, section)

    def test_no_command_tells_a_rule_of_the_course_over_again(self):
        # C391: commands/testout.md restated the thermodynamics exception and what a pass places.
        for name, text in self.files.items():
            if name.startswith("commands/"):
                for words in ("quantum", "pass and it is recorded", "taken one by one the reviews take longer"):
                    self.assertNotIn(words, text, name)


class Pointers(unittest.TestCase):
    """C391: a rule with one home is reached from elsewhere by a pointer, so a pointer that
    finds nothing is a rule lost. Every file a pointer names exists, and every section it
    names is a heading, or the bold words that open a paragraph, a list item or a table row."""

    @classmethod
    def setUpClass(cls):
        cls.files = instruction_files()
        cls.raw = {name: read(os.path.join(PLUGIN_DIR if name.split("/")[0] in ("commands", "agents") else SKILL_DIR,
                                           *name.split("/"))) for name in cls.files}

    def target(self, name):
        return name if name == "SKILL.md" else "references/" + name.split("/")[-1]

    def named(self, name):
        """The headings of a file and the bold words that open a line of it, in lower case."""
        text = self.raw[name]
        found = re.findall(r"(?m)^#{1,3} (?:\d+\. )?(.+)$", text)
        found += re.findall(r"(?m)^(?:[-|] |\d+\. )?\*\*([^*]+)\*\*", text)
        found += re.findall(r"(?m)^\| ([^|]+) \|", text)
        return [" ".join(item.lower().split()).rstrip(".:,") for item in found]

    def test_every_file_named_exists(self):
        missing = []
        for name, text in self.files.items():
            for target in set(re.findall(r"`((?:references/)?[a-z-]+\.md)`", text)):
                if self.target(target) not in self.files:
                    missing.append("%s names %s" % (name, target))
        self.assertEqual(sorted(missing), [])

    def test_every_section_named_exists(self):
        missing, checked = [], 0
        for name, text in self.files.items():
            pointers = re.findall(r'"([^"]+)" in `((?:references/)?[a-z-]+\.md)`', text)
            pointers += [(section, "SKILL.md") for section in re.findall(r'SKILL\.md, "([^"]+)"', text)]
            pointers += [(section, "SKILL.md") for section in re.findall(r'the skill\'s "([^"]+)"', text)]
            for section, target in pointers:
                checked += 1
                wanted = " ".join(section.lower().split()).rstrip(".:,")
                if not any(wanted in item for item in self.named(self.target(target))):
                    missing.append("%s points to %r in %s" % (name, section, target))
        self.assertGreater(checked, 25)
        self.assertEqual(sorted(missing), [])

    def test_two_sections_named_in_one_pointer_exist(self):
        # `"A" and "B" in file.md`: the first of the two is not caught by the test above.
        missing = []
        for name, text in self.files.items():
            for first, target in re.findall(r'"([^"]+)" and "[^"]+" in `((?:references/)?[a-z-]+\.md)`', text):
                wanted = " ".join(first.lower().split()).rstrip(".:,")
                if not any(wanted in item for item in self.named(self.target(target))):
                    missing.append("%s points to %r in %s" % (name, first, target))
        self.assertEqual(sorted(missing), [])


class WhatASittingReads(unittest.TestCase):
    """C102 (the owner's decision): quizzes.md and sync.md were split by section into files the
    tutor reads only when it needs them, and SKILL.md says when to read each.

    Before, in bytes: SKILL.md 37,997; SKILL.md and teaching.md, read before a first lesson,
    60,469; SKILL.md and quizzes.md (46,289), read before a first quiz, 84,286; sync.md 25,009.
    SKILL.md and quizzes.md were also long enough for a shell to cut them to a short preview.
    The limits below are budgets with a little room, under those figures; raise one only as
    a decision, not to fit a sentence in. Raised once, in 1.23 (the owner's decision: slightly, for what
    a learner would notice): how to teach a topic the learner took ahead of its prerequisites, and a
    gentler, warmer voice."""

    SKILL_MD = 36750
    FIRST_LESSON = 61000               # SKILL.md and teaching.md
    FIRST_QUIZ_WRITTEN = 58000         # SKILL.md and quizzes.md
    FIRST_QUIZ_REVIEWED = 72500        # and judging.md, read when the answers are in
    A_SHARED_RECORD_SITTING = 15000    # sync.md, on top of the rest
    ONE_REFERENCE = 30000              # characters: where a shell begins to cut what it prints

    def size(self, *names):
        return sum(len(read(os.path.join(SKILL_DIR, *name.split("/"))).encode("utf-8")) for name in names)

    def test_skill_md(self):
        self.assertLessEqual(self.size("SKILL.md"), self.SKILL_MD)

    def test_before_a_first_lesson(self):
        self.assertLessEqual(self.size("SKILL.md", "references/teaching.md"), self.FIRST_LESSON)

    def test_before_a_first_quiz(self):
        self.assertLessEqual(self.size("SKILL.md", "references/quizzes.md"), self.FIRST_QUIZ_WRITTEN)
        self.assertLessEqual(self.size("SKILL.md", "references/quizzes.md", "references/judging.md"),
                             self.FIRST_QUIZ_REVIEWED)

    def test_a_sitting_with_a_shared_record(self):
        self.assertLessEqual(self.size("references/sync.md"), self.A_SHARED_RECORD_SITTING)

    def test_no_reference_is_long_enough_to_be_cut(self):
        for path in sorted(glob.glob(os.path.join(SKILL_DIR, "references", "*.md"))):
            self.assertLess(len(read(path)), self.ONE_REFERENCE, os.path.basename(path))

    def test_each_part_is_in_the_file_read_when_it_is_needed(self):
        homes = {"references/quizzes.md": ("## The quiz file", "## Authoring rules", "## Presenting the sheet",
                                           "## Collecting answers"),
                 "references/judging.md": ("## Verifying and judging", "## The judgments file",
                                           "## What the result means", "## Reviewing results"),
                 "references/quiz-kinds.md": ("## A capstone's quizzes", "## Test-outs", "## Checks",
                                              "## Mixed and milestone sheets"),
                 "references/sync.md": ("## Every sitting", "## The loop", "## Saving", "## Finding the record",
                                        "## The monthly copy"),
                 "references/sync-moves.md": ("## Creating a shared record", "## Moving between arrangements"),
                 "references/sync-problems.md": ("## When something goes wrong", "## Other sync commands")}
        for name, headings in sorted(homes.items()):
            lines = read(os.path.join(SKILL_DIR, *name.split("/"))).splitlines()
            for heading in headings:
                self.assertIn(heading, lines, name)
        for heading in [h for headings in homes.values() for h in headings]:
            holders = [name for name in homes
                       if heading in read(os.path.join(SKILL_DIR, *name.split("/"))).splitlines()]
            self.assertEqual(len(holders), 1, heading)

    def test_skill_md_says_when_to_read_each_reference(self):
        listing = read(os.path.join(SKILL_DIR, "SKILL.md")).split("## Reference files", 1)[1]
        self.assertIn("with the file-reading tool: if a file comes back cut, read the rest before going on", listing)
        for path in sorted(glob.glob(os.path.join(SKILL_DIR, "references", "*.md"))):
            name = "`references/%s`" % os.path.basename(path)
            self.assertEqual(len([line for line in listing.splitlines() if line.startswith("- %s - " % name)]), 1, name)
        protocol = skill_section("### The quiz protocol")
        for words in ("Read `references/quizzes.md` before writing your first quiz of a sitting",
                      "`references/judging.md` before judging it", "`references/quiz-kinds.md`"):
            self.assertIn(words, protocol)


PUBLIC_DIR = os.path.join(os.path.dirname(PLUGIN_DIR), "public")
SMALL_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                 "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}


def _release_tool():
    if _paths.TOOLS_DIR not in sys.path:
        sys.path.insert(0, _paths.TOOLS_DIR)
    spec = importlib.util.spec_from_file_location("etta_release_for_docs",
                                                  os.path.join(_paths.TOOLS_DIR, "release.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def headings(text):
    """The headings of a page, without their marks."""
    return re.findall(r"(?m)^#{1,6} (.+?)\s*$", text)


class ThePublicClaudePage(unittest.TestCase):
    """C323: public/CLAUDE-page.md becomes the public repository's CLAUDE.md, the first thing a
    session opened there reads. It sends the reader to sections of the skill by name, and it
    was written where no test read it: a section renamed in the skill left the page pointing
    at nothing."""

    @classmethod
    def setUpClass(cls):
        cls.page = " ".join(read(os.path.join(PUBLIC_DIR, "CLAUDE-page.md")).split())
        cls.skill = read(os.path.join(SKILL_DIR, "SKILL.md"))

    # Every quoted phrase in the page, and what it is. A new one fails the test below until it
    # is put here, so a section name cannot be quoted without being checked.
    IN_THE_SKILL = ("Voice", "First, every time", "Finding the record")     # headings of SKILL.md
    IN_A_REFERENCE = {"Folder modes": "storage.md"}                         # heading: its file
    OF_THE_PAGE = ("When the person wants something else",)                 # the page's own heading
    SAID_BY_THE_TUTOR = ("Have you used Etta before?",)                     # words SKILL.md gives
    SAID_BY_A_PERSON = ("What is this?",)

    def test_every_quoted_phrase_is_accounted_for(self):
        quoted = re.findall(r'"([^"]+)"', self.page)
        known = (self.IN_THE_SKILL + tuple(self.IN_A_REFERENCE) + self.OF_THE_PAGE + self.SAID_BY_THE_TUTOR
                 + self.SAID_BY_A_PERSON)
        self.assertEqual(sorted(set(quoted)), sorted(known))

    def test_each_section_of_the_skill_it_quotes_is_a_heading_of_skill_md(self):
        found = headings(self.skill)
        for name in self.IN_THE_SKILL:
            self.assertIn(name, found, "the public CLAUDE page quotes a section SKILL.md does not have")
        # The page says where each is: in the skill.
        self.assertIn('as the skill\'s "Voice" section says', self.page)
        self.assertIn('as "First, every time" and "Finding the record" in the skill say', self.page)

    def test_each_section_of_a_reference_it_quotes_is_a_heading_of_that_file(self):
        for name, where in self.IN_A_REFERENCE.items():
            self.assertIn('"%s" in `references/%s`' % (name, where), self.page)
            self.assertIn(name, headings(read(os.path.join(SKILL_DIR, "references", where))),
                          "the public CLAUDE page quotes a section references/%s does not have" % where)

    def test_its_own_section_and_the_tutors_words_are_there(self):
        for name in self.OF_THE_PAGE:
            self.assertIn(name, headings(read(os.path.join(PUBLIC_DIR, "CLAUDE-page.md"))))
        for words in self.SAID_BY_THE_TUTOR:
            self.assertIn('"%s"' % words, " ".join(self.skill.split()))

    def test_every_file_it_names_is_shipped_or_is_a_page_of_the_public_repository(self):
        tool = _release_tool()
        pages = {there for _here, there in tool.PAGES}
        packaged = {"etta/" + rel for rel, _path in _package_tool().collect(PLUGIN_DIR, os.path.join(PUBLIC_DIR, "x"))}
        folders = {os.path.dirname(name) + "/" for name in packaged} | {tool.DOWNLOADS_FOLDER + "/", "etta/"}
        named = set(re.findall(r"`([^`\s]+)`", self.page))
        files = {name for name in named if "/" in name or name.endswith(".md") or name.endswith(".json")}
        # A repository, a clone of this one, and a learner's folder under each of its names.
        files -= {"NYCandrun/etta_app_update", "~/etta", "~/Etta", "~/Etta-record"}
        self.assertGreaterEqual(len(files), 9)
        for name in sorted(files):
            with self.subTest(name=name):
                if name.startswith("references/"):
                    self.assertIn("etta/skills/etta-tutor/" + name, packaged)
                elif name.endswith("/") or name == "etta/skills/etta-tutor":
                    self.assertIn(name.rstrip("/") + "/", folders)
                else:
                    self.assertIn(name, pages | packaged)

    def test_the_copy_in_the_repository_is_used_and_not_an_installed_one(self):
        # The page called an installed copy "the same skill". A copy installed before 1.15 writes
        # records this one cannot open, and refuses the ones it writes.
        self.assertIn("use this repository's copy, its engine included, and not the installed one", self.page)
        self.assertNotIn("it is the same skill", self.page)

    def test_the_skill_is_read_again_after_a_summary(self):
        # Claude Code reads CLAUDE.md again after it summarizes a conversation, not a file the page names.
        self.assertIn("if the conversation is summarized later, read it again", self.page)

    def test_the_working_copy_of_a_shared_record_is_the_exception(self):
        # sync.md keeps it in the session's working folder, which in a cloud session is the repository.
        self.assertIn("never keep a learner's record inside this repository", self.page)
        self.assertIn("The working copy those steps keep in this folder is the one exception", self.page)
        ignored = read(os.path.join(PUBLIC_DIR, "gitignore")).split()
        self.assertIn("/etta-records/", ignored)

    def test_a_clone_in_the_home_folder_is_not_taken_for_the_learners_folder(self):
        # `git clone` makes ~/etta, which a Mac and Windows do not tell from ~/Etta: the record went
        # into the clone, and was lost with it when the clone was replaced.
        self.assertIn("if this repository is itself at `~/etta`, that is the same folder on a Mac and on Windows",
                      self.page)
        self.assertIn("use `~/Etta-record` instead, and give it with `--home` at every sitting", self.page)


class WhereTheRecordIsKept(unittest.TestCase):
    """C323: four descriptions tell a person, or the program choosing a skill, where a
    learner's record is kept: the plugin's, the skill's, and the plugin's line in each of the
    two marketplace files (this repository's and the public repository's). They were written
    at different times, and one went on saying "on your own computer" alone after the record
    could also be kept in the learner's Claude account."""

    PLACES = re.compile(r"\b(?:kept|keeping the learner's record|lives) in a folder on "
                        r"(?:your own|their) (?:device|computer)\b[^.]*? or in (?:your|their) Claude account\b")

    @classmethod
    def setUpClass(cls):
        top = os.path.dirname(os.path.dirname(PLUGIN_DIR))
        cls.plugin = json.loads(read(os.path.join(PLUGIN_DIR, ".claude-plugin", "plugin.json")))
        cls.here = json.loads(read(os.path.join(top, ".claude-plugin", "marketplace.json")))
        cls.public = json.loads(read(os.path.join(PUBLIC_DIR, "marketplace.json")))
        front = read(os.path.join(SKILL_DIR, "SKILL.md")).split("\n---\n", 1)[0]
        cls.skill = {key: re.search(r"(?m)^%s: (.*)$" % key, front).group(1)
                     for key in ("description", "compatibility")}

    def descriptions(self):
        (here,), (public,) = self.here["plugins"], self.public["plugins"]
        return {"plugin.json": self.plugin["description"],
                "the marketplace file of this repository": here["description"],
                "the marketplace file of the public repository": public["description"],
                "SKILL.md, description": self.skill["description"],
                "SKILL.md, compatibility": self.skill["compatibility"]}

    def test_each_description_names_the_folder_and_the_claude_account(self):
        for where, text in self.descriptions().items():
            with self.subTest(where=where):
                self.assertEqual(len(self.PLACES.findall(text)), 1, text)

    def test_none_names_only_one_place_or_another_place(self):
        for where, text in self.descriptions().items():
            with self.subTest(where=where):
                self.assertEqual(text.count("Claude account"), 1, text)
                self.assertEqual(len(re.findall(r"\bin a folder on\b", text)), 1, text)
                self.assertNotRegex(text, r"(?i)\b(?:in the cloud|on a server|in this chat|in the conversation)\b")
                self.assertNotRegex(text, r"(?i)\bonly (?:on|in)\b")

    def test_the_rule_reads_a_description_that_left_one_place_out(self):
        for text in ("with your progress kept in a folder on your own computer.",
                     "with your record kept in your Claude account.",
                     "keeping the learner's record in a folder on their device, in their Claude account or in the chat."):
            self.assertEqual(self.PLACES.findall(text), [], text)

    def test_the_two_marketplace_files_differ_only_in_where_the_plugin_is(self):
        (here,), (public,) = self.here["plugins"], self.public["plugins"]
        self.assertEqual(here["source"], "./claude-plugin/etta")
        self.assertEqual(public["source"], "./" + _release_tool().PLUGIN_FOLDER)
        self.assertEqual(dict(here, source=""), dict(public, source=""))
        self.assertEqual({key: value for key, value in self.here.items() if key != "plugins"},
                         {key: value for key, value in self.public.items() if key != "plugins"})
        self.assertEqual(here["name"], self.plugin["name"])


class ThePublicIndex(unittest.TestCase):
    """C323: public/index.md says it lists every folder and file of the public repository. It
    was kept by hand, and four engine modules added in 1.15 were in no row of it. Every file
    the package holds is named in it, under the name its table uses, and it names nothing
    that is not there."""

    SKILL = "skills/etta-tutor/"

    @classmethod
    def setUpClass(cls):
        cls.text = read(os.path.join(PUBLIC_DIR, "index.md"))
        cls.spans = set(re.findall(r"`([^`\n]+)`", cls.text))
        cls.packaged = [rel for rel, _path in _package_tool().collect(PLUGIN_DIR, os.path.join(PUBLIC_DIR, "x"))]

    def named_as(self, rel):
        """How the index names one packaged file, or None when it needs no line of its own."""
        name = rel.split("/")[-1]
        if rel in (".claude-plugin/plugin.json", "README.md"):
            return "etta/" + rel
        if rel.startswith("commands/"):
            return "/etta:" + name[:-len(".md")]
        if rel.startswith("agents/"):
            return name[:-len(".md")]
        if rel == self.SKILL + "SKILL.md":
            return "SKILL.md"
        if rel.startswith(self.SKILL + "references/"):
            return "references/" + name
        if rel == self.SKILL + "scripts/etta.py":
            return "scripts/etta.py"
        if rel == self.SKILL + "scripts/ettalib/__init__.py":
            return None                         # empty: it only makes the folder a package
        if rel.startswith(self.SKILL + "scripts/ettalib/") or rel.startswith(self.SKILL + "data/curriculum/"):
            return name
        if rel == self.SKILL + "data/placement.json":
            return "data/placement.json"
        raise AssertionError("%s is packaged, and the index has no table for a file there: add one to "
                             "public/index.md and say here how it names the file" % rel)

    def test_every_packaged_file_is_named(self):
        self.assertGreater(len(self.packaged), 70)
        missing = [rel for rel in self.packaged if self.named_as(rel) and self.named_as(rel) not in self.spans]
        self.assertEqual(missing, [], "public/index.md does not name these packaged files")
        self.assertEqual(read(os.path.join(SKILL_DIR, "scripts", "ettalib", "__init__.py")), "",
                         "ettalib/__init__.py holds something now, so the index should say what")

    def test_every_folder_of_the_package_is_named(self):
        folders = {os.path.dirname(rel) for rel in self.packaged}
        named = {"etta/commands/", "etta/agents/", "etta/skills/etta-tutor/", "references/", "scripts/ettalib/",
                 "data/curriculum/"}
        self.assertEqual(sorted(named - self.spans), [])
        # The folders left hold only files the index names one by one (the plugin's README and
        # plugin.json, SKILL.md, placement.json, etta.py); a new folder is not among them.
        self.assertEqual(sorted(folder for folder in folders
                                if not any(("etta/" + folder + "/").endswith(name) for name in named)),
                         ["", ".claude-plugin", "skills/etta-tutor/data", "skills/etta-tutor/scripts"])

    def test_it_names_no_file_that_is_not_packaged(self):
        def under(prefix, ending):
            return sorted(rel[len(prefix):] for rel in self.packaged
                          if rel.startswith(prefix) and rel.endswith(ending) and "/" not in rel[len(prefix):])
        commands = [name[:-len(".md")] for name in under("commands/", ".md")]
        self.assertEqual(sorted(span[len("/etta:"):] for span in self.spans
                                if span.startswith("/etta:") and span != "/etta:<name>"), commands)
        self.assertEqual(sorted(span[len("references/"):] for span in self.spans
                                if re.match(r"^references/[^/]+$", span)), under(self.SKILL + "references/", ".md"))
        modules = [name for name in under(self.SKILL + "scripts/ettalib/", ".py") if name != "__init__.py"]
        self.assertEqual(sorted(span for span in self.spans if re.match(r"^\w+\.py$", span)), modules)
        self.assertEqual(sorted(span for span in self.spans if re.match(r"^\w+\.json$", span)),
                         under(self.SKILL + "data/curriculum/", ".json"))
        agents = self.text.split("The helper agents:", 1)[1].split("\n## ", 1)[0]
        self.assertEqual(sorted(re.findall(r"(?m)^\| `([^`]+)` \|", agents)),
                         [name[:-len(".md")] for name in under("agents/", ".md")])

    def test_a_module_or_a_command_is_named_once(self):
        for pattern in (r"`(\w+\.py)`", r"`(/etta:[a-z]+)`", r"`(references/[a-z-]+\.md)`"):
            found = re.findall(pattern, self.text.split("\n## What is not here", 1)[0])
            self.assertEqual(sorted(name for name in set(found) if found.count(name) > 1), [], pattern)

    def test_the_counts_it_gives_in_words_are_right(self):
        commands = len([rel for rel in self.packaged if rel.startswith("commands/")])
        agents = len([rel for rel in self.packaged if rel.startswith("agents/")])
        said = re.search(r"\| `etta/commands/` \| The (\w+) commands,", self.text)
        self.assertEqual(SMALL_NUMBERS[said.group(1)], commands)
        said = re.search(r"\| `etta/agents/` \| (\w+) helpers ", self.text)
        self.assertEqual(SMALL_NUMBERS[said.group(1).lower()], agents)

    def test_the_pages_and_the_downloads_it_lists_are_the_ones_a_release_writes(self):
        tool = _release_tool()
        top = self.text.split("\n## At the top\n", 1)[1].split("\n## ", 1)[0]
        self.assertEqual(sorted(re.findall(r"(?m)^\| `([^`]+)` \|", top)), sorted(there for _here, there in tool.PAGES))
        downloads = self.text.split("\n## `downloads/`", 1)[1].split("\n## ", 1)[0]
        self.assertEqual(sorted(re.findall(r"(?m)^\| `([^`]+)` \|", downloads)),
                         sorted(tuple(tool.package.OUTPUTS) + (tool.SUMS_FILE,)))
        self.assertEqual(len(tool.package.OUTPUTS), 3)
        self.assertIn("checks the three files against their checksums", downloads)


class TheReviewersMap(unittest.TestCase):
    """C323: docs/ARCHITECTURE.md is where a reviewer starts: section 2 is a map with a row for
    every file of the engine, and section 6 says which test files cover what. A module or a
    test file added without a row is one a first review does not find."""

    @classmethod
    def setUpClass(cls):
        cls.text = read(os.path.join(os.path.dirname(_paths.DESIGN_DIR), "ARCHITECTURE.md"))
        cls.map = cls.text.split("\n## 2. ", 1)[1].split("\n## 3. ", 1)[0]
        cls.tests = cls.text.split("\n## 6. ", 1)[1].split("\n## 7. ", 1)[0]
        cls.modules = sorted(name for name in os.listdir(os.path.join(_paths.SCRIPTS_DIR, "ettalib"))
                             if name.endswith(".py") and name != "__init__.py")
        here = os.path.dirname(os.path.abspath(__file__))
        cls.files = sorted(name for name in os.listdir(here) if name.endswith(".py"))

    def test_every_engine_module_has_a_row_in_the_map(self):
        rows = re.findall(r"(?m)^\| `([^`]+)` \|", self.map)
        self.assertGreater(len(self.modules), 35)
        self.assertEqual(sorted(rows), sorted(self.modules + ["etta.py"]))

    def test_every_test_file_is_named_with_the_area_it_covers(self):
        table = self.tests.split("\n| Area | Test files |\n", 1)[1].split("\n\n", 1)[0]
        named = set(re.findall(r"`(test_\w+\.py)`", table))
        holding_tests = [name for name in self.files if name.startswith("test_") and not name.endswith("_support.py")]
        self.assertGreater(len(holding_tests), 60)
        self.assertEqual(sorted(named), holding_tests)

    def test_every_other_file_of_the_tests_folder_is_named_as_holding_no_tests(self):
        (said,) = re.findall(r"(?m)^Files that hold no tests of their own: (.*)$", self.tests)
        others = [name for name in self.files if not name.startswith("test_")]
        self.assertEqual(sorted(re.findall(r"`(\w+\.py)`", said)), others)
        self.assertIn("the `*_support.py` files", said)
        for name in self.files:
            if name.endswith("_support.py"):
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), name), encoding="utf-8") as handle:
                    self.assertNotRegex(handle.read(), r"(?m)^\s+def test_", name)

    def test_no_module_or_test_file_it_names_is_gone(self):
        known = set(self.modules) | set(self.files) | {"etta.py"}
        tools = {name for name in os.listdir(_paths.TOOLS_DIR) if name.endswith(".py")}
        named = set(re.findall(r"`(?:tools/|tests/|ettalib/)?(\w+\.py)`", self.text))
        self.assertGreater(len(named), 100)
        self.assertEqual(sorted(named - known - tools), [])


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
