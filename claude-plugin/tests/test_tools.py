"""The development tools that run the tests and publish a release.

tools/check.py: runs every test file in a process of its own and reports each one. It is
tried here on small made-up test folders, and on two quick real files; it is never run
here on the whole suite, which would run this file again.

tools/release.py: copies a build and the public repository's own pages into a checkout of
the public repository and checks the copy. It is tried only on temporary git repositories
made for the test: a small development repository (a copy of the plugin and the tools, a
tests folder with one quick file, and short pages in public/) and an empty public one.

tools/typecheck.py: runs mypy over the engine's six annotated modules for whoever has
mypy. It is tried here with a stand-in for mypy, so these tests need none.
"""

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
import tempfile
import unittest
import zipfile

import _paths

CHECK = os.path.join(_paths.TOOLS_DIR, "check.py")
RELEASE = os.path.join(_paths.TOOLS_DIR, "release.py")
TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PACKAGES = ("etta-plugin.zip", "etta-tutor.skill", "etta.plugin")
# The public repository's own pages as the small development repository of these tests
# holds them, {file in public/: (path in the public checkout, text)}. The first is what the
# public checkout of these tests starts with.
PAGES = {"README.md": ("README.md", "The public repository.\n"),
         "CLAUDE-page.md": ("CLAUDE.md", "Start the tutor. The tests: about {{tests}} of them.\n"),
         "index.md": ("index.md", "Every file. This is version {{version}}, {{version}}.\n"),
         "gitignore": (".gitignore", "state.json\nPROGRESS.md\n!/etta/commands/progress.md\n"),
         "marketplace.json": (".claude-plugin/marketplace.json", '{"name": "etta-plugins"}\n')}
ADDED = " ".join(there for _here, (there, _text) in PAGES.items())
GIT_ENV = {"GIT_AUTHOR_NAME": "Etta tests", "GIT_AUTHOR_EMAIL": "tests@example.invalid",
           "GIT_COMMITTER_NAME": "Etta tests", "GIT_COMMITTER_EMAIL": "tests@example.invalid",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}

PASSES = '''import unittest


class Good(unittest.TestCase):
    def test_one(self):
        self.assertEqual(1 + 1, 2)

    def test_two(self):
        self.assertTrue(True)
'''
FAILS = '''import unittest


class Bad(unittest.TestCase):
    def test_wrong(self):
        self.assertEqual(1 + 1, 3, "the sum went wrong")
'''
SKIPS = '''import unittest


class Skippy(unittest.TestCase):
    def test_runs(self):
        pass

    @unittest.skip("not here")
    def test_left_out(self):
        pass
'''
NO_TESTS = '''VALUE = 1
'''
WILL_NOT_IMPORT = '''import a_module_that_does_not_exist
'''


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CheckOnMadeUpFolders(unittest.TestCase):
    """check.py against a folder of small test files written for the purpose."""

    def setUp(self):
        self.check = load(CHECK, "etta_check_tool")
        self.tmp = tempfile.mkdtemp(prefix="etta-check-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.said = []

    def write(self, **files):
        for name, text in files.items():
            with open(os.path.join(self.tmp, name + ".py"), "w") as handle:
                handle.write(text)

    def main(self, *argv):
        self.said = []
        code = self.check.main(list(argv), tests_dir=self.tmp, say=self.said.append)
        return code, "\n".join(self.said)

    def line(self, name):
        found = [line for line in self.said if (" " + name + " ") in line and "tests" in line]
        self.assertEqual(len(found), 1, self.said)
        return found[0]

    def test_every_file_passing(self):
        self.write(test_a=PASSES, test_b=PASSES, test_thing_support=NO_TESTS, helper=FAILS)
        code, said = self.main()
        self.assertEqual(code, 0, said)
        self.assertTrue(self.line("test_a").startswith("ok "), said)
        self.assertIn("2 tests", self.line("test_a"))
        self.assertTrue(self.line("test_thing_support").startswith("no tests "), said)
        self.assertNotIn("helper", said, "only test_*.py files are run")
        self.assertIn("3 files: 2 passed, 0 failed, 1 with no tests of their own. 4 tests.", said)
        self.assertNotIn("FAILED", said)

    def test_one_failing_file_fails_the_run_and_its_output_is_shown(self):
        self.write(test_a=PASSES, test_b=FAILS, test_c=PASSES)
        code, said = self.main("--jobs", "2")
        self.assertEqual(code, 1, said)
        self.assertTrue(self.line("test_b").startswith("FAILED "), said)
        self.assertTrue(self.line("test_a").startswith("ok "), said)
        self.assertTrue(self.line("test_c").startswith("ok "), said)
        self.assertIn("the sum went wrong", said)
        self.assertIn("3 files: 2 passed, 1 failed", said)
        self.assertEqual(self.said[-1], "FAILED: test_b")

    def test_a_file_that_cannot_be_imported_fails(self):
        self.write(test_a=PASSES, test_broken=WILL_NOT_IMPORT)
        code, said = self.main()
        self.assertEqual(code, 1, said)
        self.assertTrue(self.line("test_broken").startswith("FAILED "), said)
        self.assertIn("a_module_that_does_not_exist", said)

    def test_a_test_file_with_no_tests_fails_unless_it_is_a_support_file(self):
        self.write(test_a=PASSES, test_empty=NO_TESTS, test_x_support=NO_TESTS)
        code, said = self.main()
        self.assertEqual(code, 1, said)
        self.assertTrue(self.line("test_empty").startswith("FAILED "), said)
        self.assertIn("test_empty ran no tests", said)
        self.assertTrue(self.line("test_x_support").startswith("no tests "), said)

    def test_skipped_tests_are_counted_and_shown(self):
        self.write(test_s=SKIPS)
        code, said = self.main()
        self.assertEqual(code, 0, said)
        self.assertIn("(1 skipped)", self.line("test_s"))
        self.assertIn("2 tests, 1 skipped.", said)

    def test_named_files_only(self):
        self.write(test_a=PASSES, test_b=FAILS)
        code, said = self.main("test_a.py", "test_a")
        self.assertEqual(code, 0, said)
        self.assertIn("1 files: 1 passed", said)
        self.assertNotIn("test_b", said)
        code, said = self.main("test_a", "test_nowhere")
        self.assertEqual(code, 2, said)
        self.assertIn("No such test file", said)
        self.assertIn("test_nowhere", said)

    def test_fast_leaves_out_the_slow_files(self):
        slow = self.check.SLOW[0]
        self.write(test_a=PASSES, **{slow: FAILS})
        code, said = self.main("--fast")
        self.assertEqual(code, 0, said)
        self.assertNotIn(slow, said)
        self.assertIn("1 files: 1 passed", said)
        code, said = self.main()
        self.assertEqual(code, 1, said)
        code, said = self.main("--fast", slow)
        self.assertEqual(code, 2, said)
        self.assertIn("No test files to run", said)

    def test_a_slow_file_outside_the_list_is_named(self):
        # Slow is judged against the SLOW files of the same run, so a slow machine does
        # not make every file look slow; a run without them (--fast) says nothing.
        slow = {name: "import time\ntime.sleep(1.5)\n" + PASSES for name in self.check.SLOW[:3]}
        self.write(test_a=PASSES, test_long="import time\ntime.sleep(4)\n" + PASSES, **slow)
        code, said = self.main()
        self.assertEqual(code, 0, said)
        notes = [line for line in self.said if line.startswith("Note: ")]
        self.assertEqual(len(notes), 1, said)
        self.assertIn("Note: test_long took", notes[0])
        self.assertIn("add it there", notes[0])
        code, said = self.main("--fast")
        self.assertEqual(code, 0, said)
        self.assertNotIn("Note:", said)

    def test_a_file_still_running_at_the_time_limit_fails(self):
        # The limit is long enough for test_a to finish on a machine that is busy.
        self.write(test_a=PASSES, test_hangs="import time\ntime.sleep(60)\n")
        self.check.FILE_TIMEOUT_SECONDS = 5
        code, said = self.main()
        self.assertEqual(code, 1, said)
        self.assertTrue(self.line("test_hangs").startswith("FAILED "), said)
        self.assertIn("still running after 5 seconds", said)
        self.assertTrue(self.line("test_a").startswith("ok "), said)


class CheckOnTheRealTests(unittest.TestCase):

    def test_the_command_runs_two_quick_real_files(self):
        done = subprocess.run([sys.executable, "-B", CHECK, "test_engine_sm2", "test_engine_support"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        said = done.stdout.decode("utf-8")
        self.assertEqual(done.returncode, 0, said + done.stderr.decode("utf-8"))
        self.assertEqual(done.stderr, b"")
        self.assertRegex(said, r"(?m)^ok +test_engine_sm2 +\d+ tests")
        self.assertRegex(said, r"(?m)^no tests +test_engine_support +0 tests")
        self.assertIn("2 files: 1 passed, 0 failed, 1 with no tests of their own.", said)

    def test_the_command_exits_1_when_a_file_fails(self):
        tmp = tempfile.mkdtemp(prefix="etta-check-")
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, "tools"))
        os.makedirs(os.path.join(tmp, "tests"))
        shutil.copy(CHECK, os.path.join(tmp, "tools", "check.py"))
        with open(os.path.join(tmp, "tests", "test_bad.py"), "w") as handle:
            handle.write(FAILS)
        done = subprocess.run([sys.executable, "-B", os.path.join(tmp, "tools", "check.py")],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
        self.assertEqual(done.returncode, 1, done.stdout.decode("utf-8"))
        self.assertIn("FAILED: test_bad", done.stdout.decode("utf-8"))

    def test_every_slow_file_named_is_a_test_file(self):
        check = load(CHECK, "etta_check_tool")
        every = check.test_files()
        self.assertEqual(every, check.test_files(TESTS_DIR))
        self.assertIn("test_tools", every)
        for name in check.SLOW:
            self.assertIn(name, every, "SLOW in tools/check.py names a file that is not there")
        self.assertEqual(sorted(check.SLOW), list(check.SLOW), "keep SLOW sorted")
        self.assertEqual(len(set(check.SLOW)), len(check.SLOW))
        fast = [name for name in every if name not in check.SLOW]
        for name in ("test_store", "test_hardening", "test_instructions", "test_quizflow"):
            self.assertIn(name, fast)
        # test_tools_teaching plays whole conversations with a made-up model and takes close
        # to two minutes, so `--fast` leaves it out.
        self.assertIn("test_tools_teaching", check.SLOW)

    def test_the_files_that_take_minutes_are_left_out_of_the_fast_set(self):
        # NEW-4 (end review of 1.15): test_tools_teaching takes more than two and a half
        # minutes alone, and the whole run's own note asked for it to be listed; --fast is
        # said to take about a minute.
        check = load(CHECK, "etta_check_tool")
        for name in ("test_cli", "test_tools", "test_tools_teaching"):
            self.assertIn(name, check.SLOW)


def git(repo, *args):
    """Run git in a repository made for the test; returns what it printed."""
    done = subprocess.run(["git", "-C", repo] + list(args), stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=dict(os.environ, **GIT_ENV), timeout=120)
    if done.returncode != 0:
        raise AssertionError("git %s: %s" % (" ".join(args), done.stderr.decode("utf-8", "replace")))
    return done.stdout.decode("utf-8")


def tree(root):
    """{path relative to root: bytes} of every file under root."""
    files = {}
    for folder, _dirs, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as handle:
                files[os.path.relpath(path, root).replace(os.sep, "/")] = handle.read()
    return files


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class Release(unittest.TestCase):
    """tools/release.py, run from a small development repository into a public one. Both
    are temporary git repositories made here; the real public checkout is never named."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="etta-release-")
        cls.template = os.path.join(cls.tmp, "template")
        base = os.path.join(cls.template, "claude-plugin")
        leftovers = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
        shutil.copytree(_paths.PLUGIN_DIR, os.path.join(base, "etta"), ignore=leftovers)
        os.makedirs(os.path.join(base, "tools"))
        for name in ("release.py", "package.py", "check.py", "build_curriculum.py"):
            shutil.copy(os.path.join(_paths.TOOLS_DIR, name), os.path.join(base, "tools", name))
        shutil.copytree(_paths.CURRICULUM_SRC_DIR, os.path.join(base, "tools", "curriculum_src"),
                        ignore=leftovers)
        os.makedirs(os.path.join(base, "tests"))
        with open(os.path.join(base, "tests", "test_quick.py"), "w") as handle:
            handle.write(PASSES)
        os.makedirs(os.path.join(base, "public"))
        for name, (_there, text) in PAGES.items():
            with open(os.path.join(base, "public", name), "w") as handle:
                handle.write(text)
        with open(os.path.join(cls.template, ".gitignore"), "w") as handle:
            handle.write("__pycache__/\n*.pyc\n")
        git(cls.template, "init", "-q")
        git(cls.template, "add", "-A")
        git(cls.template, "commit", "-q", "-m", "The development repository")
        cls.shipped = tree(os.path.join(base, "etta"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.work = tempfile.mkdtemp(prefix="etta-release-")
        self.addCleanup(shutil.rmtree, self.work, True)
        self.dev = os.path.join(self.work, "dev")
        shutil.copytree(self.template, self.dev)
        self.base = os.path.join(self.dev, "claude-plugin")
        self.public = os.path.join(self.work, "public")
        os.makedirs(self.public)
        with open(os.path.join(self.public, "README.md"), "w") as handle:
            handle.write(PAGES["README.md"][1])
        git(self.public, "init", "-q")
        git(self.public, "add", "-A")
        git(self.public, "commit", "-q", "-m", "The public pages")

    def release(self, public=None, **settings):
        env = {k: v for k, v in os.environ.items() if k != "ETTA_SKILL_VALIDATOR"}
        env.update(GIT_ENV)
        env.update(settings)
        done = subprocess.run([sys.executable, "-B", os.path.join(self.base, "tools", "release.py"),
                               public or self.public], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=env, cwd=self.work, timeout=600)
        return done.returncode, done.stdout.decode("utf-8"), done.stderr.decode("utf-8")

    def released(self):
        code, stdout, stderr = self.release()
        self.assertEqual(code, 0, stdout + stderr)
        return stdout

    def refused(self, *expected, **named):
        code, stdout, stderr = self.release(named.get("public"))
        self.assertEqual(code, 1, stdout + stderr)
        self.assertIn("Refusing to release", stderr)
        for words in expected:
            self.assertIn(words, stderr)
        return stderr

    def edit(self, rel, change):
        path = os.path.join(self.base, *rel.split("/"))
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        changed = change(text)
        self.assertNotEqual(changed, text, rel)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(changed)

    def set_version(self, version):
        self.edit("etta/.claude-plugin/plugin.json",
                  lambda text: re.sub(r'"version": "[^"]+"', '"version": "%s"' % version, text))
        self.edit("etta/skills/etta-tutor/scripts/ettalib/constants.py",
                  lambda text: re.sub(r'(?m)^SKILL_VERSION = "[^"]+"$',
                                      'SKILL_VERSION = "%s"' % version, text))

    def commit(self, repo, message):
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", message)

    def version(self):
        return re.search(r'"version": "([^"]+)"',
                         self.shipped[".claude-plugin/plugin.json"].decode("utf-8")).group(1)

    def test_a_release_writes_the_plugin_and_the_packages_and_runs_no_git_command(self):
        stdout = self.released()
        self.assertEqual(tree(os.path.join(self.public, "etta")), self.shipped)
        engine = os.path.join(self.public, "etta", "skills", "etta-tutor", "scripts", "etta.py")
        self.assertTrue(os.access(engine, os.X_OK))
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.public, "etta", "README.md")).st_mode)
                         & 0o111, 0)
        downloads = os.path.join(self.public, "downloads")
        self.assertEqual(sorted(os.listdir(downloads)), ["SHA256SUMS"] + sorted(PACKAGES))
        with zipfile.ZipFile(os.path.join(downloads, "etta.plugin")) as archive:
            self.assertEqual({name: archive.read(name) for name in archive.namelist()}, self.shipped)
        with open(os.path.join(downloads, "SHA256SUMS"), encoding="ascii") as handle:
            sums = handle.read()
        wanted = ""
        for name in sorted(PACKAGES):
            with open(os.path.join(downloads, name), "rb") as handle:
                wanted += "%s  %s\n" % (hashlib.sha256(handle.read()).hexdigest(), name)
        self.assertEqual(sums, wanted)
        # The commands are printed for a person to run; the tool ran none of them.
        version = self.version()
        commit = git(self.dev, "rev-parse", "HEAD").strip()
        self.assertIn("add -A etta downloads " + ADDED, stdout)
        self.assertIn("tag v%s" % version, stdout)
        self.assertIn(commit[:12], stdout)
        self.assertIn("Nothing was committed, tagged or pushed", stdout)
        self.assertEqual(git(self.public, "rev-list", "--count", "HEAD").strip(), "1")
        self.assertEqual(git(self.public, "tag", "-l"), "")
        self.assertEqual(git(self.dev, "tag", "-l"), "")
        self.assertEqual(git(self.dev, "status", "--porcelain"), "", "the release wrote in the "
                         "development repository")
        # C323: the release also writes the public repository's own pages. The README of
        # this public checkout is already the one the development repository holds.
        self.assertEqual(sorted(line[3:] for line in
                                git(self.public, "status", "--porcelain").splitlines()),
                         [".claude-plugin/", ".gitignore", "CLAUDE.md", "downloads/", "etta/",
                          "index.md"])

    def test_the_public_pages_are_written_from_this_repository_and_filled_in(self):
        # C323: the public README, CLAUDE.md, index, ignore file and marketplace file were
        # edited by hand in the public repository, where no test read them. They are kept
        # in public/ here and the release writes them, with the version and the number of
        # tests filled in.
        self.released()
        version = self.version()
        wanted = {there: text.replace("{{version}}", version).replace("{{tests}}", "2")
                  for there, text in PAGES.values()}
        for there, text in wanted.items():
            with open(os.path.join(self.public, *there.split("/")), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), text, there)
        self.assertIn(version + ", " + version, wanted["index.md"])
        self.commit(self.public, "Version " + version)
        # A page changed by hand in the public checkout is put back, and a changed page
        # here is still to be committed there under a version that is already published.
        with open(os.path.join(self.public, "CLAUDE.md"), "a") as handle:
            handle.write("Edited where no test reads it.\n")
        self.released()
        self.assertEqual(git(self.public, "status", "--porcelain"), "")
        self.edit("public/index.md", lambda text: text + "One more line.\n")
        self.commit(self.dev, "A page changed")
        stdout = self.released()
        self.assertEqual(git(self.public, "status", "--porcelain").strip(), "M index.md")
        self.assertNotIn("nothing new to commit", stdout)
        self.assertIn("add -A etta downloads " + ADDED, stdout)

    def test_a_missing_page_or_an_unknown_blank_stops_the_release(self):
        self.edit("public/CLAUDE-page.md", lambda text: text + "Built on {{date}}.\n")
        self.commit(self.dev, "A blank the tool does not fill")
        stderr = self.refused("{{date}}", "CLAUDE-page.md", "{{version}} and {{tests}}")
        self.assertNotIn("Traceback", stderr)
        self.assertEqual(sorted(os.listdir(self.public)), [".git", "README.md"])
        git(self.dev, "rm", "-q", "claude-plugin/public/CLAUDE-page.md", "claude-plugin/public/gitignore")
        self.commit(self.dev, "Two pages gone")
        self.refused("CLAUDE-page.md is missing", "gitignore is missing", ".gitignore")
        self.assertEqual(sorted(os.listdir(self.public)), [".git", "README.md"])

    def test_the_number_of_tests_is_rounded_down_to_a_hundred(self):
        tool = load(RELEASE, "etta_release_tool_numbers")
        self.assertEqual([tool.tests_as_written(count) for count in (2, 99, 100, 3199, 3200, 3251)],
                         ["2", "99", "100", "3,100", "3,200", "3,200"])
        pages = tool.filled({"README.md": b"Version {{version}}, about {{tests}} tests."}, "9.9.9", 3251)
        self.assertEqual(pages, {"README.md": b"Version 9.9.9, about 3,200 tests."})
        self.assertEqual(tool.TOTALS.match("74 files: 70 passed, 0 failed, 4 with no tests of their "
                                           "own. 3251 tests, 3 skipped. 900 seconds of testing in "
                                           "240 seconds.").group(1), "3251")

    def test_a_development_tree_with_uncommitted_changes_is_refused(self):
        self.edit("etta/README.md", lambda text: text + "\nA line not committed.\n")
        stderr = self.refused("uncommitted", "claude-plugin/etta/README.md")
        self.assertEqual(sorted(os.listdir(self.public)), [".git", "README.md"])
        git(self.dev, "checkout", "-q", "--", ".")
        with open(os.path.join(self.base, "etta", "skills", "etta-tutor", "references",
                               "new-page.md"), "w") as handle:
            handle.write("A file git has not been told about.\n")
        self.refused("uncommitted", "new-page.md")
        self.assertEqual(sorted(os.listdir(self.public)), [".git", "README.md"])
        self.assertNotIn("Traceback", stderr)

    def test_a_failing_test_stops_the_release(self):
        with open(os.path.join(self.base, "tests", "test_bad.py"), "w") as handle:
            handle.write(FAILS)
        self.commit(self.dev, "A test that fails")
        code, stdout, stderr = self.release()
        self.assertEqual(code, 1, stdout + stderr)
        self.assertIn("FAILED: test_bad", stdout)
        self.assertIn("Refusing to release", stderr)
        self.assertIn("the tests did not all pass", stderr)
        self.assertEqual(sorted(os.listdir(self.public)), [".git", "README.md"])

    def test_the_tests_are_run_on_the_engine_that_is_released(self):
        # tests/_paths.py lets a setting point the tests at another copy of the engine
        # (ETTA_SKILL_DIR and the like). Left in place for the release's test run, the
        # suite could pass on that copy while a different engine was published.
        with open(os.path.join(self.base, "tests", "test_settings.py"), "w") as handle:
            handle.write("import os\nimport unittest\n\n\nclass Settings(unittest.TestCase):\n"
                         "    def test_none_points_elsewhere(self):\n"
                         "        self.assertEqual(sorted(name for name in os.environ\n"
                         "                                if name.startswith('ETTA_')), ['ETTA_SKILL_VALIDATOR'])\n")
        self.commit(self.dev, "A test that sees the settings")
        elsewhere = os.path.join(self.work, "another-engine")
        code, stdout, stderr = self.release(ETTA_SKILL_DIR=elsewhere, ETTA_SCRIPTS_DIR=elsewhere,
                                            ETTA_SKILL_VALIDATOR="none")
        self.assertEqual(code, 0, stdout + stderr)
        self.assertIn("built-in check only (ETTA_SKILL_VALIDATOR is none)", stdout)

    def test_a_packaged_file_that_git_does_not_hold_is_refused(self):
        # A file git ignores does not show as an uncommitted change, yet the build would
        # hold it: the release would then not be the build of the commit it names.
        with open(os.path.join(self.dev, ".gitignore"), "a") as handle:
            handle.write("scratch-notes.md\n")
        self.commit(self.dev, "A name that git ignores")
        with open(os.path.join(self.base, "etta", "skills", "etta-tutor", "references",
                               "scratch-notes.md"), "w") as handle:
            handle.write("Not committed, and not shown by git status.\n")
        self.assertEqual(git(self.dev, "status", "--porcelain"), "")
        self.refused("files that are not in git", "skills/etta-tutor/references/scratch-notes.md")
        self.assertEqual(sorted(os.listdir(self.public)), [".git", "README.md"])

    def test_a_plugin_the_build_refuses_stops_the_release(self):
        self.edit("etta/.claude-plugin/plugin.json",
                  lambda text: re.sub(r'"version": "[^"]+"', '"version": "0.0.1"', text))
        self.commit(self.dev, "A manifest that disagrees with the engine")
        self.refused("the engine says")
        self.assertEqual(sorted(os.listdir(self.public)), [".git", "README.md"])

    def test_a_published_version_number_is_not_reused_for_other_contents(self):
        self.released()
        self.commit(self.public, "Version " + self.version())
        self.edit("etta/README.md", lambda text: text + "\nOne more line.\n")
        self.commit(self.dev, "A change with the version left as it was")
        before = tree(os.path.join(self.public, "etta")), tree(os.path.join(self.public, "downloads"))
        stderr = self.refused("version %s is already published" % self.version(), "etta/README.md",
                              "downloads/etta.plugin")
        self.assertIn("SKILL_VERSION", stderr)
        self.assertEqual((tree(os.path.join(self.public, "etta")),
                          tree(os.path.join(self.public, "downloads"))), before)
        self.assertEqual(git(self.public, "status", "--porcelain"), "")
        self.set_version("9.99.0")
        self.commit(self.dev, "Version 9.99.0")
        stdout = self.released()
        self.assertIn("tag v9.99.0", stdout)
        self.assertEqual(tree(os.path.join(self.public, "etta")), tree(os.path.join(self.base, "etta")))
        self.assertNotEqual(git(self.public, "status", "--porcelain"), "")

    def test_a_file_removed_from_the_plugin_counts_as_other_contents(self):
        self.released()
        self.commit(self.public, "Version " + self.version())
        git(self.dev, "rm", "-q", "claude-plugin/etta/commands/progress.md")
        self.commit(self.dev, "A command removed with the version left as it was")
        self.refused("is already published", "etta/commands/progress.md")

    def test_a_tagged_version_is_not_reused_after_later_releases(self):
        first = self.version()
        self.released()
        self.commit(self.public, "Version " + first)
        git(self.public, "tag", "v" + first)
        self.set_version("9.99.0")
        self.commit(self.dev, "Version 9.99.0")
        self.released()
        self.commit(self.public, "Version 9.99.0")
        self.set_version(first)
        self.edit("etta/README.md", lambda text: text + "\nNot what was published.\n")
        self.commit(self.dev, "The first version number again, with other contents")
        self.refused("version %s is already published" % first, "v" + first, "etta/README.md")

    def test_the_same_version_with_the_same_contents_is_released_again_without_change(self):
        self.released()
        self.commit(self.public, "Version " + self.version())
        # A same-length edit and a leftover file in the public folder: both are put right,
        # because every file is written fresh and the folder is emptied first.
        readme = os.path.join(self.public, "etta", "README.md")
        with open(readme, "rb") as handle:
            data = handle.read()
        when = os.stat(readme)
        with open(readme, "wb") as handle:
            handle.write(data[:-2] + b"!\n")
        os.utime(readme, ns=(when.st_atime_ns, when.st_mtime_ns))
        with open(os.path.join(self.public, "etta", "commands", "left-over.md"), "w") as handle:
            handle.write("From an older build.\n")
        stdout = self.released()
        self.assertIn("already published with the same contents", stdout)
        self.assertEqual(tree(os.path.join(self.public, "etta")), self.shipped)
        self.assertEqual(git(self.public, "status", "--porcelain"), "")
        self.assertNotIn("commit -m", stdout)

    def test_checksums_that_were_never_published_are_still_to_be_committed(self):
        # The version was published before the release wrote SHA256SUMS: the plugin and
        # the packages are the same, but there is a new file, so the tool must not say
        # that nothing is left to commit.
        self.released()
        self.commit(self.public, "Version " + self.version())
        git(self.public, "rm", "-q", "downloads/SHA256SUMS")
        self.commit(self.public, "As it was published, without the checksums")
        stdout = self.released()
        self.assertEqual(git(self.public, "status", "--porcelain").strip(), "?? downloads/SHA256SUMS")
        self.assertNotIn("nothing new to commit", stdout)
        self.assertIn("add -A etta downloads", stdout)
        self.assertIn("commit -m", stdout)
        self.assertIn("already published with the same plugin files and packages", stdout)

    def test_a_file_the_public_checkout_would_not_commit_stops_the_release(self):
        # The public repository ignores the names of a learner's files, so that no record
        # is ever committed there. A plugin file one of those lines matches would be
        # written and read back correctly and then left out by "git add", and the
        # published plugin folder would differ from the packages beside it.
        # C323: the lines are now the ones the release itself writes (public/gitignore in
        # the development repository), so that is where this test puts them.
        def rules(text, message):
            self.edit("public/gitignore", lambda _old: text)
            self.commit(self.dev, message)

        rules("references/\ndashboard.html\n", "Lines that keep a learner's record out")
        stderr = self.refused("ignore", "etta/skills/etta-tutor/references/engine.md", ".gitignore",
                              os.path.join("public", "gitignore"))
        self.assertNotIn("Traceback", stderr)
        self.assertEqual(sorted(os.listdir(self.public)), [".git", "README.md"])
        # A line that the public checkout holds today and the release does not bring is
        # not asked: the release replaces the file.
        with open(os.path.join(self.public, ".gitignore"), "w") as handle:
            handle.write("references/\n")
        self.commit(self.public, "A line the release replaces")
        # A line that excepts a file works, and a file that is already in the public
        # repository is committed whatever the lines say: neither stops the release.
        rules("progress.md\n!/etta/commands/progress.md\n", "A line with its exception")
        self.released()
        self.commit(self.public, "Version " + self.version())
        with open(os.path.join(self.public, ".gitignore"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "progress.md\n!/etta/commands/progress.md\n")
        rules("references/\n", "A line that matches files already published")
        self.released()
        self.assertEqual(git(self.public, "status", "--porcelain").strip(), "M .gitignore")
        # The ignore file itself and the other pages are files of the release too.
        rules("*.md\n!/etta/**\n", "A line that matches a page")
        git(self.public, "rm", "-q", "index.md")
        self.commit(self.public, "A page the public repository does not hold yet")
        self.refused("ignore", "    index.md")

    def test_the_numbers_the_public_page_quotes_are_checked(self):
        # C132: the public README once quoted 1,209 prerequisite links for a build with
        # 1,213. The tool says what the build holds and names what the page does not say.
        index = json.loads(self.shipped["skills/etta-tutor/data/curriculum/index.json"].decode("utf-8"))
        concepts, projects = len(index["concepts"]), len(index["projects"])
        links = sum(len(row["pre"]) for row in index["concepts"].values())
        self.assertGreater(links, 1000)
        stdout = self.released()                    # the page says none of it yet
        self.assertIn("version %s, %s concepts, %s projects and %s prerequisite links; 2 tests ran"
                      % (self.version(), concepts, projects, "{:,}".format(links)), stdout)
        notes = [line.strip() for line in stdout.splitlines() if "README.md does not say" in line]
        self.assertEqual(len(notes), 4, stdout)
        # C323: the page is the one in public/ here, with its version filled in by the
        # tool, so that is the file this test writes; the note says where to correct it.
        page = ("Etta has **%d** concepts, %d projects and **%s** prerequisite links. "
                "This is version {{version}}.\n")

        def write(stated):
            self.edit("public/README.md", lambda _old: page % (concepts, projects, stated))
            self.commit(self.dev, "The page states %s links" % stated)

        write("{:,}".format(links - 4))
        stdout = self.released()
        notes = [line.strip() for line in stdout.splitlines() if "README.md does not say" in line]
        self.assertEqual(notes, ["Note: README.md does not say %s (prerequisite links). Correct "
                                 "public/README.md in this repository, commit and run this again."
                                 % "{:,}".format(links)], stdout)
        write("{:,}".format(links))
        stdout = self.released()
        self.assertNotIn("does not say", stdout)
        self.assertIn("%s prerequisite links" % "{:,}".format(links), stdout)

    def test_only_the_top_of_another_git_checkout_is_accepted(self):
        plain = os.path.join(self.work, "plain")
        os.makedirs(os.path.join(plain, "etta"))
        self.refused("is not the top folder of a git checkout", public=plain)
        self.assertEqual(os.listdir(os.path.join(plain, "etta")), [])
        self.refused("is not the top folder of a git checkout",
                     public=os.path.join(self.work, "nowhere"))
        self.refused("is this development repository", public=self.dev)
        self.refused("is not the top folder of a git checkout", public=self.base)
        self.assertEqual(tree(os.path.join(self.base, "etta")), self.shipped)
        inside = os.path.join(self.public, "pages")
        os.makedirs(inside)
        self.refused("is not the top folder of a git checkout", public=inside)
        os.makedirs(os.path.join(self.public, "etta"))
        with open(os.path.join(self.public, "etta", "notes.txt"), "w") as handle:
            handle.write("Something else called etta.\n")
        self.refused("does not hold the Etta plugin")
        self.assertEqual(os.listdir(os.path.join(self.public, "etta")), ["notes.txt"])
        # A link in place of either folder would send the files somewhere else.
        shutil.rmtree(os.path.join(self.public, "etta"))
        os.makedirs(os.path.join(self.work, "aside"))
        os.symlink(os.path.join(self.work, "aside"), os.path.join(self.public, "downloads"))
        self.refused("downloads in the public checkout is a symbolic link")
        self.assertEqual(os.listdir(os.path.join(self.work, "aside")), [])
        self.assertFalse(os.path.exists(os.path.join(self.public, "etta")))

    def test_a_page_that_is_a_link_in_the_public_checkout_is_refused(self):
        # C323: a page is written by path. A link in place of one, or of the folder one is
        # kept in, would send the page's bytes to whatever the link names.
        aside = os.path.join(self.work, "aside")
        os.makedirs(os.path.join(aside, "folder"))
        kept = os.path.join(aside, "kept.md")
        with open(kept, "w") as handle:
            handle.write("Not a page of the public repository.\n")
        for there in ("CLAUDE.md", "index.md", ".gitignore", "README.md"):
            path = os.path.join(self.public, there)
            had = os.path.lexists(path)
            if had:
                os.rename(path, path + ".kept")
            os.symlink(kept, path)
            stderr = self.refused("%s in the public checkout is a symbolic link" % there)
            self.assertNotIn("Traceback", stderr)
            os.remove(path)
            if had:
                os.rename(path + ".kept", path)
        os.symlink(os.path.join(aside, "folder"), os.path.join(self.public, ".claude-plugin"))
        self.refused(".claude-plugin in the public checkout is a symbolic link")
        os.remove(os.path.join(self.public, ".claude-plugin"))
        os.makedirs(os.path.join(self.public, ".claude-plugin"))
        os.symlink(kept, os.path.join(self.public, ".claude-plugin", "marketplace.json"))
        self.refused(".claude-plugin/marketplace.json in the public checkout is a symbolic link")
        os.remove(os.path.join(self.public, ".claude-plugin", "marketplace.json"))
        os.rmdir(os.path.join(self.public, ".claude-plugin"))
        # Nothing went through a link, and nothing else was written either.
        with open(kept) as handle:
            self.assertEqual(handle.read(), "Not a page of the public repository.\n")
        self.assertEqual(os.listdir(os.path.join(aside, "folder")), [])
        self.assertEqual(sorted(os.listdir(self.public)), [".git", "README.md"])
        self.assertEqual(git(self.public, "status", "--porcelain"), "")
        # Every page the release writes is among the names checked, and so is the folder of one
        # that is kept in a folder.
        tool = load(RELEASE, "etta_release_tool_links")
        self.assertEqual(sorted(there for _here, there in tool.PAGES),
                         sorted(there for there, _text in PAGES.values()))

    def test_the_read_back_does_not_take_a_link_for_a_page(self):
        # The second guard: a page that became a link after the first check is named by the
        # read-back, even when what the link leads to holds the right bytes.
        tool = load(RELEASE, "etta_release_tool_pages")
        pages = {"CLAUDE.md": b"Start the tutor.\n", ".claude-plugin/marketplace.json": b"{}\n"}
        tool.write_pages(self.public, pages)
        self.assertEqual(tool.page_differences(self.public, pages), [])
        aside = os.path.join(self.work, "aside.md")
        with open(aside, "wb") as handle:
            handle.write(pages["CLAUDE.md"])
        os.remove(os.path.join(self.public, "CLAUDE.md"))
        os.symlink(aside, os.path.join(self.public, "CLAUDE.md"))
        os.remove(os.path.join(self.public, ".claude-plugin", "marketplace.json"))
        self.assertEqual(tool.page_differences(self.public, pages),
                         [".claude-plugin/marketplace.json is missing or is not a plain file",
                          "CLAUDE.md is missing or is not a plain file"])

    def test_a_test_run_with_no_line_of_totals_stops_the_release(self):
        # C323: the pages state how many tests there are, and the number is read from the
        # last line tools/check.py prints. A run that ends well without that line gives no
        # number, and a page is not written with a made-up one.
        with open(os.path.join(self.base, "tools", "check.py"), "w") as handle:
            handle.write("print('ok      test_quick      2 tests')\nprint('Every file passed.')\n")
        self.commit(self.dev, "A check that prints no line of totals")
        stderr = self.refused("the test run did not print its line of totals",
                              "the number of tests the pages state is not known",
                              "nothing was written to")
        self.assertNotIn("Traceback", stderr)
        self.assertEqual(sorted(os.listdir(self.public)), [".git", "README.md"])
        self.assertEqual(git(self.public, "status", "--porcelain"), "")
        # A line of totals that is not the tool's own wording is no line of totals.
        with open(os.path.join(self.base, "tools", "check.py"), "w") as handle:
            handle.write("print('1 file passed. About 2 tests.')\n")
        self.commit(self.dev, "A check with other words for its totals")
        self.refused("the test run did not print its line of totals")
        self.assertEqual(sorted(os.listdir(self.public)), [".git", "README.md"])
        # With the line, the same release goes through and the pages state the number.
        with open(os.path.join(self.base, "tools", "check.py"), "w") as handle:
            handle.write("print('1 files: 1 passed, 0 failed, 0 with no tests of their own. 412 tests, "
                         "0 skipped. 1 seconds of testing in 1 seconds.')\n")
        self.commit(self.dev, "A check that prints its line of totals")
        self.released()
        with open(os.path.join(self.public, "CLAUDE.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "Start the tutor. The tests: about 400 of them.\n")

    def test_the_read_back_names_every_difference(self):
        self.released()
        tool = load(os.path.join(self.base, "tools", "release.py"), "etta_release_tool")
        build = os.path.join(self.work, "build")
        tool.package.build(os.path.join(self.base, "etta"), build, say=lambda line: None)
        plugin = os.path.join(self.base, "etta")
        self.assertEqual(tool.differences(self.public, build, plugin), [])
        etta = os.path.join(self.public, "etta")
        with open(os.path.join(etta, "README.md"), "ab") as handle:
            handle.write(b"x")
        with open(os.path.join(etta, "extra.md"), "w") as handle:
            handle.write("x")
        os.remove(os.path.join(etta, "commands", "progress.md"))
        os.chmod(os.path.join(etta, "skills", "etta-tutor", "scripts", "etta.py"), 0o644)
        with open(os.path.join(self.public, "downloads", "etta-tutor.skill"), "ab") as handle:
            handle.write(b"x")
        with open(os.path.join(self.public, "downloads", "SHA256SUMS"), "a") as handle:
            handle.write("x\n")
        found = "\n".join(tool.differences(self.public, build, plugin))
        for words in ("etta/README.md differs from etta.plugin",
                      "etta/README.md differs from the development repository",
                      "etta/extra.md is not in etta.plugin",
                      "etta/commands/progress.md is missing",
                      "etta/skills/etta-tutor/scripts/etta.py has the wrong permissions",
                      "downloads/etta-tutor.skill differs from the build",
                      "downloads/SHA256SUMS"):
            self.assertIn(words, found)


class ThePublicPagesAsTheyAre(unittest.TestCase):
    """The pages in public/ that a release writes into the public repository, read as they
    are in this repository and held against the plugin beside them."""

    PAGES_DIR = os.path.join(os.path.dirname(_paths.TOOLS_DIR), "public")

    def page(self, name):
        with open(os.path.join(self.PAGES_DIR, name), encoding="utf-8") as handle:
            return handle.read()

    def test_the_index_names_every_packaged_file(self):
        # NEW-3 (end review of 1.15): index.md says it lists every file, and the four modules
        # that stage 5 added (status, settings, requestlist, rebuild) were not in it.
        index = self.page("index.md")
        skill = os.path.join(_paths.PLUGIN_DIR, "skills", "etta-tutor")
        wanted = ["`%s`" % name for name in sorted(os.listdir(os.path.join(skill, "scripts", "ettalib")))
                  if name.endswith(".py") and name != "__init__.py"]
        wanted += ["`references/%s`" % name for name in sorted(os.listdir(os.path.join(skill, "references")))]
        wanted += ["`%s`" % name for name in sorted(os.listdir(os.path.join(skill, "data", "curriculum")))]
        wanted += ["`/etta:%s`" % name[:-len(".md")]
                   for name in sorted(os.listdir(os.path.join(_paths.PLUGIN_DIR, "commands")))]
        wanted += ["`%s`" % name[:-len(".md")]
                   for name in sorted(os.listdir(os.path.join(_paths.PLUGIN_DIR, "agents")))]
        self.assertGreater(len(wanted), 70)
        self.assertEqual([name for name in wanted if name not in index], [])

    def test_one_chat_at_a_time_is_said_on_the_public_page(self):
        # C100: the plugin's own guide says it (test_instructions); the public page, which
        # also says one record can be used from a phone, the web and a computer, did not.
        text = " ".join(self.page("README.md").split())
        self.assertIn("Study in one chat or on one device at a time, and finish a sitting before "
                      "starting another", text)

    def test_both_guides_say_who_may_have_an_account(self):
        # A school student can be told by nobody else that a Claude account is for adults, and
        # that a record kept only in the account can go with it.
        with open(os.path.join(_paths.PLUGIN_DIR, "README.md"), encoding="utf-8") as handle:
            guide = handle.read()
        page = " ".join(self.page("README.md").split())
        for text in (page, guide):
            self.assertIn("Anthropic requires everyone who uses a Claude account to be 18 or older", text)
        self.assertIn("A record in a folder on your computer stays yours if an account is closed; one "
                      "kept only in the account may be deleted with it.", page)

    def test_the_public_page_says_where_a_record_does_not_last(self):
        text = " ".join(self.page("README.md").split())
        self.assertIn("With neither, as can happen in a cloud session or in a chat with no folder connected, "
                      "progress ends with the session unless they save the export file Etta offers.", text)


class TheAutomaticCheck(unittest.TestCase):
    """C130: the whole suite runs on every push and pull request, on the oldest Python Etta
    supports and on a current one, without a validator from outside the project."""

    def test_the_workflow_runs_the_whole_check_on_both_pythons(self):
        top = os.path.dirname(os.path.dirname(TESTS_DIR))
        path = os.path.join(top, ".github", "workflows", "plugin.yml")
        self.assertTrue(os.path.isfile(path), "%s is missing" % path)
        with open(path, encoding="utf-8") as handle:
            lines = [line.split("#")[0].rstrip() for line in handle.read().splitlines()]
        text = "\n".join(lines)
        self.assertIn("\non:\n  push:\n  pull_request:\n", text)
        # Both Pythons, and 3.8 on an image that still offers it: the first run on GitHub failed
        # because the newest Ubuntu image has no Python 3.8.
        self.assertRegex(text, r'- python-version: "3\.8"\n\s+os: ubuntu-22\.04')
        self.assertRegex(text, r'- python-version: "3\.x"\n\s+os: ubuntu-latest')
        self.assertIn("ETTA_SKILL_VALIDATOR: none", text)
        # Windows and macOS have a job of their own, which only a person starts.
        self.assertRegex(text, r"\n  other-systems:\n    if: github\.event_name == 'workflow_dispatch'\n")
        self.assertIn("os: [windows-latest, macos-latest]", text)
        runs = [line.strip() for line in lines if line.strip().startswith("run:")]
        self.assertEqual(runs, ["run: python -B claude-plugin/tools/check.py", "run: |"],
                         "the whole suite, not the fast set and not a list of files")
        self.assertTrue(os.path.isfile(os.path.join(top, "claude-plugin", "tools", "check.py")))


class ThePluginReadme(unittest.TestCase):
    """C434: the page said "about 3,200" tests when the suite had over 4,000. A number
    written by hand goes out of date with the next test, so the page names the command that
    prints it."""

    def test_the_tests_row_gives_no_number_and_names_the_command_that_prints_it(self):
        with open(os.path.join(os.path.dirname(TESTS_DIR), "README.md"), encoding="utf-8") as handle:
            rows = [line for line in handle.read().splitlines() if line.startswith("| `tests/` |")]
        self.assertEqual(len(rows), 1)
        self.assertNotRegex(rows[0], r"\d", "a count of the tests, or another number that will go out of date")
        self.assertIn("`tools/check.py`", rows[0])


TYPECHECK = os.path.join(_paths.TOOLS_DIR, "typecheck.py")


class TheStaticCheck(unittest.TestCase):
    """C428: tools/typecheck.py runs mypy over the annotated modules of the engine, for
    whoever has mypy. None of these tests needs it: mypy is stood in for.

    C433: there are six of them since replay.py declares what it reads of a quiz, so the
    tests below that said "five" say "six", and the totals name replay.py last."""

    CLEAN = "Success: no issues found in 6 source files\n"
    FOUND = ("ettalib/quizflow.py:1524: error: TypedDict \"Result\" has no key \"verdit\"  [typeddict-item]\n"
             "ettalib/quizflow.py:1524: note: Did you mean \"verdict\"?\n"
             "ettalib/quizlog.py:104: error: Something else  [misc]\n"
             "ettalib/quizlog.py:118: error: And another  [arg-type]\n"
             "Found 3 errors in 2 files (checked 6 source files)\n")

    def setUp(self):
        self.tool = load(TYPECHECK, "etta_typecheck_tool")
        self.said, self.ran = [], []

    def main(self, output="", code=0, installed=True):
        def run(command, cwd):
            self.ran.append((command, cwd))
            return code, output
        self.said = []
        return self.tool.main([], scripts_dir=_paths.SCRIPTS_DIR, run=run, installed=lambda: installed,
                              say=self.said.append)

    def test_it_checks_the_six_annotated_modules_and_no_other(self):
        from test_typed_support import ANNOTATED
        self.assertEqual(sorted(self.tool.MODULES),
                         sorted(module.__name__.split(".")[-1] + ".py" for module in ANNOTATED))
        self.assertEqual(self.main(self.CLEAN), 0)
        (command, cwd), = self.ran
        self.assertEqual(cwd, _paths.SCRIPTS_DIR)
        self.assertEqual(command[:4], [sys.executable, "-B", "-m", "mypy"])
        self.assertEqual(len(self.tool.MODULES), 6)
        self.assertEqual(command[-6:], ["ettalib/" + name for name in self.tool.MODULES])
        for name in self.tool.MODULES:
            self.assertTrue(os.path.isfile(os.path.join(_paths.SCRIPTS_DIR, "ettalib", name)), name)
        # Nothing is left behind in the repository (mypy's cache), and a module that the six
        # import is read for what it declares but is not itself reported on.
        self.assertIn("--cache-dir=" + os.devnull, command)
        self.assertIn("--follow-imports=silent", command)

    def test_nothing_found_exits_0_and_says_so(self):
        self.assertEqual(self.main(self.CLEAN, 0), 0)
        self.assertEqual(self.said[-1], "0 diagnostics in the six modules.")

    def test_what_is_found_is_counted_by_module_and_shown_and_exits_1(self):
        self.assertEqual(self.main(self.FOUND, 1), 1)
        text = "\n".join(self.said)
        for line in self.FOUND.splitlines()[:4]:
            self.assertIn(line, text)                   # every message, and the notes under them
        self.assertEqual(self.said[-1], "3 diagnostics in the six modules: quizflow.py 1, quizlog.py 2, "
                                        "quizschema.py 0, grading.py 0, store.py 0, replay.py 0.")

    def test_without_mypy_it_says_so_and_how_to_install_it_and_exits_2(self):
        self.assertEqual(self.main(installed=False), 2)
        self.assertEqual(self.ran, [])
        text = "\n".join(self.said)
        self.assertIn("mypy is not installed", text)
        self.assertIn("-m pip install mypy", text)
        self.assertIn("Nothing was checked", text)

    def test_a_mypy_that_could_not_run_is_not_taken_for_a_clean_result(self):
        self.assertEqual(self.main("ettalib/nowhere.py: error: cannot read file\n", 2), 3)
        self.assertEqual(self.main("", 0), 3)           # it said nothing at all
        self.assertIn("Nothing can be said", "\n".join(self.said))

    def test_it_is_no_part_of_the_tests_or_of_the_automatic_check(self):
        # mypy is not a part of Etta: the engine and its tests need the standard library only.
        base = os.path.dirname(TESTS_DIR)
        top = os.path.dirname(base)
        for path in (CHECK, RELEASE, os.path.join(top, ".github", "workflows", "plugin.yml")):
            with open(path, encoding="utf-8") as handle:
                self.assertNotIn("typecheck", handle.read(), path)
        # And no file of settings for it that the engine's folders would then carry.
        for name in ("mypy.ini", ".mypy.ini", "setup.cfg", "pyproject.toml"):
            for folder in (top, base, _paths.PLUGIN_DIR, _paths.SKILL_DIR, _paths.SCRIPTS_DIR):
                self.assertFalse(os.path.exists(os.path.join(folder, name)), os.path.join(folder, name))

    def test_the_readme_says_how_to_run_it(self):
        with open(os.path.join(os.path.dirname(TESTS_DIR), "README.md"), encoding="utf-8") as handle:
            text = " ".join(handle.read().split())
        self.assertIn("python3 -B tools/typecheck.py", text)
        self.assertIn("`typecheck.py`", text)


class TheToolsKeepTheEngineRules(unittest.TestCase):
    """The tools are run by the automatic check on the oldest Python Etta supports."""

    TOOLS = ("check.py", "release.py", "package.py", "typecheck.py")

    def test_python_3_8_syntax_and_standard_library_only(self):
        standard = set(getattr(sys, "stdlib_module_names", ())) or None
        for name in self.TOOLS:
            path = os.path.join(_paths.TOOLS_DIR, name)
            with open(path, encoding="utf-8") as handle:
                source = handle.read()
            tree = ast.parse(source, filename=path, feature_version=(3, 8))
            for node in ast.walk(tree):
                modules = []
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    modules = [node.module]
                for module in modules:
                    top = module.split(".")[0]
                    if top == "package" and name == "release.py":
                        continue                    # tools/package.py, beside it
                    if standard is not None:
                        self.assertIn(top, standard, "%s imports %s" % (name, module))
                    self.assertNotIn(top, ("socket", "urllib", "http", "requests", "ssl"),
                                     "%s imports %s" % (name, module))

    def test_no_test_or_tool_asks_who_the_user_is_without_asking_whether_it_can(self):
        # C146: os.geteuid is not there on Windows. One bare call ended the longest test of
        # the suite on its last lines there.
        call, guard = "os." + "geteuid()", 'hasattr(os, "geteuid") and '
        found, bare = 0, []
        for folder in (TESTS_DIR, _paths.TOOLS_DIR, _paths.SCRIPTS_DIR, os.path.join(_paths.SCRIPTS_DIR, "ettalib")):
            for name in sorted(os.listdir(folder)):
                if not name.endswith(".py"):
                    continue
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    for number, line in enumerate(handle, 1):
                        if call in line:
                            found += 1
                            if guard + call not in line:
                                bare.append("%s:%d" % (name, number))
        self.assertGreaterEqual(found, 2)
        self.assertEqual(bare, [])


if __name__ == "__main__":
    unittest.main()
