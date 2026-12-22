"""Shared fixtures for the test_quizflow_* files (no tests of its own).

The quiz flow is tested against a SMALL curriculum of known shape, written once
per test run to a temporary folder (the shipped curriculum is revised over
time, so nothing here depends on its content), with the REAL store in a
throwaway learner home and every time passed in explicitly.

    algebra (phase 1)
      alg_m01 Numbers and Operations: alg_001 -> alg_002, alg_003 ; alg_004 (alg_003) ;
                                      alg_005 (alg_002, alg_003)
      alg_m02 Linear Equations:       alg_006, alg_007 (alg_005) ; alg_008 (alg_006, alg_007) ;
                                      alg_010 (alg_008) ; alg_011 (alg_010)
      alg_m03 Graphs:                 alg_019 (alg_001) ; alg_020 (alg_019)
      alg_m04 Algebra Capstone:       alg_030 capstone (alg_004, alg_011, alg_020)
    trigonometry (phase 1)
      trig_m01 Angles:                trig_001 (alg_002) -> trig_002 -> trig_007
      trig_m02 Trigonometry Capstone: trig_010 capstone (trig_007)
    classical_mechanics (phase 3)
      mech_m01 Motion:                mech_001 (alg_010) -> mech_002
    projects: alg_proj_01 needs alg_001 and alg_002 ; trig_proj_01 needs trig_002

The quizzes built here are easy to answer on purpose: every multiple-choice
question has the right answer at "b" (and a diagnosed wrong answer at "a"),
every fill-in accepts KEY_NUMBER, and free responses need a tutor's score.
The key carries marker strings (KEY_*) that must never reach the learner.
"""

import atexit
import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _paths  # noqa: E402

SCRIPTS = _paths.SCRIPTS_DIR   # test_cli imports it from here
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from ettalib import constants as C  # noqa: E402
from ettalib import curriculum, quizflow, store  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

START = datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc)   # a Monday
TODAY = "2026-12-21"

FIRST = "alg_001"            # no prerequisites
FIRST_TITLE = "Real Number System"
SECOND = "alg_002"           # needs alg_001
OPENED_BY_FIRST = ["alg_002", "alg_003", "alg_019"]   # each needs only alg_001
TESTOUT_TARGET = "alg_010"   # seven prerequisites, none of them alg_004
CAPSTONE = "alg_030"
PHYSICS = "mech_001"         # a concept in a phase 3 subject

KEY_NUMBER = "31337"
KEY_EXPLANATION = "KEY-EXPLANATION"
KEY_RUBRIC = "KEY-RUBRIC"
KEY_MISCONCEPTION = "key_misconception"
KEY_MARKERS = (KEY_NUMBER, KEY_EXPLANATION, KEY_RUBRIC, KEY_MISCONCEPTION,
               "isCorrect", "is_transfer", "difficulty", "blanks", "rubric")


# --- the small curriculum ----------------------------------------------------------------

def _concept(cid, title, prerequisites=(), kind=None):
    record = {"id": cid, "title": title, "prerequisites": list(prerequisites),
              "learning_objectives": ["Explain " + title, "Use " + title],
              "error_patterns": ["mixes_up_" + cid], "difficulty_tier": 1}
    if kind:
        record["kind"] = kind
    return record


def _module(mid, title, order, concepts):
    return {"id": mid, "title": title, "order": order, "concepts": concepts}


def small_files():
    return [
        {"domain": "algebra", "display_name": "Algebra", "phase": 1, "description": "d",
         "prerequisites": [],
         "modules": [
             _module("alg_m01", "Numbers and Operations", 1, [
                 _concept("alg_001", FIRST_TITLE),
                 _concept("alg_002", "Order of Operations", ["alg_001"]),
                 _concept("alg_003", "Variables and Expressions", ["alg_001"]),
                 _concept("alg_004", "Properties of Operations", ["alg_003"]),
                 _concept("alg_005", "Combining Like Terms", ["alg_002", "alg_003"])]),
             _module("alg_m02", "Linear Equations", 2, [
                 _concept("alg_006", "One-Step Equations", ["alg_005"]),
                 _concept("alg_007", "Two-Step Equations", ["alg_005"]),
                 _concept("alg_008", "Multi-Step Equations", ["alg_006", "alg_007"]),
                 _concept("alg_010", "Solving One-Variable Linear Equations", ["alg_008"]),
                 _concept("alg_011", "Literal Equations", ["alg_010"])]),
             _module("alg_m03", "Graphs", 3, [
                 _concept("alg_019", "The Coordinate Plane", ["alg_001"]),
                 _concept("alg_020", "Graphing Lines", ["alg_019"])]),
             _module("alg_m04", "Algebra Capstone", 4, [
                 _concept("alg_030", "Algebra Capstone", ["alg_004", "alg_011", "alg_020"],
                          kind="capstone")])],
         "projects": [{"id": "alg_proj_01", "title": "Order Matters", "description": "Evaluate",
                       "required_concepts": ["alg_001", "alg_002"],
                       "learning_objectives": ["Evaluate", "Explain"]}]},
        {"domain": "trigonometry", "display_name": "Trigonometry", "phase": 1, "description": "d",
         "prerequisites": ["algebra"],
         "modules": [
             _module("trig_m01", "Angles", 1, [
                 _concept("trig_001", "Angle Measure", ["alg_002"]),
                 _concept("trig_002", "Right-Triangle Ratios", ["trig_001"]),
                 _concept("trig_007", "The Unit Circle", ["trig_002"])]),
             _module("trig_m02", "Trigonometry Capstone", 2, [
                 _concept("trig_010", "Trigonometry Capstone", ["trig_007"], kind="capstone")])],
         "projects": [{"id": "trig_proj_01", "title": "Measure a Tree", "description": "Ratios",
                       "required_concepts": ["trig_002"], "learning_objectives": ["Measure"]}]},
        {"domain": "classical_mechanics", "display_name": "Classical Mechanics", "phase": 3,
         "description": "d", "prerequisites": ["algebra"],
         "modules": [
             _module("mech_m01", "Motion", 1, [
                 _concept("mech_001", "Kinematics in One Dimension", ["alg_010"]),
                 _concept("mech_002", "Free Fall", ["mech_001"])])],
         "projects": []},
    ]


PLACEMENT = {
    "ladder": [{"probe": "alg_010", "seed_modules": ["alg_m01"]},
               {"probe": "alg_011", "seed_modules": ["alg_m02"]},
               {"probe": "alg_020", "seed_modules": ["alg_m03"]},
               {"probe": "alg_030", "seed_modules": ["alg_m04"]}],
    "side": [{"probe": "trig_007", "min_rung": 2},
             {"probe": "mech_001", "min_rung": 3}],
}


def _write_curriculum():
    root = tempfile.mkdtemp(prefix="etta-quiz-cur-")
    atexit.register(shutil.rmtree, root, True)
    data_dir = os.path.join(root, "data", "curriculum")
    os.makedirs(data_dir)
    files = small_files()
    for data in files:
        with open(os.path.join(data_dir, data["domain"] + ".json"), "w", encoding="utf-8") as handle:
            json.dump(data, handle)
    with open(os.path.join(data_dir, "index.json"), "w", encoding="utf-8") as handle:
        json.dump(curriculum.build_index(files), handle)
    with open(os.path.join(root, "data", "placement.json"), "w", encoding="utf-8") as handle:
        json.dump(PLACEMENT, handle)
    return curriculum.Curriculum(data_dir)


CUR = _write_curriculum()


# --- building quiz files -----------------------------------------------------------------

def mc(prompt, transfer=False, concept_id=None):
    question = {"type": "multiple_choice", "prompt": prompt,
                "options": [{"id": "a", "text": "first choice", "isCorrect": False,
                             "misconception": KEY_MISCONCEPTION},
                            {"id": "b", "text": "second choice", "isCorrect": True},
                            {"id": "c", "text": "third choice", "isCorrect": False},
                            {"id": "d", "text": "fourth choice", "isCorrect": False}],
                "explanation": KEY_EXPLANATION + " for " + prompt, "difficulty": 2, "is_transfer": transfer}
    if concept_id:
        question["concept_id"] = concept_id
    return question


def fib(prompt, transfer=False):
    return {"type": "fill_in_blank", "prompt": prompt, "blanks": [KEY_NUMBER],
            "explanation": KEY_EXPLANATION + " for " + prompt, "difficulty": 2, "is_transfer": transfer}


def free(prompt, transfer=False):
    return {"type": "free_response", "prompt": prompt, "rubric": KEY_RUBRIC + ": 1 point for the idea.",
            "explanation": KEY_EXPLANATION + " for " + prompt, "difficulty": 3, "is_transfer": transfer}


def standard_quiz(tag="A"):
    """Ten questions: q1-q5 multiple choice, q6-q7 fill-in, q8 free response,
    q9-q10 multiple-choice TRANSFER questions. `tag` makes the prompts unique."""
    return ([mc("%s choose %d" % (tag, n)) for n in range(1, 6)]
            + [fib("%s fill %d" % (tag, n)) for n in (6, 7)]
            + [free("%s explain 8" % tag)]
            + [mc("%s apply %d" % (tag, n), transfer=True) for n in (9, 10)])


def choice_quiz(tag, n, transfers=1):
    """`n` multiple-choice questions, the last `transfers` of them transfer questions."""
    return [mc("%s item %d" % (tag, i), transfer=i > n - transfers) for i in range(1, n + 1)]


def varied(quiz):
    """A copy of `quiz` whose right options are not all in one place: the first
    multiple-choice question has its right option at "c". A quiz built above then draws no
    warning (C325, C398)."""
    out = copy.deepcopy(quiz)
    first = next(question for question in out if question["type"] == "multiple_choice")
    first["options"][1]["isCorrect"], first["options"][2]["isCorrect"] = False, True
    return out


def same_place(n):
    """The warning a quiz built here draws once it has four multiple-choice questions (`n` of
    them): the right option of every one is "b" (C398)."""
    return ("the right option is the second in all %d multiple-choice questions: vary its place, so that "
            "the pattern cannot be answered instead of the questions" % n)


def one_transfer(kind):
    """The warning a standard quiz or a test-out draws when it has one transfer question
    where the plan asks for two (C398)."""
    return ("a %s quiz usually has 2 transfer questions (found 1): transfer answers carry a quarter of "
            "mastery, so follow the plan's mix unless there is a reason not to" % kind)


def apart_from_same_place(warnings, n):
    """`warnings` without the one above, which must be among them."""
    assert warnings.count(same_place(n)) == 1, warnings
    return [text for text in warnings if text != same_place(n)]


def with_set(quiz, number):
    """The same quiz with a set number written into every prompt, so that the engine does not
    take it for an earlier quiz under new wording (the helpers above differ only by a tag)."""
    out = copy.deepcopy(quiz)
    for question in out:
        question["prompt"] = "%s in set %d" % (question["prompt"], number)
    return out


def sheet(tag, concepts, per_concept, transfer_first=False):
    """A mixed or milestone sheet: `per_concept` multiple-choice questions on each concept,
    concept by concept. With `transfer_first` the first question on each is a transfer one."""
    return [mc("%s %s item %d" % (tag, cid, n), transfer=transfer_first and n == 1, concept_id=cid)
            for cid in concepts for n in range(1, per_concept + 1)]


def answers_for(quiz, wrong=(), blank=()):
    """An answers file for a quiz built above: right everywhere except the ids in `wrong`
    (answered wrongly) and `blank` (left blank)."""
    out = {}
    for number, question in enumerate(quiz, start=1):
        qid = "q%d" % number
        kind = question["type"]
        if qid in blank:
            out[qid] = ""
        elif kind == "multiple_choice":
            out[qid] = "a" if qid in wrong else "b"
        elif kind == "fill_in_blank":
            out[qid] = "5" if qid in wrong else KEY_NUMBER
        else:
            out[qid] = "my reasoning for " + qid
    return {"answers": out}


def judgments_for(quiz, wrong=(), blank=()):
    """The judgments those answers need: a score for every answered free response."""
    out = {}
    for number, question in enumerate(quiz, start=1):
        qid = "q%d" % number
        if question["type"] == "free_response" and qid not in blank:
            out[qid] = {"score": 0.0 if qid in wrong else 1.0}
    return {"judgments": out}


def completed_row(**changes):
    """A concept row that is quizzed and comfortably completed, last quizzed yesterday.

    The stored mastery is what the window computes (ten right answers, two of them in a new
    setting: 1.0), as it is in a real record. A test of a concept near the gate passes its
    own `window` and the `mastery` that window gives."""
    row = {"attempts": 2, "mastery": 1.0, "window": [1] * 8 + [3, 3], "ease": 2.5, "interval": 6,
           "streak": 2, "due": day(5), "last_attempt": day(-1), "last_correct": day(-1), "awards": "qm"}
    row.update(changes)
    return row


# --- the test case -----------------------------------------------------------------------

class QuizCase(unittest.TestCase):
    """A learner home with onboarding finished and nothing seeded: only alg_001 is open."""

    settings = {}
    placed = True

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-quiz-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "Etta")
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = "2026-12-21T15:00:00Z"
        self.addCleanup(self._restore_clock, previous)
        store.init_home(self.home, self.settings, {"target": "astrophysics"}, START)
        self.state = store.load(self.home)
        if self.placed:
            self.state["onboarding"] = {"complete": True, "placement": None}
            store.commit(self.home, self.state, "test_setup", {}, START)

    @staticmethod
    def _restore_clock(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    # --- driving the flow ---

    def new(self, cid=FIRST, kind="standard", quiz=None, now=START):
        return quizflow.new(self.home, self.state, CUR, cid, kind,
                            standard_quiz() if quiz is None else quiz, now)

    def submit(self, answers, now=START, blank_rest=False):
        return quizflow.submit(self.home, self.state, CUR, answers, now, blank_rest=blank_rest)

    def record(self, judgments=None, felt=None, now=START):
        return quizflow.record(self.home, self.state, CUR, judgments, felt, now)

    def sit(self, cid=FIRST, kind="standard", quiz=None, wrong=(), blank=(), felt=None, now=START):
        """A whole quiz: new, submit, record. Returns the record reply."""
        quiz = standard_quiz() if quiz is None else quiz
        self.new(cid, kind, quiz, now)
        self.submit(answers_for(quiz, wrong, blank), now)
        return self.record(judgments_for(quiz, wrong, blank), felt, now)

    def set_rows(self, rows):
        """Put concept rows in place (and save them) before a test drives the flow."""
        for cid, values in rows.items():
            row = store.row(self.state, cid)
            row.update(values)
            store.set_row(self.state, cid, row)
        store.commit(self.home, self.state, "test_setup", {}, START)

    def assertRaisesCode(self, code, call, *args, **kwargs):
        with self.assertRaises(EttaError) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, caught.exception.message)
        self.assertTrue(caught.exception.fix, "every error says what to do next")
        return caught.exception

    # --- looking at the result ---

    def row(self, cid=FIRST):
        return store.row(self.state, cid)

    def xp(self):
        return (self.state.get("xp") or {}).get("total") or 0

    def saved(self):
        """The state as a fresh load reads it from disk, without working keys."""
        return {key: value for key, value in store.load(self.home).items() if not key.startswith("_")}

    def events(self, kind=None):
        """History events, oldest first; only those of type `kind` when given."""
        out = []
        for folder, _, names in sorted(os.walk(os.path.join(self.home, "history"))):
            for name in sorted(names):
                if not name.endswith(".jsonl"):
                    continue
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    out.extend(json.loads(line) for line in handle if line.strip())
        out.sort(key=lambda event: event["seq"])
        return [event for event in out if kind is None or event["type"] == kind]

    def read(self, relpath):
        with open(os.path.join(self.home, relpath), encoding="utf-8") as handle:
            return handle.read()

    def exists(self, relpath):
        return os.path.isfile(os.path.join(self.home, relpath))

    def history_text(self):
        return "".join(self.read(os.path.relpath(os.path.join(folder, name), self.home))
                       for folder, _, names in os.walk(os.path.join(self.home, "history"))
                       for name in names)

    def assertDirtyExists(self, reply):
        self.assertTrue(reply["dirty"])
        self.assertEqual(len(reply["dirty"]), len(set(reply["dirty"])), "no path listed twice")
        for relpath in reply["dirty"]:
            self.assertTrue(os.path.isfile(os.path.join(self.home, relpath)), relpath)

    def assertNoKey(self, value):
        """Nothing from the answer key appears anywhere in `value`."""
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        for marker in KEY_MARKERS:
            self.assertNotIn(marker, text)


def later(days=0, hours=0, minutes=0):
    return START + timedelta(days=days, hours=hours, minutes=minutes)


def day(offset):
    """'YYYY-MM-DD' `offset` days after the start date."""
    return (START + timedelta(days=offset)).date().isoformat()
