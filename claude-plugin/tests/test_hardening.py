"""Promises about the code itself, not about what it computes.

  - the skill folder is never written to at run time (with -B, and read-only)
  - every source file is valid Python 3.8, and avoids the 3.9+ library calls that a
    3.8 grammar check cannot see
  - the engine imports only the standard library, and nothing that talks to a network
  - learner text never travels on the command line: every argument that takes free text
    is on a short reviewed list, and whatever the learner typed goes in a file
  - every number references/engine.md states is a value in constants.py
  - the engine's modules do not import one another in a circle, use another module's
    private names only where listed, and leave writing files to store.py; etta.py saves no
    change to the record itself
  - every error the tutor can act on gives a fix line, and a fix line is whole sentences
  - every field a quiz writes on a concept's row is one a correction puts back, or is
    listed here with the rule that stands in for that
"""

import argparse
import ast
import datetime
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import sysconfig
import tempfile
import tokenize
import unittest

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import constants as C  # noqa: E402
from ettalib import quizflow, store  # noqa: E402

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


def code_names():
    """The engine's named error codes: {"DAMAGED": "E_SYNC_DAMAGED", ...}, from every
    assignment of an E_ text to a name at the top of an engine module."""
    names = {}
    for path in engine_files():
        for node in parse(path).body:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                    and re.match(r"E_[A-Z_]+$", node.value.value)):
                names.setdefault(node.targets[0].id, set()).add(node.value.value)
    return names


def codes_in(node, names):
    """The error codes an expression can stand for, as far as the source says: a text, a named
    code (DAMAGED, syncpack.DAMAGED), either side of an `A if ... else B`, each member of a
    tuple. Empty for anything else (a variable, an error's own .code handed on)."""
    if isinstance(node, ast.Constant):
        return {node.value} if isinstance(node.value, str) else set()
    if isinstance(node, (ast.Name, ast.Attribute)):
        return set(names.get(node.id if isinstance(node, ast.Name) else node.attr, ()))
    if isinstance(node, ast.IfExp):
        return codes_in(node.body, names) | codes_in(node.orelse, names)
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return set().union(*[codes_in(item, names) for item in node.elts]) if node.elts else set()
    return set()


def error_sites():
    """Every place the engine builds an EttaError, as (where, the codes it can carry, the
    expression that gives its fix or None). `where` is "quizflow.py:652"."""
    names = code_names()
    sites = []
    for path in engine_files():
        for node in ast.walk(parse(path)):
            called = getattr(node, "func", None)
            if not isinstance(node, ast.Call) or getattr(called, "id", getattr(called, "attr", None)) != "EttaError":
                continue
            fix = node.args[2] if len(node.args) > 2 else None
            for keyword in node.keywords:
                if keyword.arg == "fix":
                    fix = keyword.value
            sites.append(("%s:%d" % (os.path.basename(path), node.lineno),
                          codes_in(node.args[0], names) if node.args else set(), fix))
    return sites


def last_words(node):
    """The text an expression ends with when the source writes it out: a text, a text % values,
    or the right-hand end of texts joined with +. None when it is built somewhere else."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
        return last_words(node.left)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return last_words(node.right)
    return None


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


# The uses of another engine module's private name (a leading underscore), as
# (the module that uses it, the module it belongs to, the name). This list may only get
# shorter: a new use is refused, and a use that goes away must be taken off the list.
PRIVATE_NAMES_USED_ACROSS_MODULES = {
    ("synccmds", "syncsave", "_advice"),
    ("synccmds", "syncsave", "_write_documents"),
    ("synccmds", "syncsave", "_send"),
}
# Calls that create, move or remove a file or a folder. Outside store.py they may appear
# only in the modules below: the sync modules, for their own files inside .etta-sync/ and
# exports/, and etta.py, for the scratch quiz file outside the home (docs/ARCHITECTURE.md,
# section 5). The calls are not counted, so an edit inside one of these modules passes.
FILE_CHANGING_CALLS = {
    "os": {"makedirs", "mkdir", "remove", "unlink", "rmdir", "removedirs", "rename", "renames",
           "replace", "link", "symlink", "truncate"},
    "shutil": {"rmtree", "move", "copy", "copy2", "copyfile", "copytree"},
}
MODULES_THAT_MAY_CHANGE_FILES = {"store", "etta", "replayaside", "sync", "synccmds", "syncload",
                                 "syncstate", "syncsteps"}

# A correction (quiz amend) puts a concept's row back as it stood before the quiz, field
# by field: quizflow._restore copies the fields named in quizflow.SCHEDULE_FIELDS and
# TRACKING_FIELDS from the quiz record. So a field the quiz writes and neither list names
# would keep the first grading's value through every correction. The two lists below hold
# the fields that are written and are on neither, each with the rule that stands in for
# being put back. A new field belongs on one of quizflow's lists, which it joins by its
# mark in shape.ROW (shape.SCHEDULE or shape.TRACKING); it goes here only when it has such
# a rule, written beside it.
#
# What quizflow._update_concept writes for a quiz that counts:
NOT_PUT_BACK_AFTER_A_QUIZ = {
    "mistakes": "quizflow._restore takes the quiz's own mistakes off by the answers they name "
                "(_without_the_quiz), which keeps the mistakes noted since",
    "last_quiz": "left as it is: the grading that follows a correction names the same quiz again, "
                 "and a pass corrected to a fail gives the field back (_take_back_placements)",
}
# What a test-out that did not become a quiz on its concept leaves on the row
# (quizflow._note_failed_testout and _note_testout_sat): a correction takes back its
# mistakes (_restore_mistakes) and leaves the sitting, which happened whatever its result
# becomes. C413, the one exception: a correction that leaves the test-out with too few
# answers to count puts the sitting's fields (quizflow.TESTOUT_SAT_FIELDS) back as they
# stood before it (_restore_testout_sat), and the grading notes it again as one that does
# not count.
LEFT_BY_A_TEST_OUT_THAT_WAS_SAT = {
    "mistakes": "taken back by quizflow._restore_mistakes",
    "last_testout": "stays: the test-out was sat, and naming it here keeps the day's count from "
                    "taking it twice",
    "testouts": "stays: the day's count of test-outs sat, which takes each quiz once; taken back "
                "when a correction leaves the test-out too short to count",
    "quiz_ids": "stays: its questions are not asked again; taken back when a correction leaves the "
                "test-out too short to count (short_testouts then keeps its questions out)",
    # C413, after the review: last_testout alone forgot a short test-out once another was sat.
    "short_testouts": "written only for a test-out too short to count, which stays so whatever a "
                      "later correction does: its questions are not asked again; put back with the "
                      "other three when a correction leaves a test-out too short, and then written "
                      "again for that test-out",
}
# How a function may use a row without changing a field of it.
ROW_METHODS_THAT_ONLY_READ = {"get", "items", "keys", "values"}
# What changes a field's value where it stands: row["x"].append(...) writes the field "x".
METHODS_THAT_CHANGE_A_VALUE = {"append", "extend", "insert", "remove", "pop", "popitem", "clear", "sort",
                               "reverse", "update", "setdefault"}
# The check follows one name for the row. So the functions it starts from may use the
# learner's record only to take that row (store.row) and to store it (store.set_row), or
# hand the record to a function listed here, which has been read and changes no row.
GIVEN_THE_RECORD_AND_CHANGE_NO_ROW = {("quizflow", "_status")}
# Not read by the check, because it is written outside the functions the check starts from
# and a correction has a rule for each: the XP flags and dates a grading sets on the row
# (gamify; XP is never taken back), a placement and the test-outs behind it
# (placement.mark and quizflow._stand_behind, undone by _take_back_placements), and a
# capstone question's mistake kept on another concept (_keep_tagged_mistakes, undone by
# _take_back_tagged_mistakes).


def engine_modules():
    """{module name: parsed source} for etta.py and every module of ettalib."""
    return {os.path.basename(path)[:-3]: parse(path) for path in engine_files()}


def engine_imports(tree, modules):
    """What one engine module imports from the others, wherever the import stands (inside a
    function too): ({local name: engine module}, [(engine module, name taken from it)])."""
    bound, taken = {}, []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == "ettalib" and len(parts) == 2 and parts[1] in modules:
                    bound[alias.asname or alias.name] = parts[1]
        elif isinstance(node, ast.ImportFrom):
            source = (node.module or "").split(".")
            if source in (["ettalib"], [""]) and (node.level or source == ["ettalib"]):
                for alias in node.names:              # from ettalib import store; from . import store
                    if alias.name in modules:
                        bound[alias.asname or alias.name] = alias.name
            elif source[-1] in modules and (node.level or source[0] == "ettalib"):
                taken += [(source[-1], alias.name) for alias in node.names]   # from .store import x
    return bound, taken


class ArchitectureRules(unittest.TestCase):
    """C304: rules of docs/ARCHITECTURE.md section 5 that were once kept by review alone."""

    @classmethod
    def setUpClass(cls):
        cls.modules = engine_modules()
        cls.imports = {name: engine_imports(tree, cls.modules) for name, tree in cls.modules.items()}

    def test_there_are_modules_and_imports_to_check(self):
        for expected in ("etta", "store", "quizflow", "synccmds", "constants"):
            self.assertIn(expected, self.modules)
        self.assertEqual(self.imports["etta"][0].get("store"), "store")
        self.assertIn("errors", set(self.imports["store"][0].values())
                      | {module for module, _ in self.imports["store"][1]})

    def test_no_engine_module_imports_in_a_circle(self):
        graph = {name: sorted((set(bound.values()) | {module for module, _ in taken}) - {name})
                 for name, (bound, taken) in self.imports.items()}
        done, circles = set(), []

        def visit(name, path):
            if name in path:
                circles.append(" -> ".join(path[path.index(name):] + [name]))
                return
            if name in done:
                return
            for other in graph[name]:
                visit(other, path + [name])
            done.add(name)

        for name in sorted(graph):
            visit(name, [])
        self.assertEqual(circles, [], "engine modules import one another in a circle")

    def test_another_modules_private_names_are_used_only_where_listed(self):
        used = set()
        for name, tree in self.modules.items():
            bound, taken = self.imports[name]
            used |= {(name, module, taken_name) for module, taken_name in taken
                     if taken_name.startswith("_") and module != name}
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                        and bound.get(node.value.id, name) != name \
                        and node.attr.startswith("_") and not node.attr.startswith("__"):
                    used.add((name, bound[node.value.id], node.attr))
        self.assertEqual(sorted(used - PRIVATE_NAMES_USED_ACROSS_MODULES), [],
                         "a module uses another module's private name; make the name public or "
                         "move the code, do not add to the list")
        self.assertEqual(sorted(PRIVATE_NAMES_USED_ACROSS_MODULES - used), [],
                         "no longer used: take it off PRIVATE_NAMES_USED_ACROSS_MODULES")

    def test_a_rule_that_two_modules_need_is_written_in_one_of_them(self):
        # C432: three rules were written out twice, word for word, in two modules: what makes
        # two kept mistakes one entry and how many times one was seen (store and quizflow),
        # and which files a folder may hold and still take a fresh copy of the shared record
        # (sync and synccmds). A change to one copy would have left the other deciding the
        # same question another way. Each is now a public function of the lower module, and
        # no other function of the engine has the same body.
        rules = {"store": ("mistake_key", "mistake_count"), "sync": ("only_sync_state",)}

        def body(function):
            lines = function.body
            if lines and isinstance(lines[0], ast.Expr) and isinstance(lines[0].value, ast.Constant) \
                    and isinstance(lines[0].value.value, str):
                lines = lines[1:]                      # the description may differ
            return ast.dump(function.args) + "".join(ast.dump(line) for line in lines)

        functions = [(name, node) for name, tree in self.modules.items() for node in ast.walk(tree)
                     if isinstance(node, ast.FunctionDef)]
        for module, names in rules.items():
            for rule in names:
                with self.subTest(rule="%s.%s" % (module, rule)):
                    own = [node for name, node in functions if name == module and node.name == rule]
                    self.assertEqual(len(own), 1, "%s.py has no function %s" % (module, rule))
                    copies = ["%s.%s" % (name, node.name) for name, node in functions
                              if node is not own[0] and body(node) == body(own[0])]
                    self.assertEqual(copies, [], "written out again: call %s.%s instead" % (module, rule))
        # The lower module of each pair: the one the other imports.
        self.assertIn("store", set(self.imports["quizflow"][0].values()))
        self.assertIn("sync", set(self.imports["synccmds"][0].values()))

    def file_calls(self, tree):
        """(opens for writing, file-changing calls) in one module, as lists of 'line N: call'."""
        aliases, direct = {}, {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in ("os", "shutil", "io"):
                        aliases[alias.asname or alias.name] = alias.name
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module in ("os", "shutil", "io"):
                for alias in node.names:
                    direct[alias.asname or alias.name] = (node.module, alias.name)
        opens, changes = [], []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            called = None
            if isinstance(node.func, ast.Name):
                called = direct.get(node.func.id, ("builtins", node.func.id))
            elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                    and node.func.value.id in aliases:
                called = (aliases[node.func.value.id], node.func.attr)
            if called is None:
                continue
            where = "line %d: %s.%s" % (node.lineno, called[0], called[1])
            if called == ("os", "open"):
                opens.append(where)
            elif called in (("builtins", "open"), ("io", "open")):
                mode = node.args[1] if len(node.args) > 1 else None
                for keyword in node.keywords:
                    if keyword.arg == "mode":
                        mode = keyword.value
                    if keyword.arg is None:
                        mode = keyword.value            # open(path, **options): not a literal
                text = "r" if mode is None else (
                    mode.value if isinstance(mode, ast.Constant) and isinstance(mode.value, str) else None)
                if text is None or set(text) & set("wax+"):     # a mode that is not a literal counts
                    opens.append(where)
            elif called[1] in FILE_CHANGING_CALLS.get(called[0], ()):
                changes.append(where)
        return opens, changes

    def test_only_store_opens_a_file_for_writing(self):
        found = {name: self.file_calls(tree)[0] for name, tree in self.modules.items()}
        self.assertTrue(found["store"], "store.py opens files for writing; the check sees none")
        self.assertEqual({name: calls for name, calls in found.items() if calls and name != "store"}, {},
                         "only store.py may open a file for writing; write through store")

    def test_files_are_created_moved_and_removed_only_by_the_listed_modules(self):
        found = {name: self.file_calls(tree)[1] for name, tree in self.modules.items()}
        self.assertTrue(found["store"] and found["syncstate"], "the check sees no file-changing call")
        self.assertEqual({name: calls for name, calls in found.items()
                          if calls and name not in MODULES_THAT_MAY_CHANGE_FILES}, {},
                         "this module creates, moves or removes files itself; go through store")
        self.assertLessEqual(MODULES_THAT_MAY_CHANGE_FILES, set(self.modules))

    def commit_calls(self, name):
        """The calls of store.commit in one module, as a list of 'line N'. A call counts
        however the name was brought in: store.commit, or commit taken from store."""
        bound, taken = self.imports[name]
        direct = {"commit"} if ("store", "commit") in taken else set()
        found = []
        for node in ast.walk(self.modules[name]):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "commit" \
                    and isinstance(func.value, ast.Name) and bound.get(func.value.id) == "store":
                found.append("line %d" % node.lineno)
            elif isinstance(func, ast.Name) and func.id in direct:
                found.append("line %d" % node.lineno)
        return found

    def test_the_command_line_file_saves_no_change_itself(self):
        # C300: etta.py made five saves of its own (a setting, a request, the list cleared, a
        # request a quiz had met, a rebuild), so a caller other than the command line (the
        # replay) got only part of each rule, and one `quiz record` was two events.
        for owner in ("requestlist", "settings", "quizflow", "lessons"):
            self.assertTrue(self.commit_calls(owner), "%s.py saves through store.commit; the check sees no call" % owner)
        self.assertEqual(self.commit_calls("etta"), [],
                         "etta.py calls store.commit; the save belongs in the ettalib function that "
                         "owns the rule, so that every caller gets the whole rule")
        self.assertNotIn(("store", "commit"), self.imports["etta"][1])


class ErrorLines(unittest.TestCase):
    """C372: a fix line is what the tutor acts on, so every error gives one and each is whole
    sentences (docs/design/REPLIES.md, section 6)."""

    def test_there_are_errors_to_check(self):
        sites = error_sites()
        self.assertGreater(len(sites), 200)
        self.assertGreater(len([fix for _, _, fix in sites if last_words(fix) is not None]), 150)

    def test_every_error_gives_a_fix(self):
        self.assertEqual([where for where, _, fix in error_sites() if fix is None], [])

    def test_every_fix_written_out_in_the_source_ends_its_sentence(self):
        # Two did not: a bare command line (E_NO_CONCEPT) and the advice of E_BAD_QUIZ.
        open_ended = []
        for where, _, fix in error_sites():
            words = last_words(fix)
            if words is not None and not re.search(r"[.?!][\"')`]?$", words.rstrip()):
                open_ended.append("%s: ...%s" % (where, words[-50:]))
        self.assertEqual(open_ended, [])

    def test_the_engine_calls_itself_by_one_name_when_a_record_is_newer(self):
        # "a newer version of the skill" in the folder and the export, "a newer version of
        # Etta" in the shared record: one refusal, worded two ways.
        two_ways = [os.path.basename(path) for path in engine_files()
                    if re.search(r"newer\s+version\s+of\s+the\s+skill", open(path, encoding="utf-8").read())]
        self.assertEqual(two_ways, [])


def function_named(tree, name):
    """A module's own function of this name (not a method), or None."""
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    return None


def function_called(imports, module, call):
    """(engine module, function name) for a call written in `module` as name(...) or as
    module.name(...), or None for any other call."""
    called = call.func
    if isinstance(called, ast.Name):
        return module, called.id
    if isinstance(called, ast.Attribute) and isinstance(called.value, ast.Name) \
            and called.value.id in imports[module][0]:
        return imports[module][0][called.value.id], called.attr
    return None


def other_ways_to_a_row(modules, imports, module, function, name, readers, record="state"):
    """Every use a function makes of the learner's record (`record`) through which it could
    change a row unseen by row_writes, which follows the one name `name`: as text, none
    when the record is only used as `name = store.row(record, ...)`, as
    store.set_row(record, ..., name), and as an argument of one of `readers`
    ((module, function) pairs: GIVEN_THE_RECORD_AND_CHANGE_NO_ROW)."""
    definition = function_named(modules[module], function)
    parent = {child: node for node in ast.walk(definition) for child in ast.iter_child_nodes(node)}
    found = []
    for node in ast.walk(definition):
        if not (isinstance(node, ast.Name) and node.id == record):
            continue
        call = parent[node]
        called = function_called(imports, module, call) \
            if isinstance(call, ast.Call) and node in call.args else None
        if called == ("store", "row"):
            holder = parent[call]
            known = isinstance(holder, ast.Assign) and [getattr(target, "id", None)
                                                        for target in holder.targets] == [name]
        elif called == ("store", "set_row"):
            known = len(call.args) == 3 and getattr(call.args[2], "id", None) == name
        else:
            known = called in readers
        if not known:
            found.append("%s.%s line %d: the record is used in a way that may reach a row under "
                         "another name than %r" % (module, function, node.lineno, name))
    return found


def row_writes(modules, imports, module, function, name, found=None):
    """The fields a function writes on the row (a dict) it knows as `name`, read from the
    source and followed into every engine function the row is handed to.

    Returns {"fields": the keys written (row["x"] = ..., del row["x"], row.pop("x"),
    row.setdefault("x", ...), row.update({"x": ...}) and row.update(x=...), and a value
    changed where it stands: row["x"]["k"] = ..., row["x"].append(...)),
    "bulk": (module, function, argument) for each row.update(argument) whose keys the
    source does not spell out, "unread": every other use of the row that might change
    it and that this check cannot follow, as text}. Reading the row is no use of that
    kind: row["x"], a method of ROW_METHODS_THAT_ONLY_READ, a comparison. A value of the
    row handed to a function (helper(row["x"])) is not followed."""
    found = {"fields": set(), "bulk": set(), "unread": [], "seen": set()} if found is None else found
    if (module, function, name) in found["seen"]:
        return found
    found["seen"].add((module, function, name))
    definition = function_named(modules[module], function) if module in modules else None
    if definition is None:
        found["unread"].append("%s.%s is not a function this check can read" % (module, function))
        return found
    parent = {child: node for node in ast.walk(definition) for child in ast.iter_child_nodes(node)}

    def literal(node):
        if type(node).__name__ == "Index":           # a subscript's key, as Python 3.8 parses it
            node = node.value
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None

    def unread(node, what):
        found["unread"].append("%s.%s line %d: %s" % (module, function, node.lineno, what))

    def changed_in_place(value):
        """Is this value of the row changed where it stands, however deep in it:
        row["x"]["k"] = ..., del row["x"][0], row["x"]["k"].append(...)?"""
        over = parent[value]
        while isinstance(over, ast.Subscript) and over.value is value and isinstance(over.ctx, ast.Load):
            value, over = over, parent[over]
        if isinstance(over, ast.Subscript) and over.value is value:
            return True
        return isinstance(over, ast.Attribute) and over.attr in METHODS_THAT_CHANGE_A_VALUE \
            and isinstance(parent[over], ast.Call) and parent[over].func is over

    def handed_on(call, parameter):
        """The row is an argument of this call: follow it into the function called."""
        called = function_called(imports, module, call)
        if called is None:
            return unread(call, "the row is handed to a call that is not a function of the engine")
        target, called = called
        other = function_named(modules[target], called)
        if other is None:
            return unread(call, "the row is handed to %s, which is not a function of %s" % (called, target))
        if isinstance(parameter, int):
            if any(isinstance(arg, ast.Starred) for arg in call.args[:parameter]) \
                    or parameter >= len(other.args.args):
                return unread(call, "which parameter of %s takes the row cannot be told" % called)
            parameter = other.args.args[parameter].arg
        if parameter not in [arg.arg for arg in other.args.args + other.args.kwonlyargs]:
            return unread(call, "%s has no parameter %r" % (called, parameter))
        row_writes(modules, imports, target, called, parameter, found)

    for node in ast.walk(definition):
        if not (isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load)):
            continue
        up = parent[node]
        if isinstance(up, ast.Subscript) and up.value is node:
            if not isinstance(up.ctx, ast.Load) or changed_in_place(up):
                key = literal(up.slice)
                if key is None:
                    unread(up, "a field is written under a key that is not spelled out")
                else:
                    found["fields"].add(key)
        elif isinstance(up, ast.Attribute):
            call = parent[up]
            if not (isinstance(call, ast.Call) and call.func is up):
                unread(up, "a method of the row is taken and not called")
            elif up.attr in ("pop", "setdefault"):
                key = literal(call.args[0]) if call.args else None
                if key is None:
                    unread(call, "row.%s() with a key that is not spelled out" % up.attr)
                else:
                    found["fields"].add(key)
            elif up.attr == "update":
                for arg in call.args:
                    keys = [literal(key) if key is not None else None for key in arg.keys] \
                        if isinstance(arg, ast.Dict) else None
                    if keys is not None and None not in keys:
                        found["fields"].update(keys)
                    elif isinstance(arg, ast.Name):
                        found["bulk"].add((module, function, arg.id))
                    else:
                        unread(call, "row.update() with keys that are not spelled out")
                for keyword in call.keywords:
                    if keyword.arg is None:
                        unread(call, "row.update(**...) with keys that are not spelled out")
                    else:
                        found["fields"].add(keyword.arg)
            elif up.attr not in ROW_METHODS_THAT_ONLY_READ:
                unread(call, "row.%s() may change the row" % up.attr)
            elif changed_in_place(call):
                unread(call, "what row.%s() hands back is changed where it stands" % up.attr)
        elif isinstance(up, ast.Call) and node in up.args:
            handed_on(up, up.args.index(node))
        elif isinstance(up, ast.keyword) and up.arg is not None:
            handed_on(parent[up], up.arg)
        elif not isinstance(up, ast.Compare):
            unread(node, "the row is used in a way this check cannot follow (given another name, "
                         "returned, put in a list)")
    return found


class DescriptionsPointAtWhatIsThere(unittest.TestCase):
    """C434: a description that sends its reader to a function by name is only of use while
    the function is there. quizflow._save_files sent the reader to `_owed_files`, which no
    module has."""

    NAME = re.compile(r"(?<![\w.\"'/\-{<])_[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b(?!\.)")

    def test_every_private_name_a_description_mentions_is_one_the_engine_has(self):
        has, said = set(), []
        for path in engine_files():
            with open(path, encoding="utf-8") as handle:
                source = handle.read()
            for node in ast.walk(ast.parse(source, path, feature_version=(3, 8))):
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    has.add(node.name)
                elif isinstance(node, ast.Name):
                    has.add(node.id)
                elif isinstance(node, ast.Attribute):
                    has.add(node.attr)
                elif isinstance(node, ast.arg):
                    has.add(node.arg)
                elif isinstance(node, ast.keyword) and node.arg:
                    has.add(node.arg)
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    has.add(node.value)                 # a key of a table ("_log_gap") is there too
                    said.append((path, node.lineno, node.value))
            for token in tokenize.generate_tokens(io.StringIO(source).readline):
                if token.type == tokenize.COMMENT:
                    said.append((path, token.start[0], token.string))
        self.assertGreater(len(said), 3000)
        named = [(name, "%s, line %d" % (os.path.basename(path), line))
                 for path, line, text in said for name in self.NAME.findall(text)]
        self.assertGreater(len({name for name, _where in named}), 200, "the check no longer finds the names")
        self.assertEqual(sorted((name, where) for name, where in named if name not in has), [],
                         "a description names something the engine does not have")

    def test_the_check_finds_a_name_that_is_not_there(self):
        self.assertEqual(self.NAME.findall("for an amendment, see _owed_files). And quizlog._log_of, "
                                           'the key "_log_gap", a path like etta/_parts_here, and __init__'),
                         ["_owed_files"])


class ACorrectionAccountsForWhatAQuizWrites(unittest.TestCase):
    """C381: each daily rule keeps a small memory of its own on a concept's row, and a
    correction puts them back from two lists (quizflow.SCHEDULE_FIELDS and TRACKING_FIELDS).
    The lists are not kept by hand: both are read from the one table of a row's fields,
    shape.ROW, by the mark each field carries (shape.SCHEDULE, shape.TRACKING), so a field
    gets on one by being marked there. A field that is written and carries neither mark is
    caught here."""

    @classmethod
    def setUpClass(cls):
        cls.modules = engine_modules()
        cls.imports = {name: engine_imports(tree, cls.modules) for name, tree in cls.modules.items()}

    def written(self, function):
        found = row_writes(self.modules, self.imports, "quizflow", function, "row")
        self.assertEqual(found["unread"], [],
                         "the check cannot tell what this writes on the row: write each field as "
                         'row["name"] = ..., or teach row_writes to read it')
        self.assertEqual(other_ways_to_a_row(self.modules, self.imports, "quizflow", function, "row",
                                             GIVEN_THE_RECORD_AND_CHANGE_NO_ROW), [],
                         "the check follows the name `row` alone: take the row once with store.row, "
                         "under that name, and hand the record on only to a function that changes no "
                         "row (GIVEN_THE_RECORD_AND_CHANGE_NO_ROW)")
        return found

    def schedule_fields(self):
        """The fields quizflow._schedule_update hands back for _update_concept to put on the
        row in one piece (row.update(fields)), which the source does not spell out: both
        schedule rules, asked about a new row and a held one, a pass and a miss, mastery
        under the gate and over it."""
        day = datetime.date(2027, 1, 4)
        new = store.row({}, "alg_001")
        held = dict(new, attempts=3, streak=2, interval=10, due="2027-01-10", last_attempt="2026-12-31",
                    last_correct="2026-12-31")
        fields = set()
        for kind in ("standard", "review", "retry", "check", "testout", "mixed", "milestone"):
            for row in (new, held):
                for right in ([True] * 4, [True, True, True, False], [False] * 4):
                    for felt in (None, "easy", "hard"):
                        for after in (0.0, C.GATE, 1.0):
                            before = dict(row)
                            got, _quality = quizflow._schedule_update(row, {"kind": kind, "felt": felt},
                                                                      right, day, after)
                            self.assertEqual(row, before, "the schedule rule changed the row itself")
                            fields.update(got)
        return fields

    def test_the_check_sees_every_way_a_field_is_written(self):
        modules = {
            "flow": ast.parse(
                "from . import helper\n"
                "def grade(state, quiz):\n"
                "    row = dict(state)\n"
                "    seen = row['read'] or row.get('also_read') or 'in' in row\n"
                "    row['set'] = seen\n"
                "    row['added'] += 1\n"
                "    del row['deleted']\n"
                "    row.pop('popped', None)\n"
                "    row.setdefault('defaulted', 0)\n"
                "    row.update({'in_a_dict': 1}, by_keyword=2)\n"
                "    row.update(fields)\n"
                "    held = row['read_inside']['k'] or row['read_inside'].get('k') or row['read_inside'][0]\n"
                "    row['set_inside']['k'] = held\n"
                "    row['added_inside']['a']['n'] += 1\n"
                "    del row['deleted_inside'][0]\n"
                "    row['grown']['list'].append(1)\n"
                "    helper.note(quiz, row)\n"
                "    _local(entry=row)\n"
                "def _local(entry):\n"
                "    entry['in_a_local_function'] = 1\n"
                "    _local(entry)\n"),
            "helper": ast.parse(
                "def note(quiz, kept):\n"
                "    kept['in_another_module'] = quiz['id']\n"),
        }
        imports = {name: engine_imports(tree, modules) for name, tree in modules.items()}
        found = row_writes(modules, imports, "flow", "grade", "row")
        self.assertEqual(found["fields"], {"set", "added", "deleted", "popped", "defaulted", "in_a_dict",
                                           "by_keyword", "set_inside", "added_inside", "deleted_inside",
                                           "grown", "in_a_local_function", "in_another_module"})
        self.assertEqual(found["bulk"], {("flow", "grade", "fields")})
        self.assertEqual(found["unread"], [])

    def test_the_check_says_what_it_cannot_follow(self):
        for line in ("row[name] = 1", "row.pop(name)", "row.update(**fields)", "row.update(make())",
                     "row.clear()", "other = row", "return row", "kept.append(row)",
                     "nowhere(row)", "helper.nowhere(row)", "helper.note(*quiz, row)", "put = row.update",
                     "row[name]['k'] = 1", "row.get('kept', {})['k'] = 1", "row.get('kept').append(1)"):
            modules = {"flow": ast.parse("from . import helper\ndef grade(row, name):\n    %s\n" % line),
                       "helper": ast.parse("def note(quiz, kept):\n    pass\n")}
            imports = {name: engine_imports(tree, modules) for name, tree in modules.items()}
            found = row_writes(modules, imports, "flow", "grade", "row")
            self.assertEqual(len(found["unread"]), 1, line)
            self.assertEqual((found["fields"], found["bulk"]), (set(), set()), line)

    def test_the_check_says_when_a_row_is_reached_another_way(self):
        def ways(line):
            modules = {"flow": ast.parse("from . import helper, store\n"
                                         "def grade(state, cid):\n"
                                         "    row = store.row(state, cid)\n"
                                         "    %s\n"
                                         "    store.set_row(state, cid, row)\n"
                                         "def _status(state, cid):\n"
                                         "    pass\n" % line),
                       "helper": ast.parse("def note(state, cid):\n    pass\n"),
                       "store": ast.parse("def row(state, cid):\n    pass\n"
                                          "def set_row(state, cid, row):\n    pass\n")}
            imports = {name: engine_imports(tree, modules) for name, tree in modules.items()}
            return other_ways_to_a_row(modules, imports, "flow", "grade", "row", {("flow", "_status")})

        for line in ("row['set'] = 1", "done = _status(state, cid)"):
            self.assertEqual(ways(line), [], line)
        for line in ("again = store.row(state, cid)", "row, again = store.row(state, cid), 1",
                     "store.row(state, cid)['set'] = 1", "state['concepts'][cid]['set'] = 1",
                     "rows = state.get('concepts')", "helper.note(state, cid)", "kept = state",
                     "store.set_row(state, cid, {'set': 1})", "store.set_row(state, cid, dict(row, set=1))"):
            self.assertEqual(len(ways(line)), 1, line)

    def test_every_field_a_quiz_writes_is_put_back_or_listed(self):
        found = self.written("_update_concept")
        self.assertEqual(found["bulk"], {("quizflow", "_update_concept", "fields")},
                         "a row.update() whose fields the source does not spell out; only the "
                         "schedule's is checked (schedule_fields)")
        definition = function_named(self.modules["quizflow"], "_update_concept")
        made_by = [node.value.func.id if isinstance(node.value, ast.Call)
                   and isinstance(node.value.func, ast.Name) else None
                   for node in ast.walk(definition) if isinstance(node, ast.Assign)
                   and any(isinstance(name, ast.Name) and name.id == "fields"
                           for target in node.targets for name in ast.walk(target))]
        used = [node for node in ast.walk(definition) if isinstance(node, ast.Name) and node.id == "fields"]
        self.assertEqual((made_by, len(used)), (["_schedule_update"], 2),
                         "the fields put on the row in one piece are no longer simply what "
                         "_schedule_update hands back, which is all schedule_fields checks: they are "
                         "to be made once, by that function, and used once, in row.update(fields)")
        written = found["fields"] | self.schedule_fields()
        put_back = set(quizflow.SCHEDULE_FIELDS) | set(quizflow.TRACKING_FIELDS)
        self.assertEqual(len(put_back), len(quizflow.SCHEDULE_FIELDS) + len(quizflow.TRACKING_FIELDS),
                         "a field is named twice on quizflow's two lists")
        self.assertEqual(sorted(written - put_back - set(NOT_PUT_BACK_AFTER_A_QUIZ)), [],
                         "quizflow._update_concept writes a row field that a correction would not put "
                         "back: mark it shape.SCHEDULE or shape.TRACKING in shape.ROW, which puts it on "
                         "quizflow.SCHEDULE_FIELDS or TRACKING_FIELDS (and say so in "
                         "docs/design/SPEC.md), or give it a rule of its own and list it in "
                         "NOT_PUT_BACK_AFTER_A_QUIZ with that rule")
        self.assertEqual(sorted(put_back & set(NOT_PUT_BACK_AFTER_A_QUIZ)), [],
                         "put back by quizflow._restore after all: take it off NOT_PUT_BACK_AFTER_A_QUIZ")
        self.assertEqual(sorted((put_back | set(NOT_PUT_BACK_AFTER_A_QUIZ)) - written), [],
                         "no longer written by quizflow._update_concept: take it off the list")

    def test_every_field_a_sat_test_out_leaves_is_listed(self):
        found = self.written("_note_failed_testout")
        also = self.written("_note_testout_sat")        # called for a capstone left for later too
        self.assertEqual(found["bulk"] | also["bulk"], set())
        self.assertLessEqual(also["fields"], found["fields"])
        self.assertEqual(sorted(found["fields"] ^ set(LEFT_BY_A_TEST_OUT_THAT_WAS_SAT)), [],
                         "what a test-out that was only sat writes on the row, and "
                         "LEFT_BY_A_TEST_OUT_THAT_WAS_SAT, must name the same fields: a correction takes "
                         "back the mistakes (quizflow._restore_mistakes)")
        # C413: and the sitting itself, when the correction leaves the test-out too short to
        # count, by the fields _note_testout_sat writes and no fewer.
        self.assertEqual(sorted(also["fields"] ^ set(quizflow.TESTOUT_SAT_FIELDS)), [],
                         "quizflow.TESTOUT_SAT_FIELDS must name what _note_testout_sat writes on the "
                         "row: _restore_testout_sat puts those fields back")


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

    def test_no_test_file_carries_on_when_the_engine_cannot_be_imported(self):
        # C387: guards left from the time the engine was being written turned tests into skips
        # when gamify.py or store.py could not be imported. An engine module that cannot be
        # imported has to fail the tests that need it.
        here = os.path.dirname(os.path.abspath(__file__))
        guarded = []
        for name in sorted(os.listdir(here)):
            if not name.endswith(".py"):
                continue
            for node in ast.walk(parse(os.path.join(here, name))):
                if not isinstance(node, ast.Try):
                    continue
                caught = set()
                for handler in node.handlers:
                    kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
                    caught |= {kind.id if isinstance(kind, ast.Name) else None for kind in kinds}
                if not caught & {None, "ImportError", "ModuleNotFoundError", "Exception", "BaseException"}:
                    continue
                for inner in node.body:
                    if isinstance(inner, (ast.Import, ast.ImportFrom)):
                        tops = ([alias.name.split(".")[0] for alias in inner.names] if isinstance(inner, ast.Import)
                                else [(inner.module or "").split(".")[0]])
                        if set(tops) & {"etta", "ettalib"}:
                            guarded.append("%s line %d" % (name, node.lineno))
        self.assertEqual(guarded, [], "an import of the engine inside try/except: a module that cannot be "
                                      "imported must fail its tests, not skip them")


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
                              ("lesson done", "--notes-file"), ("lesson notes", "--notes-file"),
                              ("init", "--profile-file"), ("set", "--file"),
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

    def test_the_teaching_numbers_kept_beside_their_code_are_the_constants(self):
        # C349: a number that decides what is taught or asked is defined once, in constants.py;
        # the module that uses it keeps its old name for the same object.
        from ettalib import brief, mastery, quizflow, session, store
        for module, names in ((brief, ("QUIZ_MIX", "WARM_START_TESTOUT_SHARE", "HARD_EASE",
                                       "RECENT_TRANSFER_QUIZZES")),
                              (quizflow, ("QUIZ_IDS_KEPT", "CAPSTONE_TESTOUT_MODULE_SHARE")),
                              (mastery, ("REVIEW_TRANSFER", "PRACTICE_TRANSFER")),
                              (session, ("TESTOUT_MINUTES",)),
                              (store, ("QUIZ_LOOKBACK_DAYS",))):
            for name in names:
                self.assertTrue(hasattr(C, name), "constants.py does not hold " + name)
                self.assertIs(getattr(module, name), getattr(C, name), name)

    def test_the_freshness_window_in_quizzes_md_is_the_constant(self):
        # C349: "its last six quizzes" in the instructions is QUIZ_IDS_KEPT.
        from ettalib import session
        path = os.path.join(_paths.SKILL_DIR, "references", "quizzes.md")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("the concept's last %s quizzes" % session.NUMBER_WORDS[C.QUIZ_IDS_KEPT], text)

    def test_the_gate_and_window_are_stated(self):
        path = os.path.join(_paths.SKILL_DIR, "references", "engine.md")
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("last %d answers" % C.WINDOW, text)
        self.assertIn(str(C.GATE), text)
        self.assertIn(str(C.MIN_EVIDENCE_CAP), text)


if __name__ == "__main__":
    unittest.main()
