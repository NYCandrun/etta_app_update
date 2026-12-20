"""Shared fixtures for the test_quizflow_* files (no tests of its own).

The quiz flow is tested against the REAL curriculum and the REAL store, in a
throwaway learner home, with every time passed in explicitly.

The quizzes built here are easy to answer on purpose: every multiple-choice
question has the right answer at "b" (and a diagnosed wrong answer at "a"),
every fill-in accepts KEY_NUMBER, and free responses need a tutor's score.
The key carries marker strings (KEY_*) that must never reach the learner.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

SCRIPTS = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "etta-tutor", "scripts"))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from ettalib import constants as C  # noqa: E402
from ettalib import curriculum, quizflow, store  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

CUR = curriculum.default()
START = datetime(2026, 12, 21, 15, 0, 0, tzinfo=timezone.utc)   # a Monday
TODAY = "2026-12-21"

FIRST = "alg_001"            # Real Number System: no prerequisites
FIRST_TITLE = "Real Number System"
SECOND = "alg_002"           # Order of Operations: needs alg_001
OPENED_BY_FIRST = ["alg_002", "alg_003", "alg_019"]   # each needs only alg_001

KEY_NUMBER = "31337"
KEY_EXPLANATION = "KEY-EXPLANATION"
KEY_RUBRIC = "KEY-RUBRIC"
KEY_MISCONCEPTION = "key_misconception"
KEY_MARKERS = (KEY_NUMBER, KEY_EXPLANATION, KEY_RUBRIC, KEY_MISCONCEPTION,
               "isCorrect", "is_transfer", "difficulty", "blanks", "rubric")


# --- building quiz files -----------------------------------------------------------------

def mc(prompt, transfer=False):
    return {"type": "multiple_choice", "prompt": prompt,
            "options": [{"id": "a", "text": "first choice", "isCorrect": False,
                         "misconception": KEY_MISCONCEPTION},
                        {"id": "b", "text": "second choice", "isCorrect": True},
                        {"id": "c", "text": "third choice", "isCorrect": False},
                        {"id": "d", "text": "fourth choice", "isCorrect": False}],
            "explanation": KEY_EXPLANATION + " for " + prompt, "difficulty": 2, "is_transfer": transfer}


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


def judgements_for(quiz, wrong=(), blank=()):
    """The judgements those answers need: a score for every answered free response."""
    out = {}
    for number, question in enumerate(quiz, start=1):
        qid = "q%d" % number
        if question["type"] == "free_response" and qid not in blank:
            out[qid] = {"score": 0.0 if qid in wrong else 1.0}
    return {"judgements": out}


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

    def record(self, judgements=None, felt=None, now=START):
        return quizflow.record(self.home, self.state, CUR, judgements, felt, now)

    def sit(self, cid=FIRST, kind="standard", quiz=None, wrong=(), blank=(), felt=None, now=START):
        """A whole quiz: new, submit, record. Returns the record reply."""
        quiz = standard_quiz() if quiz is None else quiz
        self.new(cid, kind, quiz, now)
        self.submit(answers_for(quiz, wrong, blank), now)
        return self.record(judgements_for(quiz, wrong, blank), felt, now)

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
        return self.state["xp"]["total"]

    def saved(self):
        """The state as a fresh load reads it from disk, without working keys."""
        return {key: value for key, value in store.load(self.home).items() if not key.startswith("_")}

    def events(self, kind=None):
        """History events, oldest first; only those of type `kind` when given."""
        out = []
        for folder, _, names in sorted(os.walk(os.path.join(self.home, "history"))):
            for name in sorted(names):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    out.extend(json.loads(line) for line in handle if line.strip())
        out.sort(key=lambda event: event["seq"])
        return [event for event in out if kind is None or event["type"] == kind]

    def read(self, relpath):
        with open(os.path.join(self.home, relpath), encoding="utf-8") as handle:
            return handle.read()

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
