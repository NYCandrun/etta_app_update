"""tools/behavior_lock: recordings of the same engine compare as identical, one of a changed engine does not."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import _paths

TOOL = os.path.join(_paths.TOOLS_DIR, "behavior_lock", "behavior_lock.py")
ONLY = "first lesson"


class TheLockSeesAChange(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="etta-lock-")
        cls.copy = os.path.join(cls.tmp, "etta-tutor")
        shutil.copytree(_paths.SKILL_DIR, cls.copy,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def tool(self, *args):
        done = subprocess.run([sys.executable, "-B", TOOL] + list(args), stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, cwd=self.tmp, timeout=900)
        return done.returncode, done.stdout.decode("utf-8", "replace")

    def record(self, name, scripts, salt):
        work = os.path.join(self.tmp, "work-" + name)
        os.makedirs(work)
        out = os.path.join(self.tmp, name + ".json")
        code, said = self.tool("record", "--engine", scripts, "--out", out, "--only", ONLY,
                               "--tmp", work, "--hash-salt", salt, "--jobs", "2")
        self.assertEqual(code, 0, said)
        self.assertIn("recorded 2 scenarios, 38 commands", said)
        self.assertNotIn("surprise", said)
        return out

    def test_the_same_engine_is_identical_and_a_changed_number_is_not(self):
        before = self.record("before", _paths.SCRIPTS_DIR, "one")
        again = self.record("again", os.path.join(self.copy, "scripts"), "two")
        code, said = self.tool("compare", before, again)
        self.assertEqual(code, 0, said)
        self.assertEqual(said.strip(), "identical: 2 scenarios, 38 commands")
        # One number of the engine, which these scenarios use: the XP a quiz earns.
        constants = os.path.join(self.copy, "scripts", "ettalib", "constants.py")
        with open(constants, encoding="utf-8") as handle:
            text = handle.read()
        changed, count = re.subn(r"(?m)^QUIZ_XP = (\d+)$",
                                 lambda found: "QUIZ_XP = %d" % (int(found.group(1)) + 1), text)
        self.assertEqual(count, 1)
        with open(constants, "w", encoding="utf-8") as handle:
            handle.write(changed)
        after = self.record("after", os.path.join(self.copy, "scripts"), "one")
        code, said = self.tool("compare", before, after)
        self.assertEqual(code, 1, said)
        self.assertNotIn("identical:", said)
        self.assertIn(ONLY, said)


if __name__ == "__main__":
    unittest.main()
