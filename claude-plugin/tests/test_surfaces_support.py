"""Shared set-up for the test_surfaces_* files (dashboard, projects, transfer). No tests here.

Learner states are built directly with `store`, so these tests exercise the
real data folder without going through lessons or quizzes.

`HomeCase` runs on the shipped curriculum. `SmallHomeCase` runs on a small
curriculum of known shape written to the test's temporary folder, for tests
that need exact answers: the shipped content is revised over time, so tests on
it assert properties, not counts or titles.
"""

import copy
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

from ettalib import curriculum, store  # noqa: E402

NOW = datetime(2026, 12, 20, 15, 0, 0, tzinfo=timezone.utc)
TODAY = date(2026, 12, 20)

# Fields the engine owns: a project or an import of another kind must never move these.
ENGINE_FIELDS = ("mastery", "ease", "interval", "due", "last_correct", "last_attempt",
                 "attempts", "streak", "seeded", "window")


def day(offset):
    """ISO date `offset` days from TODAY."""
    return (TODAY + timedelta(days=offset)).isoformat()


def contrast(one, other):
    """The WCAG contrast of two "#rrggbb" colors: text needs 4.5, a line or a mark 3."""
    def light(color):
        parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        parts = [part / 12.92 if part <= 0.04045 else ((part + 0.055) / 1.055) ** 2.4 for part in parts]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2] + 0.05
    low, high = sorted((light(one), light(other)))
    return high / low


# --- a small curriculum with known shape ------------------------------------------------

def _concept(cid, title, prerequisites=(), kind=None):
    record = {"id": cid, "title": title, "prerequisites": list(prerequisites),
              "learning_objectives": ["Explain " + title], "error_patterns": ["mixes_up_" + cid],
              "difficulty_tier": 1}
    if kind:
        record["kind"] = kind
    return record


def _subject(domain, name, phase, builds_on, modules, projects=()):
    return {"domain": domain, "display_name": name, "phase": phase, "description": name,
            "prerequisites": list(builds_on),
            "modules": [{"id": mid, "title": title, "order": n, "concepts": concepts}
                        for n, (mid, title, concepts) in enumerate(modules, 1)],
            "projects": [{"id": pid, "title": title, "description": title, "required_concepts": list(req),
                          "learning_objectives": ["Do " + title]} for pid, title, req in projects]}


def small_curriculum_files():
    """Six subjects, 20 concepts, 3 projects.

    algebra       Numbers:    alg_001, alg_002 (001), alg_003 (001)
                  Linear:     alg_004 (002), alg_005 (004), alg_006 (004)
                  Quadratics: alg_007 (002), alg_008 (007), alg_009 bridge (003)
                  Capstone:   alg_010 capstone (005, 006, 008)
    trigonometry  builds on algebra:              trig_001 (alg_002), trig_002 (001), trig_003 (002)
    precalculus   builds on algebra, trigonometry: precalc_001 (alg_004, trig_002), precalc_002 (001)
    single_variable_calculus  builds on precalculus: calc1_001 (precalc_002), calc1_002 (001)
    multivariable_calculus    builds on calculus:    mvc_001 (calc1_001)
    linear_algebra            builds on calculus:    linalg_001 (alg_004), linalg_002 (001)

    So the subject map has a chain, one arrow that skips a layer (algebra to
    precalculus, past trigonometry) and a layer of two.
    """
    c = _concept
    return [
        _subject("algebra", "Algebra", 1, [], [
            ("alg_m01", "Numbers", [c("alg_001", "Real Numbers"),
                                    c("alg_002", "Order of Operations", ["alg_001"]),
                                    c("alg_003", "Fractions", ["alg_001"])]),
            ("alg_m02", "Linear", [c("alg_004", "Linear Equations", ["alg_002"]),
                                   c("alg_005", "Inequalities", ["alg_004"]),
                                   c("alg_006", "Graphs of Lines", ["alg_004"])]),
            ("alg_m03", "Quadratics", [c("alg_007", "Factoring", ["alg_002"]),
                                       c("alg_008", "The Quadratic Formula", ["alg_007"]),
                                       c("alg_009", "Error Bars", ["alg_003"], kind="bridge")]),
            ("alg_m04", "Algebra Capstone", [c("alg_010", "Algebra Synthesis",
                                               ["alg_005", "alg_006", "alg_008"], kind="capstone")])],
            [("alg_proj_01", "Model a Line", ["alg_004", "alg_005"])]),
        _subject("trigonometry", "Trigonometry", 1, ["algebra"], [
            ("trig_m01", "Angles", [c("trig_001", "Angles", ["alg_002"]),
                                    c("trig_002", "Sine and Cosine", ["trig_001"]),
                                    c("trig_003", "Identities", ["trig_002"])])],
            [("trig_proj_01", "Measure a Tree", ["trig_002"])]),
        _subject("precalculus", "Pre-Calculus", 1, ["algebra", "trigonometry"], [
            ("precalc_m01", "Functions", [c("precalc_001", "Functions", ["alg_004", "trig_002"]),
                                          c("precalc_002", "Limits Preview", ["precalc_001"])])]),
        _subject("single_variable_calculus", "Single-Variable Calculus", 2, ["precalculus"], [
            ("calc1_m01", "Derivatives", [c("calc1_001", "Derivatives", ["precalc_002"]),
                                          c("calc1_002", "Integrals", ["calc1_001"])])],
            [("calc1_proj_01", "Area Under a Curve", ["calc1_002"])]),
        _subject("multivariable_calculus", "Multivariable Calculus", 2, ["single_variable_calculus"], [
            ("mvc_m01", "Partial Derivatives", [c("mvc_001", "Partial Derivatives", ["calc1_001"])])]),
        _subject("linear_algebra", "Linear Algebra", 2, ["single_variable_calculus"], [
            ("linalg_m01", "Vectors", [c("linalg_001", "Vectors", ["alg_004"]),
                                       c("linalg_002", "Matrices", ["linalg_001"])])]),
    ]


def write_curriculum(folder, files):
    """Write curriculum data (index.json and one file per subject) into `folder`; return a Curriculum."""
    os.makedirs(folder, exist_ok=True)
    for data in files:
        with open(os.path.join(folder, data["domain"] + ".json"), "w", encoding="utf-8") as handle:
            json.dump(data, handle)
    with open(os.path.join(folder, curriculum.INDEX_FILE), "w", encoding="utf-8") as handle:
        json.dump(curriculum.build_index(files), handle)
    return curriculum.Curriculum(folder)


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
        self.cur = self.make_curriculum()
        self.state = store.init_home(self.home, self.settings, self.learner, self.created)

    def make_curriculum(self):
        return curriculum.default()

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


class SmallHomeCase(HomeCase):
    """HomeCase on the small curriculum of `small_curriculum_files` (target: precalculus)."""

    learner = {"name": "Ada", "goal": "physics", "target": "precalculus"}

    def make_curriculum(self):
        return write_curriculum(os.path.join(self.tmp, "curriculum"), small_curriculum_files())
