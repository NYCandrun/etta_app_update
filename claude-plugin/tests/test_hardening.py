"""Promises about the code itself, not about what it computes.

  - the skill folder is never written to at run time (with -B, and read-only)
  - every source file is valid Python 3.8, and avoids the 3.9+ library calls that a
    3.8 grammar check cannot see
  - the engine imports only the standard library, and nothing that talks to a network
  - learner text never travels on the command line: every argument that takes free text
    is on a short reviewed list, and whatever the learner typed goes in a file
  - every number references/engine.md states is a value in constants.py
  - the engine's modules do not import one another in a circle, use another module's
    private names only where listed, and leave writing files to store.py
  - every error the tutor can act on gives a fix line, and a fix line is whole sentences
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
