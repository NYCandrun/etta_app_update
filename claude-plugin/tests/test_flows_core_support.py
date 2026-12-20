"""Shared fixtures for the test_flows_core_* files and test_surfaces_projects (no tests here).

Most tests run on a SMALL curriculum with a known shape, written to a temporary
folder together with its own placement table, so they can name concepts,
titles and counts. The shipped curriculum is revised over time, so tests that
use it (REAL) assert properties only. Every test uses the REAL store, in a
throwaway learner home, with a fixed clock.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _paths  # noqa: E402

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants as C  # noqa: E402
from ettalib import curriculum, store  # noqa: E402

NOW = datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc)   # a Monday
TODAY = date(2026, 12, 21)
CLOCK = "2026-12-21T15:00:00Z"


def days_from_today(n):
    """'YYYY-MM-DD' n days after TODAY (negative n = before)."""
    return (TODAY + timedelta(days=n)).isoformat()


# --- the shipped curriculum (properties only) ----------------------------------------------

_REAL = []


def real():
    """The shipped curriculum (loaded once)."""
    if not _REAL:
        _REAL.append(curriculum.default())
    return _REAL[0]


# --- a small curriculum with a known shape --------------------------------------------------

def concept(cid, title, prerequisites=(), kind=None, tier=1):
    record = {"id": cid, "title": title, "prerequisites": list(prerequisites),
              "learning_objectives": ["Explain " + title.lower(), "Use " + title.lower()],
              "error_patterns": ["confuses_" + cid, "forgets_a_step_in_" + cid],
              "difficulty_tier": tier}
    if kind:
        record["kind"] = kind
    return record


def small_files():
    """Three subjects, 19 concepts, 3 projects.

    algebra       alg_m01 Numbers and Operations: alg_001 -> alg_002
                  alg_m02 Expressions:            alg_003 (alg_002) -> alg_004
                  alg_m03 Linear Equations:       alg_005 (alg_004) -> alg_006
                  alg_m04 Quadratics:             alg_007 (alg_004); alg_008 (alg_006, alg_007);
                                                  alg_009 (alg_008); alg_010 (alg_008)
                  alg_m05 Functions:              alg_011 (alg_006)
                  alg_m06 Capstone:               alg_012 capstone (alg_009, alg_010, alg_011)
    trigonometry  trig_m01 Angles:                trig_001 (alg_002) -> trig_002
                  trig_m02 Identities:            trig_003 (trig_002, alg_008); trig_004 bridge (trig_003)
                  trig_m03 Capstone:              trig_005 capstone (trig_003, trig_004)
    precalculus   precalc_m01 Functions and Limits: precalc_001 (alg_011); precalc_002 (precalc_001, trig_002)
                  (no capstone)
    """
    return [
        {"domain": "algebra", "display_name": "Algebra", "phase": 1, "description": "Algebra.",
         "prerequisites": [],
         "modules": [
             {"id": "alg_m01", "title": "Numbers and Operations", "order": 1, "concepts": [
                 concept("alg_001", "Real Numbers"),
                 concept("alg_002", "Order of Operations", ["alg_001"])]},
             {"id": "alg_m02", "title": "Expressions", "order": 2, "concepts": [
                 concept("alg_003", "Variables and Expressions", ["alg_002"]),
                 concept("alg_004", "Combining Like Terms", ["alg_003"])]},
             {"id": "alg_m03", "title": "Linear Equations", "order": 3, "concepts": [
                 concept("alg_005", "One-Step Equations", ["alg_004"]),
                 concept("alg_006", "Multi-Step Equations", ["alg_005"])]},
             {"id": "alg_m04", "title": "Quadratics", "order": 4, "concepts": [
                 concept("alg_007", "Factoring Quadratics", ["alg_004"], tier=2),
                 concept("alg_008", "Completing the Square", ["alg_006", "alg_007"], tier=2),
                 concept("alg_009", "The Quadratic Formula", ["alg_008"], tier=2),
                 concept("alg_010", "Graphing Parabolas", ["alg_008"], tier=2)]},
             {"id": "alg_m05", "title": "Functions", "order": 5, "concepts": [
                 concept("alg_011", "Function Notation", ["alg_006"])]},
             {"id": "alg_m06", "title": "Capstone", "order": 6, "concepts": [
                 concept("alg_012", "Algebra Capstone", ["alg_009", "alg_010", "alg_011"],
                         kind="capstone", tier=3)]}],
         "projects": [
             {"id": "alg_proj_01", "title": "Derive the Quadratic Formula",
              "description": "Derive it by completing the square.",
              "required_concepts": ["alg_007", "alg_008", "alg_009"],
              "learning_objectives": ["Complete the square in general", "Explain each step"]},
             {"id": "alg_proj_02", "title": "Budget Planner",
              "description": "Plan a month with linear equations.",
              "required_concepts": ["alg_005", "alg_006"],
              "learning_objectives": ["Model a budget"]}]},
        {"domain": "trigonometry", "display_name": "Trigonometry", "phase": 1,
         "description": "Trigonometry.", "prerequisites": ["algebra"],
         "modules": [
             {"id": "trig_m01", "title": "Angles", "order": 1, "concepts": [
                 concept("trig_001", "Angles and Radians", ["alg_002"]),
                 concept("trig_002", "The Unit Circle", ["trig_001"])]},
             {"id": "trig_m02", "title": "Identities", "order": 2, "concepts": [
                 concept("trig_003", "Pythagorean Identities", ["trig_002", "alg_008"], tier=2),
                 concept("trig_004", "Measurement Error", ["trig_003"], kind="bridge", tier=2)]},
             {"id": "trig_m03", "title": "Capstone", "order": 3, "concepts": [
                 concept("trig_005", "Trigonometry Capstone", ["trig_003", "trig_004"],
                         kind="capstone", tier=3)]}],
         "projects": [
             {"id": "trig_proj_01", "title": "Measure a Building",
              "description": "Find a height with angles.", "required_concepts": ["trig_002"],
              "learning_objectives": ["Use angles of elevation"]}]},
        {"domain": "precalculus", "display_name": "Pre-Calculus", "phase": 1,
         "description": "Precalculus.", "prerequisites": ["algebra", "trigonometry"],
         "modules": [
             {"id": "precalc_m01", "title": "Functions and Limits", "order": 1, "concepts": [
                 concept("precalc_001", "Composite Functions", ["alg_011"]),
                 concept("precalc_002", "Limits", ["precalc_001", "trig_002"])]}],
         "projects": []},
    ]


def small_placement():
    """Four ladder steps through algebra, a precalculus probe (from rung 3, with the
    Functions module) and a trigonometry probe (from rung 2)."""
    return {"ladder": [{"probe": "alg_002", "seed_modules": ["alg_m01"]},
                       {"probe": "alg_004", "seed_modules": ["alg_m02"]},
                       {"probe": "alg_006", "seed_modules": ["alg_m03"]},
                       {"probe": "alg_009", "seed_modules": ["alg_m04"]}],
            "side": [{"probe": "precalc_001", "min_rung": 3, "seed_modules": ["alg_m05"]},
                     {"probe": "trig_002", "min_rung": 2}]}


SMALL_IDS = ["alg_%03d" % n for n in range(1, 13)] + ["trig_%03d" % n for n in range(1, 6)] + \
    ["precalc_001", "precalc_002"]


def write_curriculum(folder, files=None, placement=None):
    """Write a curriculum (and its placement table) under folder/data; returns it loaded."""
    files = small_files() if files is None else files
    data_dir = os.path.join(folder, "data", "curriculum")
    os.makedirs(data_dir, exist_ok=True)
    for data in files:
        with open(os.path.join(data_dir, data["domain"] + ".json"), "w", encoding="utf-8") as handle:
            json.dump(data, handle)
    with open(os.path.join(data_dir, "index.json"), "w", encoding="utf-8") as handle:
        json.dump(curriculum.build_index(files), handle)
    with open(os.path.join(folder, "data", "placement.json"), "w", encoding="utf-8") as handle:
        json.dump(small_placement() if placement is None else placement, handle)
    return curriculum.Curriculum(data_dir)


_SMALL = {}


def small():
    """The small curriculum, written once per test run to its own temporary folder."""
    if "cur" not in _SMALL:
        folder = tempfile.mkdtemp(prefix="etta-small-cur-")
        _SMALL["folder"] = folder
        _SMALL["cur"] = write_curriculum(folder)
        import atexit
        atexit.register(shutil.rmtree, folder, True)
    return _SMALL["cur"]


def ids(first, last, prefix="alg"):
    """{"alg_001", ...} for a run of concept numbers, both ends included."""
    return {"%s_%03d" % (prefix, n) for n in range(first, last + 1)}


# --- a learner home ---------------------------------------------------------------------------

class HomeCase(unittest.TestCase):
    """A test with its own empty learner home on disk and the small curriculum as self.cur."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-flows-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "Etta")
        self.cur = small()
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = CLOCK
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
        builder is live and only the first concept is open.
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
