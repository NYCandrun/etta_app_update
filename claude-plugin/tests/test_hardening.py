"""Promises about the code itself, not about what it computes.

  - the skill folder is never written to at run time (with -B, and read-only)
  - every source file is valid Python 3.8, and avoids the 3.9+ library calls that a
    3.8 grammar check cannot see
  - the engine imports only the standard library, and nothing that talks to a network
  - learner text never travels on the command line: every argument that takes free text
    is on a short reviewed list, and whatever the learner typed goes in a file
  - every number references/engine.md states is a value in constants.py
"""

import argparse
import ast
import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import sysconfig
import tempfile
import unittest

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import constants as C  # noqa: E402

NOW = "2027-01-04T15:00:00Z"
NETWORK_MODULES = {"socket", "ssl", "http", "urllib", "ftplib", "smtplib", "poplib", "imaplib", "nntplib",
                   "telnetlib", "xmlrpc", "socketserver", "asyncio", "webbrowser", "requests", "urllib3",
                   "httpx", "aiohttp", "selectors"}
# urllib.parse is string handling only (quoting a sqlite "file:" URI); urllib.request is not.
STRING_ONLY = {"urllib", "urllib.parse"}
# Attribute calls that exist only from Python 3.9 on (a 3.8 grammar check accepts them).
NEWER_ATTRIBUTES = {"removeprefix", "removesuffix", "is_relative_to", "with_stem", "readlink", "lcm",
                    "randbytes", "cache", "bit_count", "to_thread"}
NEWER_MODULES = {"zoneinfo", "graphlib", "tomllib"}       # must be imported inside try/except ImportError
GENERIC_BUILTINS = {"list", "dict", "tuple", "set", "frozenset", "type"}

# Every argument that takes text from the command line, by (command, dest). Free text the
# learner typed must never be one of these: it goes in a file (--file, --notes-file,
# --profile-file). Adding to this list needs a reason.
ARGV_TEXT = {
    "home", "now", "root", "tz", "domain", "module", "minutes", "goal_minutes", "utc_offset", "days_per_week",
    "days", "rungs",
    "concept",        # a concept id or its curriculum title
    "purpose", "before", "kind", "felt",
    "text",           # search words, matched against curriculum titles (nothing is stored)
    "worked",         # the tutor's label for how a lesson was explained, e.g. "analogy"
    "name",           # a chart's file name
    "key", "value",   # set: settings; name and goal are written with --file by the tutor
    "quiz_id", "pid",
    "file", "notes_file", "profile_file", "path", "db",   # paths to files the tutor wrote
    # The shared learner record (sync commands). None of these is the learner's words:
    "name_file",      # sync page: a path to a file holding the learner's name
    "slug", "record",     # the record page's slug and the learner's record id, both from the store's tools
    "page_link",      # the record page's link, as the artifact tools gave it
    "saved", "cursor",    # the file a read saved, and the next page's cursor the read's reply gave
    "wrote",          # the version a write's reply gave (text: a value that is not a whole number is
                      # settled by reading the record's head, never refused)
    "call",           # with --wrote: which call of a save of several calls the report is for, copied
                      # from the write step (the end of the call's retry key)
    "refused",        # the first line of the store's error, as the write's reply gave it
}


def source_files():
    """Every Python file of the skill, its build tools and these tests."""
    out = []
    for top in (_paths.SKILL_DIR, _paths.TOOLS_DIR, os.path.dirname(os.path.abspath(__file__))):
        for base, folders, names in os.walk(top):
            folders[:] = [name for name in folders if name != "__pycache__"]
            out += [os.path.join(base, name) for name in names if name.endswith(".py")]
    return sorted(set(out))


def engine_files():
    return [path for path in source_files() if path.startswith(_paths.SKILL_DIR + os.sep)]


def parse(path):
    with open(path, encoding="utf-8") as handle:
        return ast.parse(handle.read(), path, feature_version=(3, 8))


def imported_names(tree):
    """(top-level module name, import node, inside a try that catches ImportError) for every import."""
    guarded = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            catches = [handler.type for handler in node.handlers]
            names = []
            for kind in catches:
                if kind is None:
                    names.append("")
                elif isinstance(kind, ast.Name):
                    names.append(kind.id)
                elif isinstance(kind, ast.Tuple):
                    names += [item.id for item in kind.elts if isinstance(item, ast.Name)]
            if {"ImportError", "ModuleNotFoundError", "Exception", ""} & set(names):
                for inner in node.body:
                    guarded.update(id(child) for child in ast.walk(inner))
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [(alias.name.split(".")[0], node, id(node) in guarded) for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.append((node.module.split(".")[0], node, id(node) in guarded))
    return out


def is_stdlib(name):
    if name in sys.builtin_module_names:
        return True
    names = getattr(sys, "stdlib_module_names", None)
    if names is not None:
        return name in names
    spec = importlib.util.find_spec(name)
    if spec is None or spec.origin in (None, "built-in", "frozen"):
        return spec is not None
    origin = os.path.realpath(spec.origin)
    roots = {os.path.realpath(sysconfig.get_paths()[key]) for key in ("stdlib", "platstdlib")}
    return any(origin.startswith(root + os.sep) for root in roots) and "site-packages" not in origin


def snapshot(folder):
    seen = {}
    for base, _, names in os.walk(folder):
        seen[os.path.relpath(base, folder) + os.sep] = os.stat(base).st_mtime_ns
        for name in names:
            path = os.path.join(base, name)
            with open(path, "rb") as handle:
                seen[os.path.relpath(path, folder)] = (os.stat(path).st_mtime_ns,
                                                       hashlib.sha256(handle.read()).hexdigest())
    return seen


def set_writable(folder, writable):
    for base, _, names in os.walk(folder):
        for path in [base] + [os.path.join(base, name) for name in names]:
            mode = stat.S_IMODE(os.stat(path).st_mode)
            os.chmod(path, (mode | stat.S_IWUSR) if writable else (mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)))


class SourceRules(unittest.TestCase):

    def test_there_is_source_to_check(self):
        names = [os.path.basename(path) for path in engine_files()]
        for expected in ("etta.py", "constants.py", "session.py", "quizflow.py", "store.py"):
            self.assertIn(expected, names)

    def test_every_source_file_is_python_38(self):
        for path in source_files():
            with self.subTest(path=os.path.relpath(path, os.path.dirname(_paths.SKILL_DIR))):
                tree = parse(path)
                future = any(isinstance(node, ast.ImportFrom) and node.module == "__future__"
                             and any(alias.name == "annotations" for alias in node.names) for node in tree.body)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Attribute) and node.attr in NEWER_ATTRIBUTES:
                        self.fail("line %d: .%s() needs Python 3.9 or later" % (node.lineno, node.attr))
                    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr) \
                            and isinstance(node.left, ast.Dict) and isinstance(node.right, ast.Dict):
                        self.fail("line %d: dict | dict needs Python 3.9" % node.lineno)
                    if not future and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.AnnAssign)):
                        notes = [node.annotation] if isinstance(node, ast.AnnAssign) else (
                            [node.returns] + [arg.annotation for arg in node.args.args + node.args.kwonlyargs])
                        for note in notes:
                            for part in ast.walk(note) if note is not None else ():
                                if isinstance(part, ast.Subscript) and isinstance(part.value, ast.Name) \
                                        and part.value.id in GENERIC_BUILTINS:
                                    self.fail("line %d: %s[...] in an annotation fails on Python 3.8"
                                              % (part.lineno, part.value.id))
                for name, node, guarded in imported_names(tree):
                    if name in NEWER_MODULES:
                        self.assertTrue(guarded, "line %d: %s is 3.9+; import it inside try/except ImportError"
                                        % (node.lineno, name))

    def test_the_engine_imports_only_the_standard_library(self):
        for path in engine_files():
            for name, node, guarded in imported_names(parse(path)):
                if name in ("ettalib", "etta") or name in NEWER_MODULES:
                    continue
                with self.subTest(path=os.path.basename(path), module=name):
                    self.assertTrue(is_stdlib(name), "line %d imports %s, which is not in the standard library"
                                    % (node.lineno, name))

    def test_the_engine_imports_nothing_that_talks_to_a_network(self):
        for path in engine_files():
            for node in ast.walk(parse(path)):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    names = [node.module]
                else:
                    continue
                for name in names:
                    if name not in STRING_ONLY:
                        self.assertNotIn(name.split(".")[0], NETWORK_MODULES,
                                         "%s line %d" % (os.path.basename(path), node.lineno))

    def test_no_network_module_is_loaded_while_the_engine_runs(self):
        """What the engine's imports pull in, transitively, while it does a day's work."""
        tmp = tempfile.mkdtemp(prefix="etta-net-")
        self.addCleanup(shutil.rmtree, tmp, True)
        home = os.path.join(tmp, "Etta")
        script = (
            "import json, sys\n"
            "sys.path.insert(0, %r)\n"
            "import etta\n"
            "for argv in %r:\n"
            "    code, out = etta.run(argv)\n"
            "    assert code == 0, out\n"
            "print(json.dumps(sorted(sys.modules)))\n"
        ) % (_paths.SCRIPTS_DIR, [["--home", home, "--now", NOW] + args for args in (
            ["init", "--goal-minutes", "30"], ["placement", "probes"], ["placement", "skip"], ["status"],
            ["session"], ["brief", "alg_001", "--for", "lesson"], ["progress"], ["dashboard"], ["export"],
            ["doctor"], ["badges"], ["forecast"], ["sync", "status"], ["sync", "page"])])
        done = subprocess.run([sys.executable, "-B", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=tmp, timeout=300)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        loaded = json.loads(done.stdout.decode("utf-8").splitlines()[-1])
        self.assertEqual(sorted(name for name in loaded
                                if name.split(".")[0] in NETWORK_MODULES and name not in STRING_ONLY), [])

    def test_constants_are_only_imported(self):
        """Every number lives in constants.py: no module assigns to a constants attribute."""
        for path in engine_files():
            for node in ast.walk(parse(path)):
                targets = node.targets if isinstance(node, ast.Assign) else (
                    [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else [])
                for target in targets:
                    if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) \
                            and target.value.id in ("C", "constants"):
                        self.fail("%s line %d changes constants.%s" % (os.path.basename(path), node.lineno,
                                                                       target.attr))


class TestsFindTheSkillOneWay(unittest.TestCase):

    def test_every_test_module_finds_the_skill_through_paths(self):
        here = os.path.dirname(os.path.abspath(__file__))
        through = {"_paths"}
        names = sorted(name[:-3] for name in os.listdir(here) if name.startswith("test_") and name.endswith(".py"))
        imports = {}
        for name in names:
            tree = parse(os.path.join(here, name + ".py"))
            imports[name] = {top for top, _, _ in imported_names(tree)}
        for _ in names:                 # support modules that import _paths count as well
            through |= {name for name in names if imports[name] & through}
        self.assertEqual([name for name in names if name not in through], [])


class LearnerTextStaysOffTheCommandLine(unittest.TestCase):

    def arguments(self):
        out = []

        def walk(parser, command):
            for action in parser._actions:
                if isinstance(action, argparse._SubParsersAction):
                    for name, sub in action.choices.items():
                        walk(sub, (command + " " + name).strip())
                elif not isinstance(action, argparse._HelpAction):
                    out.append((command, action))
        walk(etta.build_parser(), "")
        return out

    def test_every_argument_that_takes_text_is_on_the_reviewed_list(self):
        for command, action in self.arguments():
            takes_text = action.nargs != 0 and not action.choices and action.type not in (int, float)
            if takes_text:
                self.assertIn(action.dest, ARGV_TEXT, "%s %s takes text from the command line"
                              % (command, action.option_strings or action.dest))

    def test_whatever_the_learner_writes_arrives_in_a_file(self):
        by_command = {}
        for command, action in self.arguments():
            by_command.setdefault(command, set()).update(action.option_strings)
        for command, flag in (("note", "--file"), ("quiz save", "--file"), ("quiz submit", "--file"),
                              ("quiz record", "--file"),
                              ("quiz amend", "--file"), ("quiz new", "--file"), ("project record", "--file"),
                              ("lesson done", "--notes-file"), ("init", "--profile-file"), ("set", "--file"),
                              ("chart", "--file")):
            self.assertIn(flag, by_command[command], command)

    def test_the_instructions_never_put_a_name_or_goal_on_the_command_line(self):
        pattern = re.compile(r"\bset (name|goal) (?!--file|none\b|NONE\b|<?KEY)[^\s`]")
        folders = [_paths.SKILL_DIR] + ([_paths.PLUGIN_DIR] if os.path.isdir(_paths.PLUGIN_DIR) else [])
        for folder in folders:
            for base, _, names in os.walk(folder):
                for name in names:
                    if name.endswith(".md"):
                        with open(os.path.join(base, name), encoding="utf-8") as handle:
                            for number, line in enumerate(handle, start=1):
                                self.assertIsNone(pattern.search(line), "%s:%d %s" % (name, number, line.strip()))


class SkillFolderIsReadOnly(unittest.TestCase):

    def test_a_read_only_copy_runs_and_is_left_exactly_as_it_was(self):
        tmp = tempfile.mkdtemp(prefix="etta-ro-")
        self.addCleanup(shutil.rmtree, tmp, True)
        skill = os.path.join(tmp, "installed", "etta-tutor")
        shutil.copytree(_paths.SKILL_DIR, skill, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        set_writable(skill, False)
        self.addCleanup(set_writable, skill, True)
        before = snapshot(skill)
        home = os.path.join(tmp, "Etta")
        env = {key: value for key, value in os.environ.items() if key not in ("ETTA_NOW", "ETTA_HOME")}
        env["HOME"] = os.path.join(tmp, "userhome")
        for args in (["init", "--goal-minutes", "30"], ["placement", "skip"], ["status"], ["session"],
                     ["lesson", "start", "alg_001"], ["brief", "alg_001", "--for", "quiz"], ["dashboard"],
                     ["progress"], ["badges"], ["export"], ["doctor"], ["selfcheck"], ["curriculum", "validate"],
                     ["sync", "status"], ["sync", "page"]):
            done = subprocess.run([sys.executable, "-B", os.path.join(skill, "scripts", "etta.py"),
                                   "--home", home, "--now", NOW] + args,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=tmp, env=env, timeout=120)
            self.assertEqual(done.returncode, 0, (args, done.stdout, done.stderr))
            self.assertIs(json.loads(done.stdout.decode("utf-8"))["ok"], True)
        self.assertEqual(snapshot(skill), before, "nothing inside the skill folder was written or touched")


class EngineNotesMatchTheConstants(unittest.TestCase):
    """references/engine.md explains the engine's numbers; constants.py is their single source."""

    @staticmethod
    def constant_values():
        values = set()

        def add(value):
            if isinstance(value, bool):
                return
            if isinstance(value, (int, float)):
                values.add(round(float(value), 6))
                if isinstance(value, float) and 0 < value <= 1:
                    values.add(round(value * 100, 6))          # stated as a percentage
            elif isinstance(value, (list, tuple, set, frozenset)):
                for item in value:
                    add(item)
            elif isinstance(value, dict):
                for item in value.values():
                    add(item)
        for name in dir(C):
            if name.isupper():
                add(getattr(C, name))
        return values

    def test_every_number_in_engine_md_is_a_constant(self):
        path = os.path.join(_paths.SKILL_DIR, "references", "engine.md")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        values = self.constant_values()
        wrong = []
        for match in re.finditer(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w.]*\w)", text):
            if round(float(match.group(1)), 6) not in values:
                line = text[:match.start()].count("\n") + 1
                wrong.append("line %d: %s" % (line, match.group(1)))
        self.assertEqual(wrong, [], "numbers in engine.md that constants.py does not hold")

    def test_the_gate_and_window_are_stated(self):
        path = os.path.join(_paths.SKILL_DIR, "references", "engine.md")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("last %d answers" % C.WINDOW, text)
        self.assertIn(str(C.GATE), text)
        self.assertIn(str(C.MIN_EVIDENCE_CAP), text)


if __name__ == "__main__":
    unittest.main()
