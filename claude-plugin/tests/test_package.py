"""tools/package.py: the files Etta is installed from.

Builds into temporary folders, never into dist/. Checks the layout of etta.plugin,
etta-plugin.zip and etta-tutor.skill, what is left out, that two builds are
byte-identical, that the build refuses a broken plugin (and then writes nothing),
and that the engine runs from an unpacked, read-only etta.plugin: doctor, then a
first session against a throwaway learner folder, leaving the unpacked plugin
exactly as it was (compared file by file, since read-only bits do not stop root).
Also checks that every slash command is for the learner to type, never run by the model.

The built-in skill check is what these tests rely on. skill-creator's
quick_validate.py is run as well only when $ETTA_SKILL_VALIDATOR names it, so the
result does not depend on what is installed outside the project.
"""

import hashlib
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

import _paths

PACKAGE = os.path.join(_paths.TOOLS_DIR, "package.py")
PLUGIN_DIR = _paths.PLUGIN_DIR
SKILL_REL = "skills/etta-tutor/"
ENGINE = "scripts/etta.py"
NOW = "2026-12-21T15:00:00Z"
EXCLUDED_NAMES = ("__pycache__", ".DS_Store")
PLUGIN_TOP = {".claude-plugin", "README.md", "commands", "agents", "skills"}


def load_tool():
    spec = importlib.util.spec_from_file_location("etta_package_tool", PACKAGE)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


def validator():
    # C321: the outside validator is used only when the environment names it. It was
    # once looked for at a fixed path in one account's folder, so the same tests ran
    # different checks on different machines.
    return os.environ.get("ETTA_SKILL_VALIDATOR") or "none"


VALIDATOR = validator()


def run_package(out, plugin_dir=None, validator=VALIDATOR, env=None):
    command = [sys.executable, "-B", PACKAGE, "--out", out]
    if validator is not None:
        command += ["--validator", validator]
    if plugin_dir:
        command += ["--plugin-dir", plugin_dir]
    done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300,
                          env=env)
    return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")


def without_validator_setting():
    """The environment with no ETTA_SKILL_VALIDATOR in it."""
    return {k: v for k, v in os.environ.items() if k != "ETTA_SKILL_VALIDATOR"}


def shipped_files(plugin_dir):
    """{path relative to the plugin: bytes} for every file a package should hold."""
    files = {}
    for folder, dirs, names in os.walk(plugin_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in names:
            if name.endswith(".pyc") or name == ".DS_Store":
                continue
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, plugin_dir).replace(os.sep, "/")
            with open(path, "rb") as handle:
                files[rel] = handle.read()
    return files


def tree_digest(root):
    """{relative path: sha256 or 'dir'} of everything under root."""
    seen = {}
    for folder, dirs, names in os.walk(root):
        for name in dirs:
            seen[os.path.relpath(os.path.join(folder, name), root)] = "dir"
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as handle:
                seen[os.path.relpath(path, root)] = hashlib.sha256(handle.read()).hexdigest()
    return seen


def set_writable(root, writable):
    """Make a whole tree read-only, or writable again by its owner; execute bits are kept."""
    def change(path):
        mode = stat.S_IMODE(os.lstat(path).st_mode)
        os.chmod(path, (mode | stat.S_IWUSR) if writable else (mode & ~0o222))
    change(root)
    for folder, dirs, names in os.walk(root):
        for name in dirs + names:
            change(os.path.join(folder, name))


def unpack(archive, dest):
    """Extract with the modes stored in the archive (zipfile alone drops them)."""
    with zipfile.ZipFile(archive) as zipped:
        for info in zipped.infolist():
            path = zipped.extract(info, dest)
            os.chmod(path, (info.external_attr >> 16) & 0o777)


class Built(unittest.TestCase):
    """One real build (and a second, to compare), shared by the read-only tests."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="etta-package-")
        cls.out = os.path.join(cls.tmp, "dist")
        cls.code, cls.stdout, cls.stderr = run_package(cls.out)
        cls.out2 = os.path.join(cls.tmp, "dist2")
        cls.code2 = run_package(cls.out2)[0]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def path(self, name, out=None):
        return os.path.join(out or self.out, name)

    def read(self, name, out=None):
        with open(self.path(name, out), "rb") as handle:
            return handle.read()

    def test_build_succeeds_and_reports_each_file(self):
        self.assertEqual(self.code, 0, self.stderr)
        self.assertEqual(self.stderr, "")
        self.assertEqual(sorted(os.listdir(self.out)),
                         [".gitignore", "etta-plugin.zip", "etta-tutor.skill", "etta.plugin"])
        for name in ("etta.plugin", "etta-plugin.zip", "etta-tutor.skill"):
            with zipfile.ZipFile(self.path(name)) as archive:
                count = len(archive.infolist())
            lines = [l for l in self.stdout.splitlines() if l.endswith(" " + self.path(name))
                     or (" %s " % self.path(name)) in l]
            self.assertEqual(len(lines), 1, self.stdout)
            self.assertIn("%d bytes" % os.path.getsize(self.path(name)), lines[0])
            self.assertIn("%d entries" % count, lines[0])

    def test_the_curriculum_builds_notes_are_shown(self):
        # C315: the build's notes were captured and shown only when it failed, so nobody
        # packaging the plugin saw what the build had left out or remarked on.
        lines = [line for line in self.stdout.splitlines() if line.startswith("curriculum note: ")]
        self.assertEqual(lines, ["curriculum note: thermodynamics has concepts that build on "
                                 "quantum_mechanics, a later subject; they stay locked until then"],
                         self.stdout)

    def test_gitignore_ignores_everything_but_itself(self):
        self.assertEqual(self.read(".gitignore").decode().split(), ["*", "!.gitignore"])

    def test_zip_copy_is_identical(self):
        self.assertEqual(self.read("etta.plugin"), self.read("etta-plugin.zip"))

    def test_two_builds_are_byte_identical(self):
        self.assertEqual(self.code2, 0)
        for name in ("etta.plugin", "etta-plugin.zip", "etta-tutor.skill", ".gitignore"):
            self.assertEqual(self.read(name), self.read(name, self.out2), name)

    def test_plugin_holds_exactly_the_plugin_folder(self):
        expected = shipped_files(PLUGIN_DIR)
        with zipfile.ZipFile(self.path("etta.plugin")) as archive:
            self.assertIsNone(archive.testzip())
            names = archive.namelist()
            self.assertEqual(names, sorted(names), "entries are sorted")
            self.assertEqual(set(names), set(expected))
            for name in names:
                self.assertEqual(archive.read(name), expected[name], name)
        self.assertEqual({name.split("/")[0] for name in names}, PLUGIN_TOP)
        for required in (".claude-plugin/plugin.json", "README.md", SKILL_REL + "SKILL.md",
                         SKILL_REL + ENGINE, SKILL_REL + "data/placement.json",
                         SKILL_REL + "data/curriculum/index.json"):
            self.assertIn(required, names)
        self.assertTrue(any(n.startswith("commands/") for n in names))
        self.assertTrue(any(n.startswith("agents/") for n in names))
        for name in names:
            self.assertNotIn("bin", name.split("/")[:1])
            for part in name.split("/"):
                self.assertNotIn(part, EXCLUDED_NAMES + ("tests", "tools", "docs", "dist"), name)
            self.assertFalse(name.endswith(".pyc"), name)
            self.assertFalse(name.startswith("/") or ".." in name.split("/"), name)
        manifest = json.loads(expected[".claude-plugin/plugin.json"].decode("utf-8"))
        self.assertTrue(manifest["name"])

    def test_fixed_timestamps_and_permissions(self):
        for name in ("etta.plugin", "etta-tutor.skill"):
            with zipfile.ZipFile(self.path(name)) as archive:
                for info in archive.infolist():
                    self.assertEqual(info.date_time, (2026, 1, 1, 0, 0, 0), info.filename)
                    self.assertEqual(info.create_system, 3, info.filename)
                    self.assertEqual(info.compress_type, zipfile.ZIP_DEFLATED, info.filename)
                    mode = info.external_attr >> 16
                    self.assertTrue(stat.S_ISREG(mode), info.filename)
                    want = 0o755 if info.filename.endswith("etta-tutor/" + ENGINE) else 0o644
                    self.assertEqual(stat.S_IMODE(mode), want, info.filename)

    def test_skill_is_the_etta_tutor_folder_at_the_root(self):
        with zipfile.ZipFile(self.path("etta.plugin")) as plugin, \
                zipfile.ZipFile(self.path("etta-tutor.skill")) as skill:
            in_plugin = {n[len("skills/"):]: plugin.read(n) for n in plugin.namelist()
                         if n.startswith(SKILL_REL)}
            names = skill.namelist()
            self.assertEqual(names, sorted(names))
            self.assertEqual(set(names), set(in_plugin))
            self.assertTrue(all(n.startswith("etta-tutor/") for n in names))
            self.assertIn("etta-tutor/SKILL.md", names)
            for name in names:
                self.assertEqual(skill.read(name), in_plugin[name], name)
            self.assertEqual(sum(1 for n in names if n.endswith("/SKILL.md")), 1)

    def test_engine_runs_from_an_unpacked_read_only_plugin(self):
        work = tempfile.mkdtemp(prefix="etta-unpacked-")
        plugin = os.path.join(work, "plugin")
        unpack(self.path("etta.plugin"), plugin)
        engine = os.path.join(plugin, "skills", "etta-tutor", "scripts", "etta.py")
        self.assertTrue(os.access(engine, os.X_OK))
        set_writable(plugin, False)
        self.addCleanup(shutil.rmtree, work, True)
        self.addCleanup(set_writable, plugin, True)
        before = tree_digest(plugin)
        root = os.path.join(work, "learner")              # the folder the learner connected
        home = os.path.join(root, "Etta")
        user_home = os.path.join(work, "userhome")
        for folder in (root, user_home):
            os.makedirs(folder)
        env = {k: v for k, v in os.environ.items() if not k.startswith("ETTA_")}
        env["HOME"] = user_home

        def etta(*args):
            done = subprocess.run([sys.executable, "-B", engine, "--now", NOW] + list(args),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  cwd=user_home, env=env, timeout=120)
            context = "%s\n%s\n%s" % (args, done.stdout.decode(), done.stderr.decode())
            self.assertEqual(done.returncode, 0, context)
            self.assertEqual(done.stderr, b"", context)
            out = json.loads(done.stdout.decode("utf-8"))
            self.assertIs(out["ok"], True, context)
            return out

        doctor = etta("doctor")
        self.assertTrue(doctor["healthy"], doctor)
        self.assertEqual(doctor["curriculum"]["problems"], [])
        self.assertTrue(etta("selfcheck")["passed"])
        opened = etta("open", "--root", root)
        self.assertEqual(opened["found"], 0)
        self.assertEqual(opened["suggest_home"], home)
        created = etta("--home", home, "init", "--goal-minutes", "30")
        self.assertTrue(created["created"])
        start = etta("--home", home, "placement", "skip")["start"]["id"]
        plan = etta("--home", home, "session")
        self.assertEqual(plan["queue"][0]["id"], start)
        etta("--home", home, "brief", start, "--for", "lesson")
        etta("--home", home, "lesson", "start", start)
        self.assertEqual(etta("open", "--root", root)["found"], 1)
        doctor = etta("--home", home, "doctor")
        self.assertTrue(doctor["healthy"], doctor)
        self.assertTrue(os.path.isfile(os.path.join(home, "state.json")))
        self.assertEqual(tree_digest(plugin), before, "the engine wrote inside the plugin")

    def test_unpacked_skill_runs_on_its_own(self):
        work = tempfile.mkdtemp(prefix="etta-unpacked-")
        self.addCleanup(shutil.rmtree, work, True)
        unpack(self.path("etta-tutor.skill"), work)
        engine = os.path.join(work, "etta-tutor", "scripts", "etta.py")
        done = subprocess.run([sys.executable, "-B", engine, "--now", NOW, "doctor"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=work, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(json.loads(done.stdout.decode("utf-8"))["healthy"])


class Refusals(unittest.TestCase):
    """A broken plugin (a copy, changed one way per test) is refused and nothing is written."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-package-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.plugin = os.path.join(self.tmp, "etta")
        shutil.copytree(PLUGIN_DIR, self.plugin,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
        self.skill = os.path.join(self.plugin, "skills", "etta-tutor")
        self.out = os.path.join(self.tmp, "dist")

    def write(self, rel, text):
        path = os.path.join(self.plugin, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as handle:
            handle.write(text)

    def refused(self, *expected):
        code, stdout, stderr = run_package(self.out, self.plugin)
        self.assertEqual(code, 1, stdout + stderr)
        self.assertIn("Refusing to build", stderr)
        for words in expected:
            self.assertIn(words, stderr)
        self.assertFalse(os.path.exists(self.out), "nothing is written when the build is refused")
        return stderr

    def test_the_unchanged_copy_builds_and_leaves_out_leftovers(self):
        self.write("skills/etta-tutor/scripts/ettalib/__pycache__/store.cpython-38.pyc", "x")
        self.write("skills/etta-tutor/scripts/stray.pyc", "x")
        self.write("commands/.DS_Store", "x")
        self.write("skills/etta-tutor/evals/evals.json", "{}")
        code, stdout, stderr = run_package(self.out, self.plugin)
        self.assertEqual(code, 0, stderr)
        with zipfile.ZipFile(os.path.join(self.out, "etta.plugin")) as archive:
            names = archive.namelist()
        with zipfile.ZipFile(os.path.join(self.out, "etta-tutor.skill")) as archive:
            names += archive.namelist()
        for name in names:
            self.assertNotIn("__pycache__", name)
            self.assertNotIn(".DS_Store", name)
            self.assertNotIn("/evals/", name)
            self.assertFalse(name.endswith(".pyc"), name)

    def test_top_level_bin(self):
        self.write("bin/tool", "#!/bin/sh\n")
        self.refused("top-level bin/")

    def test_manifest_without_name(self):
        path = os.path.join(self.plugin, ".claude-plugin", "plugin.json")
        with open(path) as handle:
            manifest = json.load(handle)
        del manifest["name"]
        with open(path, "w") as handle:
            json.dump(manifest, handle)
        self.refused('has no "name"')

    def test_manifest_version_differs_from_the_engine(self):
        # A record names the version of the engine that wrote it, so the plugin's manifest
        # and the engine must give the same one.
        path = os.path.join(self.plugin, ".claude-plugin", "plugin.json")
        with open(path) as handle:
            manifest = json.load(handle)
        manifest["version"] = "0.0.1"
        with open(path, "w") as handle:
            json.dump(manifest, handle)
        self.refused("the engine says")

    def test_missing_manifest(self):
        os.remove(os.path.join(self.plugin, ".claude-plugin", "plugin.json"))
        self.refused("plugin.json")

    def test_skill_md_failing_the_validator(self):
        path = os.path.join(self.skill, "SKILL.md")
        with open(path) as handle:
            text = handle.read()
        with open(path, "w") as handle:
            handle.write(text.replace("name: etta-tutor", "name: Etta_Tutor", 1))
        self.refused("SKILL.md fails")

    def test_skill_md_with_a_key_the_validator_refuses(self):
        path = os.path.join(self.skill, "SKILL.md")
        with open(path) as handle:
            text = handle.read()
        with open(path, "w") as handle:
            handle.write(text.replace("---\n", "---\nversion: 1\n", 1))
        self.refused("SKILL.md fails")

    def test_a_second_skill_md_inside_the_skill(self):
        # C321: an upload is refused for a skill that holds more than one SKILL.md. The
        # outside validator has this rule; the built-in check must have it too, because
        # the built-in check is what runs when no validator is named.
        self.write("skills/etta-tutor/references/extra/SKILL.md", "---\nname: extra\n---\n")
        code, stdout, stderr = run_package(self.out, self.plugin, validator="none")
        self.assertEqual(code, 1, stdout + stderr)
        self.assertIn("Refusing to build", stderr)
        self.assertIn("SKILL.md fails", stderr)
        self.assertIn("references/extra/SKILL.md", stderr)
        self.assertFalse(os.path.exists(self.out), "nothing is written when the build is refused")

    def test_a_skill_md_that_is_not_packaged_does_not_count(self):
        # C321: the folders left out of the skill package (evals/ at the skill's root,
        # __pycache__ and node_modules anywhere) may hold a SKILL.md without harm.
        self.write("skills/etta-tutor/evals/SKILL.md", "x\n")
        self.write("skills/etta-tutor/references/__pycache__/SKILL.md", "x\n")
        self.write("skills/etta-tutor/references/node_modules/pkg/SKILL.md", "x\n")
        code, stdout, stderr = run_package(self.out, self.plugin, validator="none")
        self.assertEqual(code, 0, stderr)
        with zipfile.ZipFile(os.path.join(self.out, "etta-tutor.skill")) as archive:
            names = archive.namelist()
        self.assertEqual([n for n in names if n.endswith("SKILL.md")], ["etta-tutor/SKILL.md"])

    def test_a_validator_that_is_named_but_missing(self):
        # C321: naming a validator is asking for it, so a path that is not there refuses.
        missing = os.path.join(self.tmp, "nowhere", "quick_validate.py")
        code, stdout, stderr = run_package(self.out, self.plugin, validator=missing)
        self.assertEqual(code, 1, stdout + stderr)
        self.assertIn("was not found", stderr)
        self.assertIn("--validator none", stderr)
        self.assertFalse(os.path.exists(self.out))
        env = dict(without_validator_setting(), ETTA_SKILL_VALIDATOR=missing)
        code, stdout, stderr = run_package(self.out, self.plugin, validator=None, env=env)
        self.assertEqual(code, 1, stdout + stderr)
        self.assertIn("was not found", stderr)
        self.assertFalse(os.path.exists(self.out))

    def test_a_named_validator_is_run_and_can_refuse(self):
        # C321: an outside validator still runs when it is named, by option or by the
        # environment, and its refusal stops the build.
        for verdict, code_wanted in (("print('Skill is valid!')", 0),
                                     ("import sys; print('Found 2 SKILL.md files'); sys.exit(1)", 1)):
            script = os.path.join(self.tmp, "validator_%d.py" % code_wanted)
            with open(script, "w") as handle:
                handle.write(verdict + "\n")
            out = os.path.join(self.tmp, "dist_%d" % code_wanted)
            for by_option in (True, False):
                env = without_validator_setting()
                if not by_option:
                    env["ETTA_SKILL_VALIDATOR"] = script
                code, stdout, stderr = run_package(out, self.plugin, env=env,
                                                   validator=script if by_option else None)
                self.assertEqual(code, code_wanted, stdout + stderr)
                if code_wanted:
                    self.assertIn("SKILL.md fails validator_1.py: Found 2 SKILL.md files", stderr)
                    self.assertFalse(os.path.exists(out))
                else:
                    self.assertIn("validator: validator_0.py: Skill is valid!", stdout)

    def test_front_matter_a_strict_yaml_parser_refuses(self):
        # An unquoted ": " inside a value is a YAML error ("mapping values are not
        # allowed here"); Claude Code tolerates it, a stricter host may drop the command.
        self.write("commands/extra.md", "---\ndescription: Show progress: where things stand\n---\n\nBody.\n")
        self.write("agents/extra.md", "---\nname: extra\ndescription: [a list, not text]\n---\n\nBody.\n")
        self.refused("commands/extra.md front matter description is not plain YAML",
                     "agents/extra.md front matter description is not plain YAML")

    def test_quoted_front_matter_is_accepted(self):
        self.write("commands/extra.md", '---\ndescription: "Show progress: where things stand"\n---\n\nBody.\n')
        code, stdout, stderr = run_package(self.out, self.plugin)
        self.assertEqual(code, 0, stderr)

    def test_development_files_inside_the_plugin(self):
        for rel in ("tests/test_x.py", "tools/build.py", "docs/SPEC.md",
                    "skills/etta-tutor/scripts/test_engine.py"):
            self.write(rel, "x\n")
        stderr = self.refused("tests/", "tools/", "docs/", "test_engine.py")
        self.assertIn("development folder", stderr)

    def test_output_inside_the_plugin(self):
        self.out = os.path.join(self.plugin, "out")
        self.refused("inside the plugin folder")

    def test_symbolic_link(self):
        os.symlink(os.path.join(self.tmp), os.path.join(self.plugin, "commands", "elsewhere"))
        self.refused("symbolic link")

    def test_curriculum_out_of_date(self):
        path = os.path.join(self.skill, "data", "placement.json")
        with open(path, "a") as handle:
            handle.write(" ")
        self.refused("out of date", "placement.json differs")

    def test_curriculum_file_edited_by_hand(self):
        path = os.path.join(self.skill, "data", "curriculum", "index.json")
        with open(path, "ab") as handle:
            handle.write(b"\n")
        self.refused("out of date", "index.json differs")

    def test_curriculum_file_missing(self):
        os.remove(os.path.join(self.skill, "data", "curriculum", "algebra.json"))
        self.refused("algebra.json is missing")

    def test_curriculum_data_missing(self):
        shutil.rmtree(os.path.join(self.skill, "data"))
        self.refused("missing")


class TheDefaultValidator(unittest.TestCase):
    """C321: with no validator named, the build runs its own check alone and says so. The
    tool once fell back to a path inside one account's private folder."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-package-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = os.path.join(self.tmp, "dist")

    def test_no_validator_named_runs_the_built_in_check_alone_and_says_so(self):
        code, stdout, stderr = run_package(self.out, validator=None, env=without_validator_setting())
        self.assertEqual(code, 0, stderr)
        lines = [line for line in stdout.splitlines() if line.startswith("validator: ")]
        self.assertEqual(len(lines), 1, stdout)
        self.assertIn("built-in check only", lines[0])
        self.assertIn("no outside validator was named", lines[0])
        self.assertNotIn("--validator none", lines[0], "that option was not given")
        named = os.path.join(self.tmp, "named")
        code, said, stderr = run_package(named, validator="none", env=without_validator_setting())
        self.assertEqual(code, 0, stderr)
        self.assertIn("built-in check only (--validator none)", said)
        # Set in the environment instead (as the automatic check does), the line names the
        # setting, not an option that was not given.
        by_setting = os.path.join(self.tmp, "by-setting")
        env = dict(without_validator_setting(), ETTA_SKILL_VALIDATOR="none")
        code, said, stderr = run_package(by_setting, validator=None, env=env)
        self.assertEqual(code, 0, stderr)
        self.assertIn("built-in check only (ETTA_SKILL_VALIDATOR is none)", said)
        self.assertNotIn("--validator none", said)
        for name in ("etta.plugin", "etta-plugin.zip", "etta-tutor.skill"):
            with open(os.path.join(self.out, name), "rb") as one, \
                    open(os.path.join(named, name), "rb") as two:
                self.assertEqual(one.read(), two.read(), name)

    def test_the_tool_names_no_path_on_one_machine(self):
        tool = load_tool()
        self.assertFalse(hasattr(tool, "DEFAULT_VALIDATOR"))
        with open(PACKAGE, encoding="utf-8") as handle:
            source = handle.read()
        for words in ("/root/", "/home/", "/Users/", ".claude/skills"):
            self.assertNotIn(words, source)
        done = subprocess.run([sys.executable, "-B", PACKAGE, "--help"], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=60, env=without_validator_setting())
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("ETTA_SKILL_VALIDATOR", done.stdout.decode("utf-8"))


class CommandsAreOnlyForTheLearnerToType(unittest.TestCase):
    """The slash commands are shortcuts the learner types. The tutor must not run one on its
    own (it has the etta-tutor skill for that), so each says disable-model-invocation."""

    def test_every_command_front_matter_turns_off_model_invocation(self):
        folder = os.path.join(PLUGIN_DIR, "commands")
        names = sorted(name for name in os.listdir(folder) if name.endswith(".md"))
        self.assertTrue(names, "no commands found in %s" % folder)
        for name in names:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                text = handle.read()
            front = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
            self.assertIsNotNone(front, "%s has no front matter" % name)
            self.assertIn("disable-model-invocation: true", front.group(1).split("\n"), name)


if __name__ == "__main__":
    unittest.main()
