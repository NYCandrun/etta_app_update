"""Shared set-up for the test_surfaces_* files (dashboard, projects, transfer). No tests here.

Learner states are built directly with `store`, so these tests exercise the
real data folder without going through lessons or quizzes.
"""

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

SCRIPTS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                        "..", "etta-tutor", "scripts"))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from ettalib import curriculum, store  # noqa: E402

try:
    from ettalib import gamify  # noqa: E402,F401
    HAVE_GAMIFY = True
except ImportError:   # gamify.py is written by another engineer
    HAVE_GAMIFY = False

needs_gamify = unittest.skipUnless(HAVE_GAMIFY, "ettalib/gamify.py is not present yet")

NOW = datetime(2026, 12, 20, 15, 0, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 20)

# Fields the engine owns: a project or an import of another kind must never move these.
ENGINE_FIELDS = ("mastery", "ease", "interval", "due", "last_correct", "last_attempt",
                 "attempts", "streak", "seeded", "window")


def day(offset):
    """ISO date `offset` days from TODAY."""
    return (TODAY + timedelta(days=offset)).isoformat()


class HomeCase(unittest.TestCase):
    """A fresh Etta home in a temporary folder, with the clock pinned to NOW."""

    learner = {"name": "Ada", "goal": "physics", "target": "astrophysics"}
    settings = {"daily_goal_minutes": 30}
    created = NOW

    def setUp(self):
        self._old_now = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = "2026-12-20T15:00:00Z"
        self.tmp = tempfile.mkdtemp(prefix="etta-test-")
        self.home = os.path.join(self.tmp, "Etta")
        self.cur = curriculum.default()
        self.state = store.init_home(self.home, self.settings, self.learner, self.created)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        if self._old_now is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = self._old_now

    # --- building a learner ---

    def update_row(self, cid, **fields):
        row = store.row(self.state, cid)
        row.update(fields)
        store.set_row(self.state, cid, row)

    def complete(self, cid, on=-3, due=20, **more):
        """A concept quizzed once and held: mastery over the gate, review in the future."""
        fields = dict(attempts=1, mastery=0.9, window=[1] * 8 + [3, 3], interval=6, streak=1,
                      due=day(due), last_correct=day(on), last_attempt=day(on),
                      lesson_started=day(on), lesson_done=day(on))
        fields.update(more)
        self.update_row(cid, **fields)

    def place(self, cid):
        """A concept the placement check counted as known; never quizzed."""
        self.update_row(cid, seeded=True, mastery=0.85, due=day(60), last_correct=day(0))

    def finish_onboarding(self):
        self.state["onboarding"] = {"complete": True, "placement": None}

    def save(self, at=NOW):
        return store.commit(self.home, self.state, "test_setup", {}, at)

    # --- looking at the folder ---

    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def read(self, *parts):
        with open(self.path(*parts), encoding="utf-8") as handle:
            return handle.read()

    def events(self, home=None):
        """Every history event in the home, oldest first."""
        root = os.path.join(home or self.home, "history")
        found = []
        for folder, _, names in sorted(os.walk(root)):
            for name in sorted(names):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    found.extend(json.loads(line) for line in handle if line.strip())
        return sorted(found, key=lambda event: event["seq"])

    def engine_fields(self):
        """{concept id: its engine-owned fields} for every concept in the curriculum."""
        return {cid: {key: store.row(self.state, cid)[key] for key in ENGINE_FIELDS}
                for cid in self.cur.ids()}

    def saved_state(self, home=None):
        """The state as a fresh load reads it, without the working keys."""
        loaded = store.load(home or self.home)
        return {key: copy.deepcopy(value) for key, value in loaded.items() if not key.startswith("_")}
