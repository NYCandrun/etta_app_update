"""Shared fixtures for the test_flows_core_* files (no tests of its own).

Every test here runs against the REAL curriculum data and the REAL store,
in a throwaway learner home under a temp folder, with a fixed clock.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

SCRIPTS = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "etta-tutor", "scripts"))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from ettalib import constants as C  # noqa: E402
from ettalib import curriculum, store  # noqa: E402

CUR = curriculum.default()
NOW = datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc)   # a Monday
TODAY = date(2026, 12, 21)


def days_from_today(n):
    """'YYYY-MM-DD' n days after TODAY (negative n = before)."""
    return (TODAY + timedelta(days=n)).isoformat()


def alg(first, last):
    """{"alg_001", ...} for a run of algebra concept numbers, both ends included."""
    return {"alg_%03d" % n for n in range(first, last + 1)}


class HomeCase(unittest.TestCase):
    """A test with its own empty learner home on disk."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-flows-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "Etta")
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = "2026-12-21T15:00:00Z"
        self.addCleanup(self._restore_clock, previous)

    @staticmethod
    def _restore_clock(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    def new_state(self, settings=None, learner=None, placed=True):
        """Create the home and return its state as load() gives it.

        `placed=True` finishes onboarding with nothing seeded, so the session
        builder is live and only alg_001 is open.
        """
        store.init_home(self.home, settings or {}, learner or {}, NOW)
        state = store.load(self.home)
        if placed:
            state["onboarding"] = {"complete": True, "placement": None}
            store.commit(self.home, state, "test_setup", {}, NOW)
        return state

    def reload(self):
        return store.load(self.home)

    def events(self):
        """Every history event in the home, oldest first."""
        out = []
        root = os.path.join(self.home, "history")
        for folder, _, names in sorted(os.walk(root)):
            for name in sorted(names):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    out.extend(json.loads(line) for line in handle if line.strip())
        return sorted(out, key=lambda event: event["seq"])

    def read(self, relpath):
        with open(os.path.join(self.home, relpath), encoding="utf-8") as handle:
            return handle.read()


def quizzed(state, cid, mastery=0.9, attempts=1, due_in=6, last_days_ago=0, **extra):
    """Give a concept a row as if it had been quizzed. Returns nothing; changes `state`."""
    row = store.row(state, cid)
    row.update({"mastery": mastery, "attempts": attempts,
                "due": days_from_today(due_in),
                "last_attempt": days_from_today(-last_days_ago),
                "last_correct": days_from_today(-last_days_ago),
                "streak": 1 if mastery >= C.GATE else 0,
                "window": [1] * 10})
    row.update(extra)
    store.set_row(state, cid, row)


def seeded(state, cid):
    """Mark a concept as placed (never attempted), the way placement does."""
    row = store.row(state, cid)
    row.update({"seeded": True, "mastery": C.SEED_MASTERY,
                "last_correct": TODAY.isoformat(),
                "due": days_from_today(C.SEED_REVIEW_DAYS)})
    store.set_row(state, cid, row)
