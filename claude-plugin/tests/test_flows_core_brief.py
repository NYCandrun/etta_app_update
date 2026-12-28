"""brief.py: the tutoring brief for each purpose, on a learner with real history
(mistakes, shaky prerequisites, tutor notes, explanations that worked), on the
small test curriculum; and size bounds on the shipped curriculum (properties only).
"""

import copy
import json
import re
import tempfile
import unittest
from unittest import mock

from test_flows_core_support import (HomeCase, NOW, TODAY, concept, days_from_today, ids, quizzed, real,
                                     seeded, small_files, write_curriculum)

from ettalib import brief, lessons, mastery, placement, session, store
from ettalib import constants as C
from ettalib.errors import EttaError

TARGET = "alg_008"          # Completing the Square; needs alg_006 (placed) and alg_007 (weak)
NEXT = "trig_003"           # needs trig_002 (overdue) and alg_008 (the target)
QUIZ_ID = "q-20261219-180000-alg_008"

MISTAKES = [    # newest first, as the quiz flow stores them
    {"date": "2026-12-19", "q": "Solve x^2 + 6x + 2 = 0 by completing the square.",
     "a": "x = -6 +- sqrt(34)", "correct": "x = -3 +- sqrt(7)",
     "pattern": "uses_b_instead_of_b_over_2_when_completing_the_square",
     "note": "added 36 instead of 9 to both sides"},
    {"date": "2026-12-19", "q": "Write x^2 - 10x + 7 in the form (x + p)^2 + q.",
     "a": "(x - 5)^2 + 7", "correct": "(x - 5)^2 - 18",
     "pattern": "forgets_to_subtract_added_constant_to_maintain_equality",
     "note": "completed the square but kept the old constant"},
    {"date": "2026-12-17", "q": "What must be added to x^2 + 8x to make a perfect square?",
     "a": "64", "correct": "16",
     "pattern": "uses_b_instead_of_b_over_2_when_completing_the_square", "note": ""},
    {"date": "2026-12-15", "q": "Find the vertex of y = x^2 + 4x + 1.",
     "a": "(2, -3)", "correct": "(-2, -3)",
     "pattern": "drops_the_negative_sign", "note": "an older slip, outside the usual three"},
]
RECENT = [{"date": "2026-12-19", "kind": "review", "percent": 40},
          {"date": "2026-12-17", "kind": "standard", "percent": 50}]


def with_day(entry, day):
    """A copy of a dated entry with its day of the week beside its date, as the brief gives it."""
    out = {"date": entry["date"], "day": day}
    out.update((key, value) for key, value in entry.items() if key != "date")
    return out


def compact(obj):
    """The bytes the CLI would print for this object."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def assert_nothing_empty(test, value, where="brief"):
    """No None, "", [] or {} anywhere in the brief."""
    test.assertNotIn(value, (None, "", [], {}), where)
    if isinstance(value, dict):
        for key, item in value.items():
            assert_nothing_empty(test, item, where + "." + key)
    elif isinstance(value, list):
        for n, item in enumerate(value):
            assert_nothing_empty(test, item, "%s[%d]" % (where, n))


def quiz_record(quiz_id, cid, kind, day, verdicts, transfer=(), concepts=None):
    """A quiz record in the shape quizflow writes: one question per verdict;
    `transfer` holds the indexes of transfer questions; `concepts` (one id per
    question) makes it a sheet over several concepts."""
    questions, results = [], []
    for n, verdict in enumerate(verdicts):
        question = {"id": "q%d" % (n + 1), "type": "short", "prompt": "question %d" % (n + 1),
                    "is_transfer": n in transfer}
        if concepts:
            question["concept_id"] = concepts[n]
        questions.append(question)
        results.append({"id": question["id"], "verdict": verdict,
                        "score": 1.0 if verdict == "correct" else 0.0, "pattern": None, "note": "",
                        "learner_answer": "x", "correct_answer": "y"})
    correct = sum(1 for verdict in verdicts if verdict == "correct")
    # C418: this record once had no "review", and a sheet's "title" was None. A record's file
    # is now read only if it holds what every reader of one uses (store.quiz_record_fault),
    # so both are here, as in every record quizflow writes. The brief reads neither.
    return {"quiz_id": quiz_id, "kind": kind, "concept": cid, "title": cid or "Mixed practice", "date": day,
            "questions": questions, "results": results,
            "score": {"correct": correct, "total": len(verdicts),
                      "percent": int(100.0 * correct / len(verdicts) + 0.5)},
            "passed": correct >= C.PASS_FRACTION * len(verdicts), "review": []}


class LearnerWithHistory(HomeCase):
    """Placed at rung 3, then struggling in the Quadratics module."""

    def setUp(self):
        super().setUp()
        state = self.new_state(
            placed=False,
            learner={"name": "Sam", "goal": "understand orbital mechanics", "target": "astrophysics",
                     "interests": ["rockets", "guitar"]})
        answers = [{"concept_id": p["id"], "correct": p["id"] in ("alg_002", "alg_004", "alg_006")}
                   for p in placement.probes(self.cur)]
        placement.apply_result(self.home, state, self.cur, answers, NOW)
        self.assertEqual(set(state["concepts"]), ids(1, 6))

        # trig_002: learned well, but its review is 9 days overdue
        quizzed(state, "trig_002", mastery=0.9, attempts=2, due_in=-9, last_days_ago=15)
        # alg_007: quizzed twice, still under the gate, with a mistake of its own
        quizzed(state, "alg_007", mastery=0.55, attempts=2, due_in=1, last_days_ago=3,
                mistakes=[{"date": "2026-12-18", "q": "Solve x^2 - 9 = 0.", "a": "x = 3",
                           "correct": "x = 3 or x = -3", "pattern": "Drops_the_negative_sign",
                           "note": "gave only the positive root"}])
        # alg_011: an earlier lesson where a scaffolded explanation landed
        quizzed(state, "alg_011", mastery=0.9, lesson_done="2026-12-20",
                explain={"rungs": 1, "worked": "scaffold"})
        # the concept in question: three quizzes, low mastery, no streak
        quizzed(state, TARGET, mastery=0.25, attempts=3, due_in=-1, last_days_ago=2,
                ease=2.1, interval=1, streak=0, window=[0, 2, 1, 0, 0, 1, 0, 0],
                mistakes=copy.deepcopy(MISTAKES), awards="lq", recent=copy.deepcopy(RECENT),
                lesson_started="2026-12-15", lesson_done="2026-12-16",
                explain={"rungs": 2, "worked": "analogy"}, last_quiz=QUIZ_ID)
        # the last quiz: 2 of 5, the transfer question (the fifth) answered right
        store.save_quiz_record(self.home, quiz_record(
            QUIZ_ID, TARGET, "review", "2026-12-19",
            ["correct", "incorrect", "incorrect", "incorrect", "correct"], transfer=(4,)))
        store.commit(self.home, state, "test_setup", {}, NOW)
        for n in range(7):
            lessons.add_note(self.home, state, "tutor note %d: prefers pictures before algebra" % n, NOW)
        self.state = self.reload()

    def build(self, purpose, cid=TARGET, **kwargs):
        kwargs.setdefault("home", self.home)
        return brief.build(self.state, self.cur, cid, purpose, TODAY, **kwargs)

    def set_row(self, cid, **fields):
        row = store.row(self.state, cid)
        row.update(fields)
        store.set_row(self.state, cid, row)


class BriefForEveryPurposeTests(LearnerWithHistory):
    def test_every_purpose_is_small_complete_and_carries_the_real_mistakes(self):
        for purpose in brief.PURPOSES:
            with self.subTest(purpose=purpose):
                got = self.build(purpose)
                size = len(compact(got))
                self.assertLess(size, 6 * 1024, "brief is %d bytes" % size)
                assert_nothing_empty(self, got)
                self.assertEqual(got["purpose"], purpose)

                # the learner's ACTUAL mistakes, newest first, word for word, each with its day
                self.assertEqual(got["mistakes"][0], with_day(MISTAKES[0], "Saturday, December 19"))
                self.assertEqual(got["mistakes"][1], with_day(MISTAKES[1], "Saturday, December 19"))
                self.assertEqual(got["mistakes"][2], with_day({k: v for k, v in MISTAKES[2].items() if v != ""},
                                                              "Thursday, December 17"))
                self.assertEqual(list(got["mistakes"][0]), ["date", "day", "q", "a", "correct", "pattern", "note"])
                text = compact(got).decode("utf-8")
                self.assertIn("x = -6 +- sqrt(34)", text)
                self.assertIn("added 36 instead of 9 to both sides", text)
                if purpose in ("lesson", "explain", "review"):
                    # a re-teach (mastery under BAND_LOW) works from every distinct mistake kept:
                    # the older ones by their pattern alone
                    self.assertEqual(len(got["mistakes"]), len(MISTAKES))
                    self.assertEqual(got["mistakes"][3], {"date": MISTAKES[3]["date"], "day": "Tuesday, December 15",
                                                          "pattern": MISTAKES[3]["pattern"]})
                    self.assertNotIn("Find the vertex", text)
                else:
                    self.assertEqual(len(got["mistakes"]), C.MISTAKES_IN_BRIEF)
                    self.assertNotIn("Find the vertex", text, "the fourth mistake stays out")
                for section in ("concept", "learner", "mistakes", "recurring_patterns",
                                "shaky_prerequisites", "what_worked", "profile", "struggle", "plan"):
                    self.assertIn(section, got)

    def test_a_relearn_leads_with_the_mistakes_and_a_quiz_does_not(self):
        # mastery 0.25 is under BAND_LOW: lessons, explanations and reviews re-teach first
        for purpose in ("lesson", "explain", "review"):
            with self.subTest(purpose=purpose):
                got = self.build(purpose)
                self.assertEqual(list(got)[:3], ["purpose", "mistakes", "recurring_patterns"])
                self.assertTrue(got["plan"]["relearn"])
        for purpose in ("quiz", "retry", "testout", "check"):
            with self.subTest(purpose=purpose):
                got = self.build(purpose)
                self.assertEqual(list(got)[:2], ["purpose", "concept"])
                self.assertNotIn("relearn", got["plan"])

    def test_concept_section(self):
        got = self.build("quiz")["concept"]
        record = self.cur.concept(TARGET)
        self.assertEqual(got, {
            "id": TARGET, "title": "Completing the Square", "domain": "algebra", "module": "Quadratics",
            "tier": 2, "objectives": record["learning_objectives"], "error_patterns": record["error_patterns"],
            "prerequisites": [
                {"id": "alg_006", "title": "Multi-Step Equations", "status": "completed",
                 "mastery": round(C.SEED_MASTERY, 2)},
                {"id": "alg_007", "title": "Factoring Quadratics", "status": "in_progress", "mastery": 0.55}],
            # what builds on it: the first two open once this is complete; the third also needs
            # The Unit Circle, whose review is overdue past its grace period (an empty list is left out)
            "leads_to": [{"title": "The Quadratic Formula"}, {"title": "Graphing Parabolas"},
                         {"title": "Pythagorean Identities", "also_needs": ["The Unit Circle"]}]})
        self.assertNotIn("kind", got, "an ordinary concept has no kind")

    def test_bridge_and_capstone_concepts_say_what_they_are(self):
        self.assertEqual(self.build("lesson", cid="trig_004")["concept"]["kind"], "bridge")
        capstone = self.build("lesson", cid="alg_012")["concept"]
        self.assertEqual(capstone["kind"], "capstone")
        self.assertEqual(capstone["n_prerequisites"], 3)
        self.assertNotIn("prerequisites", capstone)

    def test_learner_section(self):
        learner = self.build("review")["learner"]
        self.assertEqual(learner, {
            "status": "in_progress", "review_due": True, "mastery": 0.25, "band": "low",
            "attempts": 3, "streak": 0, "ease": 2.1, "days_since_last": 2,
            "next_review": days_from_today(-1),
            "last_quiz": {"date": "2026-12-19", "percent": 40},
            "recent": [with_day(RECENT[0], "Saturday, December 19"), with_day(RECENT[1], "Thursday, December 17")],
        })

    def test_recent_is_capped(self):
        self.set_row(TARGET, recent=RECENT * 5)
        self.assertEqual(len(self.build("quiz")["learner"]["recent"]), C.RECENT_QUIZZES_KEPT)

    def test_learner_completed_on_when_the_quiz_flow_recorded_it(self):
        self.set_row(TARGET, mastery=0.9, streak=1, completed_on="2026-12-19")
        learner = self.build("review")["learner"]
        self.assertEqual((learner["status"], learner["completed_on"]), ("completed", "2026-12-19"))

    def test_last_quiz_without_the_home_still_gives_the_date(self):
        self.assertEqual(self.build("review", home=None)["learner"]["last_quiz"], {"date": "2026-12-19"})

    def test_last_quiz_with_a_lost_record_still_gives_the_date(self):
        self.state["concepts"][TARGET]["last_quiz"] = "q-20261218-090000-alg_008"   # no such file
        self.assertEqual(self.build("review")["learner"]["last_quiz"], {"date": "2026-12-18"})

    def test_a_sheet_over_several_concepts_is_read_for_this_concept_only(self):
        quiz_id = "q-20261220-100000-mixed"
        record = quiz_record(
            quiz_id, None, "mixed", "2026-12-20",
            ["correct", "correct", "incorrect", "incorrect", "incorrect", "incorrect"], transfer=(2,),
            concepts=[TARGET, TARGET, TARGET, "alg_007", "alg_007", "alg_007"])
        record["results"][2]["score"] = 0.5     # partial credit below the line: still a wrong answer
        store.save_quiz_record(self.home, record)
        self.set_row(TARGET, last_quiz=quiz_id,
                     recent=[{"date": "2026-12-20", "kind": "mixed", "percent": 67, "quiz_id": quiz_id}])
        got = self.build("retry")
        self.assertEqual(got["learner"]["recent"][0]["score"], "2 of 3")
        # two of its three answers right (counting points would give 83)
        self.assertEqual(got["learner"]["last_quiz"], {"date": "2026-12-20", "percent": 67})

    def test_a_question_left_out_of_a_sheet_is_left_out_of_the_concepts_share_here_too(self):
        # C037: a right answer set aside (its key was wrong, or it repeated an earlier
        # question) counts neither way in the quiz, but the share read here still counted
        # it as right: 67 where the concept's row says 50.
        quiz_id = "q-20261220-100000-mixed"
        for reason in ("invalid", "repeat"):
            record = quiz_record(
                quiz_id, None, "mixed", "2026-12-20",
                ["correct", "correct", "incorrect", "correct", "correct", "correct"], transfer=(2,),
                concepts=[TARGET, TARGET, TARGET, "alg_007", "alg_007", "alg_007"])
            record["results"][0]["set_aside"] = reason
            store.save_quiz_record(self.home, record)
            self.set_row(TARGET, last_quiz=quiz_id)
            self.assertEqual(self.build("retry")["learner"]["last_quiz"], {"date": "2026-12-20", "percent": 50},
                             reason)
        # A share with every question set aside is not recorded by the quiz flow; a record
        # that holds one all the same gives the date alone, never a division by zero.
        for result in record["results"][:3]:
            result["set_aside"] = "invalid"
        # C418: this test once took the "score" out of the record at this point and required
        # the date alone. A record without its score is damage now and is not read at all
        # (store.quiz_record_fault), so that alone would no longer reach the share. Both are
        # held: with its score the share is worked out, nothing is left in it, and the brief
        # falls back on the sheet's own percent as it always has; without its score the
        # record is not read, and the date alone is given, as for a record that is lost.
        store.save_quiz_record(self.home, record)
        self.assertEqual(self.build("retry")["learner"]["last_quiz"], {"date": "2026-12-20", "percent": 83})
        record.pop("score")
        store.save_quiz_record(self.home, record)
        self.assertEqual(self.build("retry")["learner"]["last_quiz"], {"date": "2026-12-20"})

    def test_recurring_patterns_span_the_concept_and_its_direct_prerequisites(self):
        got = self.build("quiz")["recurring_patterns"]
        self.assertEqual(got, [
            "uses_b_instead_of_b_over_2_when_completing_the_square",    # twice on this concept
            "drops_the_negative_sign",                                  # once here, once on alg_007
        ])
        self.assertNotIn("forgets_to_subtract_added_constant_to_maintain_equality", got)

    def test_a_mistake_left_behind_is_marked_settled_and_no_longer_recurring(self):
        # C352: a pattern seen twice stayed "recurring", with the note to re-test it, however
        # many clean quizzes followed. Two passed quizzes after the day it was last seen
        # settle it: it stays in the brief as history, marked, and is no longer a target.
        passes = [{"date": "2026-12-21", "kind": "review", "percent": 100, "passed": True},
                  {"date": "2026-12-19", "kind": "retry", "percent": 100, "passed": True},
                  {"date": "2026-12-19", "kind": "review", "percent": 40, "passed": False}]
        self.set_row(TARGET, recent=passes, mastery=0.9, streak=2)
        got = self.build("review")
        self.assertEqual([(mistake["date"], mistake.get("settled")) for mistake in got["mistakes"]],
                         [("2026-12-19", None), ("2026-12-19", None), ("2026-12-17", True)],
                         "the mistakes of December 19 have one pass on a later day: not settled yet")
        self.assertEqual(list(got["mistakes"][2])[-1], "settled")
        self.assertNotIn("recurring_patterns", got, "the alg_007 sighting alone is one, not two")
        self.assertIn(brief.RETEST_NOTE, got["plan"]["notes"], "two listed mistakes are still live")
        # a third pass settles the last one: nothing is left to re-test or reinforce
        self.set_row(TARGET, recent=[{"date": "2026-12-22", "kind": "review", "percent": 100, "passed": True}]
                     + passes[:2])
        got = self.build("review")
        self.assertEqual([mistake.get("settled") for mistake in got["mistakes"]], [True, True, True])
        self.assertNotIn(brief.RETEST_NOTE, got["plan"]["notes"])
        self.assertNotIn("reinforce", self.build("lesson", cid="alg_009")["plan"])
        # a quiz that was not passed, a milestone's share with a slip and a quiz on the same day do not count
        for entry in ({"date": "2026-12-21", "kind": "review", "percent": 60, "passed": False},
                      {"date": "2026-12-21", "kind": "milestone", "percent": 50},
                      {"date": "2026-12-15", "kind": "retry", "percent": 100, "passed": True}):
            self.set_row(TARGET, recent=[passes[1], entry])
            self.assertEqual([mistake.get("settled") for mistake in self.build("review")["mistakes"]],
                             [None, None, None], entry)

    def test_a_settled_mistake_on_a_prerequisite_is_not_carried_to_what_builds_on_it(self):
        # C352: the prerequisite's own later quizzes decide.
        self.assertIn("drops_the_negative_sign", self.build("quiz")["recurring_patterns"])
        self.set_row("alg_007", recent=[{"date": "2026-12-20", "kind": "review", "percent": 100, "passed": True},
                                        {"date": "2026-12-19", "kind": "retry", "percent": 100, "passed": True}])
        self.assertEqual(self.build("quiz")["recurring_patterns"],
                         ["uses_b_instead_of_b_over_2_when_completing_the_square"])

    def test_shaky_prerequisites_and_their_reasons(self):
        self.assertEqual(self.build("lesson")["shaky_prerequisites"], [
            {"id": "alg_006", "title": "Multi-Step Equations", "reason": "unverified placement"},
            {"id": "alg_007", "title": "Factoring Quadratics", "reason": "mastery 0.55"},
        ])
        # the next concept along has an overdue prerequisite and a weak one
        self.assertEqual(self.build("testout", cid=NEXT)["shaky_prerequisites"], [
            {"id": "trig_002", "title": "The Unit Circle", "reason": "review overdue 9 days"},
            {"id": TARGET, "title": "Completing the Square", "reason": "mastery 0.25"},
        ])

    def test_a_prerequisite_inside_its_grace_period_is_not_shaky(self):
        quizzed(self.state, "trig_002", mastery=0.9, due_in=-C.OVERDUE_GRACE_DAYS)
        self.assertEqual([p["id"] for p in self.build("lesson", cid=NEXT)["shaky_prerequisites"]], [TARGET])
        quizzed(self.state, "trig_002", mastery=0.9, due_in=-C.OVERDUE_GRACE_DAYS - 1)
        shaky = self.build("lesson", cid=NEXT)["shaky_prerequisites"]
        self.assertEqual(shaky[0]["reason"], "review overdue %d days" % (C.OVERDUE_GRACE_DAYS + 1))

    def test_a_prerequisite_just_under_the_gate_is_shaky(self):
        quizzed(self.state, "trig_002", mastery=0.7049, due_in=5)
        shaky = self.build("lesson", cid=NEXT)["shaky_prerequisites"]
        self.assertEqual(shaky[0], {"id": "trig_002", "title": "The Unit Circle", "reason": "mastery 0.70"})
        quizzed(self.state, "trig_002", mastery=C.GATE, due_in=5)
        self.assertEqual([p["id"] for p in self.build("lesson", cid=NEXT)["shaky_prerequisites"]], [TARGET])

    def test_a_prerequisite_never_started_is_named_once_under_blocked_by(self):
        got = self.build("lesson", cid="precalc_002")       # needs precalc_001 (never started) and trig_002
        self.assertEqual(got["learner"]["status"], "locked")
        self.assertEqual(got["learner"]["blocked_by"], ["Composite Functions", "The Unit Circle"])
        self.assertEqual(got["shaky_prerequisites"],
                         [{"id": "trig_002", "title": "The Unit Circle", "reason": "review overdue 9 days"}])

    def test_numbers_are_shown_to_two_places_rounding_half_up(self):
        self.state["concepts"][TARGET]["mastery"] = 0.125      # Python's round() would give 0.12
        self.state["concepts"][TARGET]["ease"] = 2.2999999
        self.state["concepts"]["alg_007"]["mastery"] = 0.5549
        got = self.build("lesson")
        self.assertEqual(got["learner"]["mastery"], 0.13)
        self.assertEqual(got["learner"]["ease"], 2.3)
        self.assertEqual(got["concept"]["prerequisites"][1]["mastery"], 0.55)

    def test_a_mastery_just_under_the_gate_never_shows_as_the_gate(self):
        # 0.7955 rounds to 0.80, which would read as complete; the concept is not
        self.state["concepts"][TARGET]["mastery"] = 0.7955
        self.state["concepts"]["alg_007"]["mastery"] = 0.7955
        got = self.build("lesson")
        self.assertEqual(got["learner"]["status"], "in_progress")
        self.assertEqual(got["learner"]["mastery"], 0.79)
        self.assertEqual(got["concept"]["prerequisites"][1]["mastery"], 0.79)
        self.assertIn({"id": "alg_007", "title": "Factoring Quadratics", "reason": "mastery 0.79"},
                      got["shaky_prerequisites"])
        self.assertEqual(got["learner"]["mastery"], mastery.shown(0.7955, False))

    def test_what_worked(self):
        self.assertEqual(self.build("explain")["what_worked"],
                         {"this_concept": "analogy", "recent": ["scaffold", "analogy"]})
        # for a concept with no explanation history only the recent list is given
        self.assertEqual(self.build("lesson", cid=NEXT)["what_worked"], {"recent": ["scaffold", "analogy"]})

    def test_profile_has_the_newest_five_notes_and_the_placement(self):
        profile = self.build("lesson")["profile"]
        self.assertEqual(profile["goal"], "understand orbital mechanics")
        self.assertEqual(profile["target"], "astrophysics")
        self.assertEqual(profile["interests"], ["rockets", "guitar"])
        self.assertEqual(profile["notes"],
                         ["tutor note %d: prefers pictures before algebra" % n for n in (6, 5, 4, 3, 2)])
        self.assertEqual(profile["placement"], {"rung": 3, "correct": 3, "total": 6})
        self.assertNotIn("name", profile)

    def test_struggle_flag_with_the_detour(self):
        struggle = self.build("lesson")["struggle"]
        self.assertEqual(struggle, session.struggling(self.state, self.cur, TARGET, TODAY))
        self.assertTrue(struggle["flag"])
        self.assertEqual([step["id"] for step in struggle["detour"]], ["alg_006", "alg_007"])
        self.assertNotIn("struggle", self.build("lesson", cid="alg_007"))

    def test_a_plateau_reaches_the_brief_with_its_reason(self):
        # C092: quizzed six times, never completed, mastery between the bands.
        self.set_row("alg_007", attempts=C.PLATEAU_MIN_QUIZZES, window=[1, 0, 1, 1, 0, 1, 1, 0, 1, 1])
        for purpose in ("lesson", "review"):
            struggle = self.build(purpose, cid="alg_007")["struggle"]
            self.assertEqual((struggle["flag"], struggle["reason"], struggle["quizzes"]), (True, "plateau", 6))

    def test_build_only_reads(self):
        before = copy.deepcopy(self.state)
        for purpose in brief.PURPOSES:
            for cid in (TARGET, NEXT, "alg_012", "alg_006"):
                self.build(purpose, cid=cid)
        self.assertEqual(self.state, before)
        self.assertEqual(self.reload()["seq"], before["seq"])


class PlanTests(LearnerWithHistory):
    RELEARN_NOTE = ("Re-teach from the recorded mistakes first: for each one, show where it goes wrong "
                    "and the right method, then a fresh example; then a review quiz.")

    def test_relearn_lesson_plan(self):
        self.assertEqual(self.build("lesson")["plan"],
                         {"relearn": True, "depth": "fundamentals", "notes": [self.RELEARN_NOTE]})

    def test_explain_plan_adds_the_rungs_already_used(self):
        self.assertEqual(self.build("explain")["plan"],
                         {"relearn": True, "depth": "fundamentals", "rungs_used": 2,
                          "notes": [self.RELEARN_NOTE]})

    def test_an_ordinary_lesson_reinforces_the_listed_mistakes(self):
        self.set_row(TARGET, mastery=0.5)
        self.assertEqual(self.build("lesson")["plan"], {"depth": "standard", "reinforce": True})
        self.assertEqual(list(self.build("lesson"))[:2], ["purpose", "concept"])

    def test_teach_again_on_a_completed_concept(self):
        self.set_row(TARGET, mastery=0.9, streak=1)
        got = self.build("lesson")
        self.assertEqual(list(got)[:3], ["purpose", "mistakes", "recurring_patterns"])
        self.assertEqual(got["plan"], {
            "reteach": True, "depth": "advanced",
            "notes": ["Already completed: teach it again from the recorded mistakes (a repeat lesson earns "
                      "no XP), then offer a review quiz."]})

    def test_standard_quiz_plan(self):
        plan = self.build("quiz")["plan"]
        self.assertEqual(plan["kind"], "standard")
        self.assertEqual(plan["n_questions"], C.QUIZ_KINDS["standard"][0])
        self.assertEqual(plan["mix"], {"at_level": 4, "below": 2, "above": 2, "transfer": 2})
        self.assertEqual(plan["difficulty"], [1, 2])
        self.assertEqual(plan["notes"], [
            "Re-test the listed mistakes that fall within this concept's objectives, as new problems.",
            "Keep the 'below' questions on this concept's own objectives: a miss on a prerequisite question "
            "would count against this concept. Check a shaky prerequisite aloud instead.",
            "Write new problems, not new wording: questions from the concept's recent quizzes, close copies "
            "included, are rejected.",
        ])
        self.assertFalse(any("Aim the" in note for note in plan["notes"]))

    def test_review_plan_relearns_when_mastery_is_low(self):
        plan = self.build("review")["plan"]
        self.assertEqual((plan["kind"], plan["n_questions"], plan["relearn"]),
                         ("review", C.QUIZ_KINDS["review"][0], True))
        self.assertEqual(plan["mix"], {"at_level": 2, "below": 1, "above": 1, "transfer": 1})
        self.assertEqual(plan["notes"][0], "Mastery is low: re-teach from the listed mistakes first, then quiz.")

    def test_review_refreshes_when_the_last_quiz_was_not_a_pass(self):
        self.set_row(TARGET, mastery=0.6, streak=0)
        got = self.build("review")
        self.assertEqual(list(got)[:3], ["purpose", "mistakes", "recurring_patterns"])
        self.assertTrue(got["plan"]["refresh"])
        self.assertEqual(got["plan"]["notes"][0],
                         "The last quiz was not a pass: briefly re-teach from the listed mistakes, then quiz.")
        # a streak alone does not hide a failed last sitting
        self.set_row(TARGET, mastery=0.85, streak=1)
        self.assertTrue(self.build("review")["plan"]["refresh"])
        # a passed last quiz is a plain review
        self.set_row(TARGET, recent=[{"date": "2026-12-20", "kind": "review", "percent": 100}] + RECENT)
        plain = self.build("review")
        self.assertNotIn("refresh", plain["plan"])
        self.assertEqual(list(plain)[:2], ["purpose", "concept"])

    # Windows of recent answers (see mastery.py: 1 right, 0 wrong, 3 a right transfer
    # question, 2 a wrong one) that give each kind of retry.
    WITHOUT_TRANSFER = [3, 3] + [1] * 9 + [0] * 5     # four right answers in the usual setting complete it
    ONE_TRANSFER = [1] * 7 + [0] + [3, 2]               # 8 of 10 with a transfer question missed
    ONLY_THE_LONGEST = [1] * 6 + [0] * 2 + [2, 3]       # four are not enough; five, three in a new setting, are
    SHORT_OF_IT = [0, 2, 1, 0, 0, 1, 0, 0]              # no retry can complete it

    def retry_plan(self, window, **kwargs):
        self.set_row(TARGET, window=window, mastery=mastery.composite(window))
        return self.build("retry", **kwargs)["plan"]

    def test_retry_plan_targets_the_listed_mistakes(self):
        self.assertEqual(mastery.retry_transfer_needed(self.WITHOUT_TRANSFER, 4), 0)
        plan = self.retry_plan(self.WITHOUT_TRANSFER)
        self.assertEqual((plan["kind"], plan["n_questions"]), ("retry", C.QUIZ_KINDS["retry"][0]))
        self.assertEqual(plan["mix"], {"targeted": 4})
        self.assertIn("One question per listed mistake that falls within this concept's objectives, as a new "
                      "problem; a transfer question is not required.", plan["notes"])
        self.assertFalse(any("below" in note for note in plan["notes"]))

    def test_retry_asks_as_many_transfer_questions_as_completing_it_needs(self):
        k = mastery.retry_transfer_needed(self.ONE_TRANSFER, 4)
        self.assertEqual(k, 1)
        plan = self.retry_plan(self.ONE_TRANSFER)
        self.assertEqual(plan["mix"], {"targeted": 4 - k, "transfer": k})
        self.assertEqual(sum(plan["mix"].values()), plan["n_questions"])
        self.assertEqual(plan["recent_transfer"], ["question 5"])
        self.assertIn("1 of the 4 are transfer questions in a setting different from the one missed (see "
                      "recent_transfer): that is where the concept falls short; the rest target the listed mistakes "
                      "that fall within this concept's objectives, as new problems.", plan["notes"])

    def test_a_retry_too_short_to_complete_it_grows_to_the_longest(self):
        self.assertIsNone(mastery.retry_transfer_needed(self.ONLY_THE_LONGEST, 4))
        k = mastery.retry_transfer_needed(self.ONLY_THE_LONGEST, C.QUIZ_KINDS["retry"][2])
        self.assertIsNotNone(k)
        plan = self.retry_plan(self.ONLY_THE_LONGEST)
        self.assertEqual(plan["n_questions"], C.QUIZ_KINDS["retry"][2])
        self.assertEqual(plan["mix"], {"targeted": plan["n_questions"] - k, "transfer": k})

    def test_a_retry_that_cannot_complete_it_is_offered_as_practice(self):
        self.assertIsNone(mastery.retry_transfer_needed(self.SHORT_OF_IT, C.QUIZ_KINDS["retry"][2]))
        plan = self.retry_plan(self.SHORT_OF_IT)
        self.assertEqual((plan["n_questions"], plan["mix"]), (C.QUIZ_KINDS["retry"][0], {"targeted": 4}))
        self.assertIn("No retry of this size can complete it today: offer it as practice before the next review, "
                      "and say so.", plan["notes"])

    def test_without_the_record_the_retry_still_follows_the_window(self):
        plan = self.retry_plan(self.ONE_TRANSFER, home=None)
        self.assertEqual(plan["mix"], {"targeted": 3, "transfer": 1})
        self.assertNotIn("recent_transfer", plan)
        self.assertTrue(any(note.startswith("1 of the 4 are transfer questions in a setting different from the "
                                            "one missed: that is") for note in plan["notes"]), plan["notes"])

    # The owner removed the daily limit on quizzes. This test used to assert that the brief
    # said a second retry would be refused; now nothing is refused, and two misses in a row
    # on one day bring advice instead (the tests below).
    def test_a_retry_taken_today_brings_no_refusal(self):
        self.set_row(TARGET, recent=[{"date": TODAY.isoformat(), "kind": "retry", "percent": 50}] + RECENT)
        plan = self.build("retry")["plan"]
        self.assertFalse(any("refuse" in note for note in plan["notes"]), plan["notes"])
        self.assertNotIn("missed_twice_today", plan, "one miss today, the other on an earlier day")

    def test_two_misses_today_bring_advice_not_a_lock(self):
        today = TODAY.isoformat()
        self.set_row(TARGET, recent=[{"date": today, "kind": "retry", "percent": 50},
                                     {"date": today, "kind": "standard", "percent": 60}] + RECENT[:1])
        for purpose in ("retry", "review", "quiz", "lesson", "explain"):
            plan = self.build(purpose)["plan"]
            self.assertIs(plan.get("missed_twice_today"), True, purpose)
            self.assertIn(brief.MISSED_TWICE_NOTE, plan["notes"], purpose)
        for words in ("different angle", "a break", "something else", "Leave the choice to the learner"):
            self.assertIn(words, brief.MISSED_TWICE_NOTE)

    def test_no_advice_unless_both_misses_were_today(self):
        today, yesterday = TODAY.isoformat(), days_from_today(-1)
        for recent in ([{"date": today, "kind": "retry", "percent": 100},
                        {"date": today, "kind": "standard", "percent": 60}],       # a pass in between
                       [{"date": today, "kind": "retry", "percent": 50},
                        {"date": yesterday, "kind": "standard", "percent": 60}],   # one yesterday
                       [{"date": today, "kind": "mixed", "percent": 67, "passed": True},
                        {"date": today, "kind": "standard", "percent": 60}],       # a share passed with a slip
                       [{"date": today, "kind": "milestone", "percent": 50},
                        {"date": today, "kind": "standard", "percent": 60}],       # a look back, not a test
                       [{"date": today, "kind": "standard", "percent": 60}]):
            self.set_row(TARGET, recent=recent)
            plan = self.build("retry")["plan"]
            self.assertNotIn("missed_twice_today", plan, recent)
            self.assertNotIn(brief.MISSED_TWICE_NOTE, plan["notes"], recent)
        self.set_row(TARGET, recent=[{"date": today, "kind": "mixed", "percent": 67, "passed": False},
                                     {"date": today, "kind": "standard", "percent": 60}])
        self.assertIs(self.build("review")["plan"].get("missed_twice_today"), True)

    def test_retry_on_a_completed_concept_says_none_is_needed(self):
        self.set_row(TARGET, mastery=0.9, streak=1)
        notes = self.build("retry")["plan"]["notes"]
        self.assertTrue(any(note.startswith("Already completed") for note in notes))

    def test_retry_with_nothing_to_target_says_so(self):
        notes = self.build("retry", cid="trig_002")["plan"]["notes"]
        self.assertIn("No mistakes on record to target. Use a review instead.", notes)

    def test_retry_after_a_check_an_answer_short_is_not_sent_to_a_review(self):
        # NEW-1 (end review of 1.15): the quiz reply offers this retry ("a short retry settles
        # it"), so the brief for it must not answer "Use a review instead".
        self.set_row("alg_003", mastery=C.MIN_EVIDENCE_CAP, attempts=1, window=[1] * 5, mistakes=[],
                     last_attempt=TODAY.isoformat(), checked_on=TODAY.isoformat(),
                     recent=[{"date": TODAY.isoformat(), "kind": "check", "percent": 100, "passed": True}])
        row = store.row(self.state, "alg_003")
        self.assertTrue(session.check_short(row))
        self.assertTrue(session.retry_available(self.state, self.cur, "alg_003", TODAY))
        plan = self.build("retry", cid="alg_003")["plan"]
        notes = " ".join(plan["notes"])
        self.assertNotIn("Use a review instead", notes)
        self.assertIn("Its check was passed and is an answer short of complete, so there is no mistake to "
                      "target: write new questions on this concept's objectives.", plan["notes"])
        self.assertEqual(plan["mix"], {"targeted": brief.RETRY_TARGET})

    def test_testout_plan(self):
        # alg_007 and alg_008 are not held yet: a trigonometry test-out is no evidence for them
        notes = self.build("testout", cid=NEXT)["plan"]["notes"]
        self.assertTrue(notes[0].startswith("quiz new refuses this test-out (E_TESTOUT_TOO_FAR)"), notes)
        self.assertIn("quiz new alg_012 --kind testout", notes[0])
        self.assertNotIn("A pass (80% or more) also marks", " ".join(notes))
        # once algebra is held, the test-out is planned
        for cid in ("alg_007", "alg_008"):
            self.set_row(cid, mastery=0.9)
        plan = self.build("testout", cid=NEXT)["plan"]
        self.assertEqual((plan["kind"], plan["n_questions"]), ("testout", C.QUIZ_KINDS["testout"][0]))
        self.assertEqual(plan["mix"], {"at_level": 4, "above": 3, "below": 1, "transfer": 2})
        self.assertEqual(plan["difficulty"], [2, 3], "a test-out is never pitched at beginner level")
        # trig_001 is the one prerequisite never started and not placed
        self.assertIn("A pass (80% or more) also marks 1 unstarted prerequisite as placed, unverified.",
                      plan["notes"])

    def test_testout_on_an_attempted_concept_is_flagged(self):
        self.assertTrue(self.build("testout")["plan"]["notes"][0].startswith("Already quizzed"))

    def test_review_of_a_never_quizzed_concept_is_flagged(self):
        for purpose in ("review", "retry"):
            notes = self.build(purpose, cid="alg_006")["plan"]["notes"]
            # placed: `quiz new` names the check too, and a standard quiz would be ten questions
            self.assertEqual(notes[0], "Never quizzed: quiz new refuses kind %s here. Use a check (6 questions)."
                             % purpose)
        store.set_row(self.state, "alg_006", dict(store.row(self.state, "alg_006"), seeded=False, mastery=0.0))
        self.assertEqual(self.build("review", cid="alg_006")["plan"]["notes"][0],
                         "Never quizzed: quiz new refuses kind review here. Use a standard quiz.")

    def test_difficulty_follows_the_mastery_band(self):
        cases = [(0.0, "low", [1, 2]), (0.29, "low", [1, 2]), (0.3, "mid", [2, 3]),
                 (0.6, "mid", [2, 3]), (0.61, "high", [3, 5]), (0.95, "high", [3, 5])]
        depth = {"low": "fundamentals", "mid": "standard", "high": "advanced"}
        for mastery_value, band, difficulty in cases:
            with self.subTest(mastery=mastery_value):
                self.state["concepts"][TARGET]["mastery"] = mastery_value
                quiz = self.build("quiz")
                self.assertEqual(quiz["learner"]["band"], band)
                self.assertEqual(quiz["plan"]["difficulty"], difficulty)
                self.assertEqual(self.build("lesson")["plan"]["depth"], depth[band])

    def test_quiz_mixes_add_up_to_the_target_length_of_their_kind(self):
        self.assertEqual(set(brief.QUIZ_MIX), set(C.QUIZ_KINDS) - {"placement", "mixed", "milestone"})
        for kind, mix in brief.QUIZ_MIX.items():
            self.assertEqual(sum(mix.values()), C.QUIZ_KINDS[kind][0], kind)
        self.assertEqual(set(brief.QUIZ_KIND_FOR.values()), set(brief.QUIZ_MIX))
        self.assertEqual(set(brief.QUIZ_KIND_FOR), set(brief.PURPOSES) - set(brief.LESSON_PURPOSES))
        self.assertLessEqual(brief.QUIZ_MIX["check"]["transfer"], C.CHECK_TRANSFER_MAX)
        self.assertNotIn("above", brief.QUIZ_MIX["check"])

    def test_locked_concept_names_what_blocks_it(self):
        got = self.build("lesson", cid="alg_009")      # needs alg_008 (0.25)
        self.assertEqual(got["learner"]["status"], "locked")
        self.assertEqual(got["learner"]["blocked_by"], ["Completing the Square"])
        self.assertTrue(got["plan"]["notes"][0].startswith("Locked:"))
        testout = self.build("testout", cid="alg_009")
        self.assertFalse(any(note.startswith("Locked:") for note in testout["plan"]["notes"]))


class PlacedLearnerTests(HomeCase):
    """Warm starts, capstones and checks, for a learner placed at rung 3 (alg_001..alg_006)."""

    def setUp(self):
        super().setUp()
        self.state = self.new_state(placed=False)
        answers = [{"concept_id": p["id"], "correct": p["id"] in ("alg_002", "alg_004", "alg_006")}
                   for p in placement.probes(self.cur)]
        placement.apply_result(self.home, self.state, self.cur, answers, NOW)

    def build(self, cid, purpose, **kwargs):
        return brief.build(self.state, self.cur, cid, purpose, TODAY, home=self.home, **kwargs)

    def test_a_first_lesson_past_the_placement_starts_one_band_up(self):
        got = self.build("alg_011", "lesson")       # rests only on alg_006, placed
        self.assertEqual((got["learner"]["band"], got["learner"]["band_from"]), ("mid", "prerequisites"))
        # one band up from mid would be advanced, but a concept never quizzed stays at standard depth
        self.assertEqual(got["plan"], {
            "warm_start": True, "depth": "standard",
            "check_first": {"id": "alg_006", "title": "Multi-Step Equations"},
            # C086: the note now says the check comes before `lesson start`
            "notes": ["Check Multi-Step Equations first, before lesson start (six questions, no teaching), "
                      "as the plan would; if today's check is already used, give a quick spoken check "
                      "instead. If they skip it, say that the topic stays unchecked and the lesson goes ahead, "
                      "so a gap would show up there."]})
        self.assertEqual(self.build("alg_007", "explain")["plan"]["warm_start"], True)

    def test_the_check_notes_take_their_length_from_the_quiz_kinds(self):
        # C349: "six questions" is the check's length in constants.QUIZ_KINDS, not a second copy.
        self.assertIn("All %s questions" % session.NUMBER_WORDS[C.QUIZ_KINDS["check"][0]],
                      brief.CHECK_BELOW_NOTE)
        with mock.patch.dict(C.QUIZ_KINDS, {"check": (7, 7, 7)}):
            notes = self.build("alg_011", "lesson")["plan"]["notes"]
        self.assertIn("(seven questions, no teaching)", notes[0])

    def test_no_warm_start_when_something_beneath_was_not_placed(self):
        quizzed(self.state, "alg_007", mastery=0.9)
        self.assertNotIn("warm_start", self.build("alg_008", "lesson")["plan"])   # alg_007 was learned here
        fresh = brief.build(self.new_home_state(), self.cur, "alg_002", "lesson", TODAY)
        self.assertNotIn("warm_start", fresh["plan"])

    def test_a_placed_prerequisite_since_quizzed_must_be_completed(self):
        quizzed(self.state, "alg_006", mastery=0.9, seeded=True)
        self.assertTrue(self.build("alg_011", "lesson")["plan"]["warm_start"])
        quizzed(self.state, "alg_006", mastery=0.5, seeded=True)
        self.assertNotIn("warm_start", self.build("alg_011", "lesson")["plan"])

    def test_a_capstone_lesson_lists_the_modules_of_its_subject(self):
        quizzed(self.state, "alg_009", mastery=0.9)
        quizzed(self.state, "alg_010", mastery=0.9)
        got = self.build("alg_012", "lesson")
        self.assertTrue(got["plan"]["capstone"])
        self.assertEqual(got["plan"]["modules"], ["Numbers and Operations", "Expressions", "Linear Equations",
                                                  "Quadratics", "Functions"])
        self.assertTrue(got["plan"]["notes"][-1].startswith("A synthesis lesson"))

    def test_a_capstone_test_out_samples_the_whole_subject_at_full_length(self):
        plan = self.build("trig_005", "testout")["plan"]
        n = C.QUIZ_KINDS["testout"][2]
        self.assertEqual((plan["kind"], plan["n_questions"]), ("testout", n))
        transfer = brief.QUIZ_MIX["testout"]["transfer"]
        self.assertEqual(plan["mix"], {"across_modules": n - transfer, "transfer": transfer})
        self.assertEqual(plan["modules"], ["Angles", "Identities"])
        # trig_001..004 and alg_007..012 are not started; alg_001..006 are placed already
        credited = placement.subject_credit_ids(self.state, self.cur, "trig_005")
        self.assertEqual(set(credited), ids(1, 4, "trig") | ids(7, 12))
        self.assertIn("A pass (80% or more) marks 10 concepts as placed, unverified: Trigonometry 4, Algebra "
                      "6; the sheet samples Trigonometry only. A topic it would place is left out if its "
                      "question is missed: the plan teaches it.", plan["notes"])

    def test_nothing_left_to_credit_is_not_mentioned(self):
        placement.credit_subject(self.state, self.cur, "alg_012", TODAY)
        notes = self.build("alg_012", "testout")["plan"]["notes"]
        self.assertFalse(any("as placed" in note for note in notes), notes)

    def test_check_brief_is_a_measurement_for_what_comes_next(self):
        got = self.build("alg_006", "check")
        self.assertEqual(got["purpose"], "check")
        self.assertEqual(got["learner"]["unverified"], True)
        self.assertEqual(got["concept"]["objectives"], self.cur.concept("alg_006")["learning_objectives"])
        self.assertEqual(got["concept"]["error_patterns"], self.cur.concept("alg_006")["error_patterns"])
        plan = got["plan"]
        self.assertEqual((plan["kind"], plan["n_questions"]), ("check", C.QUIZ_KINDS["check"][0]))
        self.assertEqual(plan["mix"], {"at_level": 4, "below": 1, "transfer": C.CHECK_TRANSFER_MAX})
        self.assertEqual(plan["difficulty"], [2, 3])
        # the first concept waiting on it, never started: alg_008 comes before alg_011
        self.assertEqual(plan["for"], {"id": "alg_008", "title": "Completing the Square"})
        self.assertEqual(plan["notes"][:2], [
            "A measurement, not a lesson: ask the questions without teaching first; teach afterward "
            "from what they show.",
            "5 of 6 or better keeps it placed; fewer means it is learned properly before "
            "Completing the Square."])

    def test_check_names_the_concept_it_was_offered_for(self):
        plan = self.build("alg_006", "check", for_concept="alg_011")["plan"]
        self.assertEqual(plan["for"], {"id": "alg_011", "title": "Function Notation"})
        self.assertIn("before Function Notation.", plan["notes"][1])

    def test_check_on_a_concept_that_is_not_placed_says_quiz_new_refuses_it(self):
        quizzed(self.state, "alg_007", mastery=0.5)
        notes = self.build("alg_007", "check")["plan"]["notes"]
        self.assertEqual(notes[0], "Not a placed, unquizzed concept: quiz new refuses --kind check here. "
                                   "Use --kind standard.")

    def test_the_check_pass_mark_agrees_with_the_mastery_rule(self):
        # 6/6 and 5/6 hold the concept, 4/6 does not (SPEC-2 3.6)
        self.assertEqual(brief._correct_needed(C.QUIZ_KINDS["check"][0]), 5)

    def new_home_state(self):
        state = copy.deepcopy(self.state)
        state["concepts"] = {}
        return state


class CapsTests(HomeCase):
    """A concept resting on eleven others: every list in the brief stays capped."""

    WIDE = "alg_013"

    @classmethod
    def setUpClass(cls):
        files = small_files()
        files[0]["modules"][4]["concepts"].append(
            concept(cls.WIDE, "Everything At Once", sorted(ids(1, 11))))
        cls.folder = tempfile.mkdtemp(prefix="etta-wide-cur-")
        cls.wide = write_curriculum(cls.folder, files)

    @classmethod
    def tearDownClass(cls):
        import shutil
        shutil.rmtree(cls.folder, True)

    def test_blocked_by_and_prerequisites_are_capped(self):
        state = self.new_state()
        got = brief.build(state, self.wide, self.WIDE, "lesson", TODAY)
        self.assertEqual(len(got["learner"]["blocked_by"]), brief.SHAKY_SHOWN)
        self.assertEqual(got["learner"]["blocked_more"], 11 - brief.SHAKY_SHOWN)
        self.assertEqual(len(got["concept"]["prerequisites"]), brief.PREREQS_SHOWN)
        self.assertEqual(got["concept"]["n_prerequisites"], 11)
        self.assertNotIn("shaky_prerequisites", got, "never-started ones are named under blocked_by")

    def test_shaky_prerequisites_are_capped(self):
        state = self.new_state()
        for cid in sorted(ids(1, 11)):
            quizzed(state, cid, mastery=0.5)
        got = brief.build(state, self.wide, self.WIDE, "lesson", TODAY)
        self.assertEqual(len(got["shaky_prerequisites"]), brief.SHAKY_SHOWN)
        self.assertEqual(got["shaky_more"], 11 - brief.SHAKY_SHOWN)
        self.assertEqual(got["shaky_prerequisites"][0], {"id": "alg_001", "title": "Real Numbers",
                                                         "reason": "mastery 0.50"})


class FreshLearnerTests(HomeCase):
    def test_empty_sections_are_left_out(self):
        state = self.new_state()
        got = brief.build(state, self.cur, "alg_001", "lesson", TODAY, home=self.home)
        self.assertEqual(sorted(got), ["concept", "learner", "plan", "purpose"])
        self.assertEqual(got["learner"], {"status": "available", "mastery": 0.0, "band": "low", "attempts": 0})
        self.assertEqual(got["plan"], {"depth": "fundamentals"})
        self.assertNotIn("prerequisites", got["concept"])
        assert_nothing_empty(self, got)

    def test_no_placement_in_the_profile_after_a_skip(self):
        state = self.new_state(placed=False)
        placement.skip(self.home, state, self.cur, NOW)
        self.assertNotIn("profile", brief.build(state, self.cur, "alg_001", "lesson", TODAY))

    def test_placed_concept_is_marked_unverified(self):
        state = self.new_state()
        seeded(state, "alg_001")
        learner = brief.build(state, self.cur, "alg_001", "quiz", TODAY)["learner"]
        # a placed concept never comes due, so no review date is shown; never quizzed, its band
        # comes from what it rests on (nothing, here), not from the placed mastery
        self.assertEqual(learner, {"status": "completed", "unverified": True,
                                   "mastery": round(C.SEED_MASTERY, 2), "band": "low", "attempts": 0})

    def test_unstarted_prerequisite_is_reported_for_a_testout(self):
        state = self.new_state()
        got = brief.build(state, self.cur, "alg_002", "testout", TODAY)
        self.assertEqual(got["learner"]["blocked_by"], ["Real Numbers"])
        self.assertIn("A pass (80% or more) also marks 1 unstarted prerequisite as placed, unverified.",
                      got["plan"]["notes"])

    def test_every_concept_and_purpose_gives_a_small_brief(self):
        state = self.new_state()
        for cid in self.cur.ids():
            for purpose in brief.PURPOSES:
                size = len(compact(brief.build(state, self.cur, cid, purpose, TODAY)))
                self.assertLess(size, 2 * 1024, "%s %s is %d bytes" % (cid, purpose, size))

    def test_unknown_purpose(self):
        state = self.new_state()
        with self.assertRaises(EttaError) as caught:
            brief.build(state, self.cur, "alg_001", "homework", TODAY)
        self.assertEqual(caught.exception.code, "E_BAD_PURPOSE")
        self.assertIn("check", caught.exception.fix)

    def test_unknown_concept(self):
        state = self.new_state()
        with self.assertRaises(EttaError) as caught:
            brief.build(state, self.cur, "alg_999", "lesson", TODAY)
        self.assertEqual(caught.exception.code, "E_UNKNOWN_CONCEPT")

    def test_a_held_prerequisite_whose_review_is_not_due_is_not_shaky(self):
        state = self.new_state()
        # quizzed 30 days ago, next review not yet due: decay counts only once a review is overdue
        quizzed(state, "alg_001", mastery=0.82, last_days_ago=30, due_in=10)
        got = brief.build(state, self.cur, "alg_002", "lesson", TODAY)
        self.assertNotIn("shaky_prerequisites", got)
        self.assertEqual(got["learner"]["status"], "available")

    def test_a_retired_engine_profile_setting_changes_nothing(self):
        state = self.new_state(settings={"engine_profile": "exact"})
        quizzed(state, "alg_001", mastery=0.82, last_days_ago=30, due_in=10)
        self.assertEqual(brief.build(state, self.cur, "alg_002", "lesson", TODAY)["learner"]["status"], "available")

    def test_a_state_written_before_part_two_still_builds(self):
        state = self.new_state()
        quizzed(state, "alg_001", mastery=0.5, last_quiz="q-20261220-090000-alg_001")
        state["concepts"]["alg_001"].pop("recent", None)
        state.pop("badges", None)
        got = brief.build(state, self.cur, "alg_001", "retry", TODAY, home=self.home)
        self.assertEqual(got["plan"]["mix"], {"targeted": 4})
        self.assertNotIn("recent", got["learner"])


class ShippedCurriculumTests(HomeCase):
    """Briefs on the shipped curriculum stay small (properties only: the content changes)."""

    def setUp(self):
        super().setUp()
        self.cur = real()

    def test_every_fresh_brief_is_small(self):
        state = self.new_state()
        largest = (0, None)
        for cid in self.cur.ids():
            for purpose in ("lesson", "testout", "check"):
                size = len(compact(brief.build(state, self.cur, cid, purpose, TODAY)))
                largest = max(largest, (size, cid + " " + purpose))
        self.assertLess(largest[0], 3 * 1024, "largest fresh brief: %s, %d bytes" % (largest[1], largest[0]))

    def test_capstone_briefs_list_their_modules(self):
        state = self.new_state()
        for entry in self.cur.domains():
            capstone = self.cur.capstone(entry["domain"])
            if not capstone:
                continue
            with self.subTest(subject=entry["domain"]):
                plan = brief.build(state, self.cur, capstone, "testout", TODAY)["plan"]
                self.assertEqual(plan["n_questions"], C.QUIZ_KINDS["testout"][2])
                self.assertTrue(plan["modules"])
                titles = [module["title"] for module in entry["modules"]]
                self.assertTrue(set(plan["modules"]) <= set(titles))
                lesson = brief.build(state, self.cur, capstone, "lesson", TODAY)["plan"]
                left = placement.subject_left_out(self.cur, capstone, {})
                if left["ids"]:
                    # a module resting on a later subject is not credited, so the test-out leaves it out
                    self.assertTrue(set(plan["modules"]) < set(lesson["modules"]))
                    self.assertEqual(plan["leave_out"],
                                     [t for i, t in zip(left["ids"], left["titles"]) if i != capstone])
                else:
                    self.assertEqual(lesson["modules"], plan["modules"])
                    self.assertNotIn("leave_out", plan)

    def test_worst_case_brief_stays_bounded(self):
        # every stored text at its maximum length, on the wordiest concept in the curriculum
        state = self.new_state(learner={"goal": "g" * 200, "target": "astrophysics",
                                        "interests": ["i" * 40] * 5})
        wordiest = max(self.cur.ids(), key=lambda cid: len(compact(self.cur.concept(cid))))
        longest = {"date": "2026-12-20", "q": "q" * 300, "a": "a" * 160, "correct": "c" * 160,
                   "pattern": "p" * C.ERROR_PATTERN_MAX_CHARS, "note": "n" * 200}
        recent = [{"date": "2026-12-20", "kind": "standard", "percent": 30}] * 10
        quizzed(state, wordiest, mastery=0.2, attempts=5, streak=0, recent=recent,
                completed_on="2026-12-01",
                mistakes=[dict(longest, pattern="p%d" % n + "p" * 118) for n in range(C.MISTAKES_KEPT)])
        for pid in self.cur.prereqs(wordiest):
            quizzed(state, pid, mastery=0.5, mistakes=[dict(longest)] * C.MISTAKES_KEPT)
        for n in range(C.NOTES_KEPT):
            text = "%d " % n
            lessons.add_note(self.home, state, text + "x" * (C.NOTE_MAX_CHARS - len(text)), NOW)
        for n in range(C.PREFERENCES_KEPT):
            text = "%d " % n
            lessons.add_note(self.home, state, text + "p" * (C.PREFERENCE_MAX_CHARS - len(text)), NOW,
                             preference=True)
        size = max(len(compact(brief.build(state, self.cur, wordiest, purpose, TODAY)))
                   for purpose in brief.PURPOSES)
        # Every note at 400 characters and every preference at 240 is far beyond a real learner's
        # record; the six-kilobyte limit in test_cli covers ordinary briefs. This bound only
        # catches a section that grows without limit.
        self.assertLess(size, 12 * 1024, "worst-case brief is %d bytes" % size)
        self.assertGreater(size, 4 * 1024, "the fixture should really be a large brief")


class LearnerSectionTests(LearnerWithHistory):
    """The learner's record as the brief shows it: days, quiz ids, the last test-out, preferences."""

    def test_recent_quizzes_carry_their_quiz_ids_and_passes(self):
        recent = [{"date": "2026-12-19", "kind": "review", "percent": 40, "passed": False,
                   "quiz_id": QUIZ_ID}]
        self.set_row(TARGET, recent=recent)
        self.assertEqual(self.build("quiz")["learner"]["recent"],
                         [{"date": "2026-12-19", "day": "Saturday, December 19", "kind": "review", "percent": 40,
                           "passed": False, "quiz_id": QUIZ_ID,
                           # Given the percent alone, a tutor told the learner "5 of 5" of a ten-question quiz.
                           "score": "2 of 5"}])

    def test_a_sheet_gives_this_concepts_share_and_a_lost_record_gives_no_score(self):
        # The score of the whole sheet covers its other concepts too.
        sheet = "q-20261220-100000-mixed"
        store.save_quiz_record(self.home, quiz_record(
            sheet, None, "mixed", "2026-12-20", ["correct", "incorrect"], concepts=[TARGET, "alg_007"]))
        self.set_row(TARGET, recent=[
            {"date": "2026-12-20", "kind": "mixed", "percent": 100, "passed": True, "quiz_id": quiz_id}
            for quiz_id in (sheet, "q-20261218-100000-alg_008")])
        self.assertEqual([quiz.get("score") for quiz in self.build("review")["learner"]["recent"]], ["1 of 1", None])

    def test_an_older_blank_still_reads_as_a_mistake_to_cover(self):
        mistakes = copy.deepcopy(MISTAKES)
        mistakes[3] = {"date": "2026-12-15", "q": "Find the vertex of y = x^2 + 4x + 1.", "a": "(blank)",
                       "correct": "(-2, -3)"}
        self.set_row(TARGET, mastery=0.6, streak=0, mistakes=mistakes)
        got = self.build("review")
        self.assertTrue(got["plan"]["refresh"])
        self.assertEqual(len(got["mistakes"]), 4)
        self.assertEqual(got["mistakes"][3], {"date": "2026-12-15", "day": "Tuesday, December 15",
                                              "q": "Find the vertex of y = x^2 + 4x + 1.", "a": "(blank)",
                                              "correct": "(-2, -3)"})

    def test_preferences_reach_every_brief(self):
        for purpose in brief.PURPOSES:
            self.assertNotIn("preferences", self.build(purpose)["profile"], purpose)
        lessons.add_note(self.home, self.state, "Short messages, one idea at a time.", NOW, preference=True)
        for purpose in brief.PURPOSES:
            self.assertEqual(self.build(purpose)["profile"]["preferences"], ["Short messages, one idea at a time."],
                             purpose)

    def test_a_review_carries_the_outlook_the_record_would_give(self):
        row = store.row(self.state, TARGET)
        want = mastery.outlook(row["window"], False)
        self.assertTrue(want)
        want = brief._without_empty(want)       # the brief drops empty fields, as everywhere
        for purpose in ("review", "retry"):
            self.assertEqual(self.build(purpose)["plan"]["outlook"], want, purpose)
        self.assertNotIn("outlook", self.build("quiz")["plan"])
        self.set_row(TARGET, mastery=0.9, streak=1)       # completed: nothing left to forecast
        self.assertNotIn("outlook", self.build("review")["plan"])


class RecentTransferTests(LearnerWithHistory):
    LONG = "A cyclist " + "rides further and further along a winding road " * 5 + "- how far?"

    def test_recent_transfer_prompts_are_listed_newest_first_and_cut(self):
        older = "q-20261210-090000-alg_008"
        record = quiz_record(older, TARGET, "standard", "2026-12-10", ["correct"] * 4, transfer=(1,))
        record["questions"][1]["prompt"] = self.LONG
        store.save_quiz_record(self.home, record)
        self.set_row(TARGET, quiz_ids=[QUIZ_ID, older])
        for purpose in ("quiz", "review", "retry"):
            listed = self.build(purpose)["plan"]["recent_transfer"]
            self.assertEqual(listed[0], "question 5", purpose)      # the newer quiz first
            self.assertEqual(len(listed[1]), brief.RECENT_TRANSFER_CHARS)
            self.assertTrue(listed[1].startswith("A cyclist rides further") and listed[1].endswith("\u2026"))
        for purpose in ("lesson", "testout", "check"):
            self.assertNotIn("recent_transfer", self.build(purpose)["plan"])

    def test_the_tenth_quiz_opened_in_one_second_is_newer_than_the_ninth(self):
        # C419, after its review: as text "...-10" sorts before "...-9" (store.quiz_id_order).
        ninth, tenth = QUIZ_ID + "-9", QUIZ_ID + "-10"
        for quiz_id, prompt in ((ninth, "the ninth"), (tenth, "the tenth")):
            record = quiz_record(quiz_id, TARGET, "standard", "2026-12-15", ["correct"] * 4, transfer=(1,))
            record["questions"][1]["prompt"] = prompt
            store.save_quiz_record(self.home, record)
        self.set_row(TARGET, quiz_ids=[tenth, ninth])
        self.assertEqual(self.build("quiz")["plan"]["recent_transfer"], ["the tenth", "the ninth"])

    def test_a_failed_test_out_counts_and_a_missing_record_is_skipped(self):
        testout = "q-20261220-090000-alg_008"
        store.save_quiz_record(self.home, quiz_record(testout, TARGET, "testout", "2026-12-20",
                                                      ["incorrect"] * 3, transfer=(2,)))
        self.set_row(TARGET, quiz_ids=["q-20261201-090000-alg_008", QUIZ_ID], last_testout=testout)
        self.assertEqual(self.build("quiz")["plan"]["recent_transfer"], ["question 3", "question 5"])

    def test_no_recent_transfer_is_left_out(self):
        self.assertNotIn("recent_transfer", self.build("quiz", cid="alg_011")["plan"])
        self.assertNotIn("recent_transfer", self.build("quiz", home=None)["plan"])


class BandDownTests(LearnerWithHistory):
    def test_a_review_after_a_miss_is_pitched_one_band_lower(self):
        # high band: [3, 5] after a pass, one band down after a 40% quiz
        self.set_row(TARGET, mastery=0.65, streak=0)
        plan = self.build("review")["plan"]
        self.assertEqual(plan["difficulty"], [2, 3])
        self.assertIn(brief.BAND_DOWN_NOTE, plan["notes"])
        self.assertEqual(plan["notes"][0], "The last quiz was not a pass: briefly re-teach from the listed "
                                           "mistakes, then quiz.")
        self.set_row(TARGET, streak=1, recent=[{"date": "2026-12-20", "kind": "review", "percent": 100}] + RECENT)
        plan = self.build("review")["plan"]
        self.assertEqual(plan["difficulty"], [3, 5])
        self.assertNotIn(brief.BAND_DOWN_NOTE, plan["notes"])

    def test_a_concept_that_has_proved_hard_is_pitched_lower_too(self):
        self.set_row(TARGET, mastery=0.65, streak=1, ease=1.9,
                     recent=[{"date": "2026-12-20", "kind": "review", "percent": 100}])
        self.assertEqual(self.build("review")["plan"]["difficulty"], [2, 3])
        self.assertEqual(self.build("retry")["plan"]["difficulty"], [2, 3])
        self.assertEqual(self.build("quiz")["plan"]["difficulty"], [3, 5], "a standard quiz is not stepped down")


class StartingBandTests(HomeCase):
    """A concept never quizzed takes its band from what it rests on, or from a near-miss test-out."""

    def setUp(self):
        super().setUp()
        self.state = self.new_state()

    def build(self, cid, purpose):
        return brief.build(self.state, self.cur, cid, purpose, TODAY, home=self.home)

    def failed_testout(self, cid, right, total=8):
        quiz_id = "q-20261220-090000-" + cid
        verdicts = ["correct"] * right + ["incorrect"] * (total - right)
        store.save_quiz_record(self.home, quiz_record(quiz_id, cid, "testout", "2026-12-20", verdicts))
        row = store.row(self.state, cid)
        row.update(last_testout=quiz_id, testouts={"date": "2026-12-20", "n": 1})
        store.set_row(self.state, cid, row)
        return quiz_id

    def test_a_near_miss_test_out_starts_warm(self):
        self.failed_testout("alg_002", 6)       # 6 of 8: failed, but close
        lesson = self.build("alg_002", "lesson")
        self.assertEqual((lesson["learner"]["band"], lesson["learner"]["band_from"]), ("mid", "test-out"))
        self.assertEqual((lesson["plan"]["warm_start"], lesson["plan"]["depth"]), (True, "standard"))
        quiz = self.build("alg_002", "quiz")["plan"]
        self.assertEqual((quiz["warm_start"], quiz["difficulty"]), (True, [2, 3]))
        self.assertIn(brief.WARM_START_QUIZ_NOTE, quiz["notes"])

    def test_a_far_miss_with_a_prerequisite_not_held_starts_low(self):
        self.failed_testout("alg_002", 3)       # alg_001 is not held either
        lesson = self.build("alg_002", "lesson")
        self.assertNotIn("warm_start", lesson["plan"])
        self.assertEqual((lesson["learner"]["band"], lesson["plan"]["depth"]), ("low", "fundamentals"))
        self.assertNotIn("band_from", lesson["learner"])
        quiz = self.build("alg_002", "quiz")["plan"]
        self.assertNotIn("warm_start", quiz)
        self.assertEqual(quiz["difficulty"], [1, 2])

    def test_prerequisites_completed_by_quiz_start_at_the_middle_band(self):
        quizzed(self.state, "alg_006", mastery=1.0)
        quizzed(self.state, "alg_007", mastery=0.925)
        lesson = self.build("alg_008", "lesson")
        self.assertEqual((lesson["learner"]["band"], lesson["learner"]["band_from"]), ("mid", "prerequisites"))
        self.assertEqual(lesson["plan"]["depth"], "standard")
        self.assertNotIn("warm_start", lesson["plan"], "learned here, not placed past")
        quiz = self.build("alg_008", "quiz")["plan"]
        self.assertEqual(quiz["difficulty"], [2, 3])
        self.assertNotIn("warm_start", quiz)

    def test_a_prerequisite_below_the_completion_line_starts_low(self):
        quizzed(self.state, "alg_006", mastery=1.0)
        quizzed(self.state, "alg_007", mastery=0.75)
        got = self.build("alg_008", "lesson")
        self.assertEqual((got["learner"]["band"], got["plan"]["depth"]), ("low", "fundamentals"))
        self.assertEqual(self.build("alg_008", "quiz")["plan"]["difficulty"], [1, 2])

    def test_placed_prerequisites_still_start_warm_at_standard_depth(self):
        seeded(self.state, "alg_006")
        lesson = self.build("alg_011", "lesson")["plan"]
        self.assertEqual((lesson["warm_start"], lesson["depth"]), (True, "standard"))
        quiz = self.build("alg_011", "quiz")["plan"]
        self.assertEqual((quiz["warm_start"], quiz["difficulty"]), (True, [2, 3]))

    def test_the_first_concept_of_algebra_stays_low(self):
        got = self.build("alg_001", "lesson")
        self.assertEqual((got["learner"]["band"], got["plan"]["depth"]), ("low", "fundamentals"))
        self.assertEqual(self.build("alg_001", "quiz")["plan"]["difficulty"], [1, 2])

    def test_never_a_warm_start_after_a_failed_check(self):
        seeded(self.state, "alg_005")
        seeded(self.state, "alg_006")
        self.failed_testout("alg_006", 7)       # even with a near miss on record
        quizzed(self.state, "alg_006", mastery=0.4, attempts=1, seeded=True, window=[1, 1, 0, 0, 0, 3],
                recent=[{"date": TODAY.isoformat(), "kind": "check", "percent": 50}])
        row = store.row(self.state, "alg_006")
        self.assertTrue(session.failed_check(row))
        self.assertFalse(brief._warm_start(self.state, self.cur, "alg_006", row, self.home))
        got = self.build("alg_006", "lesson")
        self.assertNotIn("warm_start", got["plan"])
        self.assertTrue(got["plan"]["after_check"])
        self.assertNotIn("band_from", got["learner"])

    def test_the_lesson_after_a_failed_check_is_told_one_thing(self):
        # NEW-2 (end review of 1.15): the note said "at standard depth" beside a plan whose
        # depth was fundamentals, and a second note asked for "a review quiz" where the quiz
        # that follows this first lesson is the standard one.
        seeded(self.state, "alg_005")
        quizzed(self.state, "alg_006", mastery=0.0, attempts=1, seeded=True, window=[0] * 6,
                recent=[{"date": TODAY.isoformat(), "kind": "check", "percent": 0, "passed": False}])
        plan = self.build("alg_006", "lesson")["plan"]
        self.assertEqual((plan["after_check"], plan["relearn"], plan["depth"]), (True, True, "fundamentals"))
        self.assertEqual(plan["notes"][:1],
                         ["Placed, but its check showed it was never learned: teach it as a first lesson, "
                          "starting from the mistakes the check recorded, at this plan's depth; then a quiz."])
        text = " ".join(plan["notes"])
        self.assertNotIn("standard depth", text)
        self.assertNotIn("review quiz", text)
        self.assertEqual(self.build("alg_006", "quiz")["plan"]["kind"], "standard")


class CheckFirstTests(PlacedLearnerTests):
    def test_a_lesson_resting_on_an_unchecked_placement_names_the_check(self):
        plan = self.build("alg_011", "lesson")["plan"]
        self.assertEqual(plan["check_first"], {"id": "alg_006", "title": "Multi-Step Equations"})
        # A learner who skipped the check was not told what that does: it is said where the check is named.
        self.assertIn("If they skip it, say that the topic stays unchecked and the lesson goes ahead, so a gap "
                      "would show up there.", " ".join(plan["notes"]))
        self.assertNotIn("check_first", self.build("alg_011", "explain")["plan"])

    def test_no_check_first_once_a_prerequisite_was_checked(self):
        seeded(self.state, "alg_007")               # placed and unchecked, but one check a lesson
        self.assertIn("check_first", self.build("alg_008", "lesson")["plan"])
        for day in (0, -1):
            quizzed(self.state, "alg_006", mastery=0.9, seeded=True, checked_on=days_from_today(day))
            self.assertNotIn("check_first", self.build("alg_008", "lesson")["plan"])

    def test_no_check_first_once_the_lesson_has_begun(self):
        row = store.row(self.state, "alg_011")
        row["lesson_started"] = TODAY.isoformat()
        store.set_row(self.state, "alg_011", row)
        self.assertNotIn("check_first", self.build("alg_011", "lesson")["plan"])

    def test_a_check_with_a_shaky_prerequisite_keeps_to_the_placed_concept(self):
        got = self.build("alg_006", "check")
        self.assertEqual(got["shaky_prerequisites"],
                         [{"id": "alg_005", "title": "One-Step Equations", "reason": "unverified placement"}])
        notes = got["plan"]["notes"]
        self.assertIn(brief.CHECK_BELOW_NOTE, notes)
        self.assertFalse(any("Aim the" in note or "at the shaky prerequisites" in note for note in notes), notes)

    def test_a_check_says_how_the_concept_was_placed(self):
        self.assertEqual(self.build("alg_006", "check")["learner"]["placed_by"], "placement")
        quiz_id = "q-20261204-090000-trig_005"
        store.save_quiz_record(self.home, dict(quiz_record(quiz_id, "trig_005", "testout", "2026-12-04",
                                                           ["correct"] * 10), title="Trigonometry Capstone"))
        row = store.row(self.state, "alg_006")
        row["seeded_by"] = quiz_id
        store.set_row(self.state, "alg_006", row)
        self.assertEqual(self.build("alg_006", "check")["learner"]["placed_by"],
                         "the Trigonometry Capstone test-out on December 4")
        # C440: a title that begins with "The" is not given a second article ("the The Unit
        # Circle test-out").
        store.save_quiz_record(self.home, dict(quiz_record(quiz_id, "trig_005", "testout", "2026-12-04",
                                                           ["correct"] * 10), title="The Unit Circle"))
        self.assertEqual(self.build("alg_006", "check")["learner"]["placed_by"],
                         "the Unit Circle test-out on December 4")
        row.pop("seeded_by")
        store.set_row(self.state, "alg_006", row)
        self.assertEqual(self.build("alg_006", "check")["learner"]["placed_by"], "placement or a test-out")
        self.assertNotIn("placed_by", self.build("alg_006", "quiz")["learner"])

    def test_the_plan_a_request_and_the_brief_ask_for_the_same_check(self):
        # C028: which check comes before a lesson was worked out three times (the plan, a
        # request's standing, the brief). All ask session.check_before: the same check while
        # none was taken, and none at all once one prerequisite was checked.
        seeded(self.state, "alg_007")
        asked = {"id": "alg_008", "kind": "lesson"}

        def accounts():
            queue = session.build(self.state, self.cur, TODAY)["queue"]
            planned = [item["id"] for item in queue if item["kind"] == "check" and item.get("for") == "alg_008"]
            standing, ids = session.request_standing(self.state, self.cur, asked, TODAY)
            first = self.build("alg_008", "lesson")["plan"].get("check_first", {}).get("id")
            return planned, (standing, ids), first

        self.assertEqual(session.check_before(self.state, self.cur, "alg_008", TODAY), ["alg_006", "alg_007"])
        self.assertEqual(accounts(), (["alg_006"], ("waiting for its check", ["alg_006", "alg_007"]), "alg_006"))
        # The one function decides for all three: a copy of the rule would not follow it.
        with mock.patch.object(session._View, "check_before", return_value=["alg_007"]):
            self.assertEqual(accounts(), (["alg_007"], ("waiting for its check", ["alg_007"]), "alg_007"))
        quizzed(self.state, "alg_006", mastery=0.9, seeded=True, checked_on=TODAY.isoformat())
        self.assertEqual(session.check_before(self.state, self.cur, "alg_008", TODAY), [])
        self.assertEqual(accounts(), ([], ("open", []), None))


class ThePlanAndTheBriefAgreeTests(LearnerWithHistory):
    """C028: the brief stated three of session's rules a second time (is a prerequisite held,
    did the last quiz pass, which check comes first), and the copies could part from the
    plan's. Each is one function of the stored row now, which both ask."""

    def planned_as_refresh(self, cid):
        """Whether the plan's review of the concept is a refresh, for each time it is planned."""
        queue = session.build(self.state, self.cur, TODAY)["queue"]
        return [item["refresh"] for item in queue if item["id"] == cid and item["kind"] == "review"]

    def test_a_prerequisite_at_the_gate_once_rounded_is_held_by_both(self):
        # The plan compared the mastery rounded to four places with the gate; the brief
        # compared the stored number, so 0.79996 unlocked the next concept and was still
        # listed as shaky "mastery 0.79".
        for stored, held in ((0.79996, True), (C.GATE, True), (0.79994, False)):
            with self.subTest(stored=stored):
                quizzed(self.state, "trig_002", mastery=stored, due_in=5)
                row = store.row(self.state, "trig_002")
                self.assertIs(session.held(self.state, self.cur, "trig_002", TODAY), held)
                self.assertEqual(session.why_not_held(row, TODAY), None if held else session.UNDER_GATE)
                blocked = session.status(self.state, self.cur, NEXT, TODAY)["blocked_by"]
                self.assertEqual("trig_002" in blocked, not held)
                got = self.build("lesson", cid=NEXT)
                shaky = dict((item["id"], item["reason"]) for item in got["shaky_prerequisites"])
                self.assertEqual("trig_002" in shaky, not held)
                self.assertEqual("The Unit Circle" in got["learner"]["blocked_by"], not held)
                if not held:
                    self.assertEqual(shaky["trig_002"], "mastery 0.79")

    def test_the_reason_a_prerequisite_is_shaky_is_the_reason_it_is_not_held(self):
        cases = (({"mastery": 0.55, "attempts": 2, "due_in": 5}, session.UNDER_GATE, "mastery 0.55"),
                 ({"mastery": 0.9, "attempts": 2, "due_in": -C.OVERDUE_GRACE_DAYS - 2}, session.OVERDUE,
                  "review overdue %d days" % (C.OVERDUE_GRACE_DAYS + 2)),
                 ({"mastery": 0.9, "attempts": 2, "due_in": -C.OVERDUE_GRACE_DAYS}, None, None),
                 ({"mastery": 0.0, "attempts": 0, "due_in": 5}, session.NOT_STARTED, None))
        for fields, why, reason in cases:
            with self.subTest(why=why, due_in=fields["due_in"]):
                quizzed(self.state, "trig_002", **fields)
                row = store.row(self.state, "trig_002")
                self.assertEqual(session.why_not_held(row, TODAY), why)
                self.assertIs(session.held(self.state, self.cur, "trig_002", TODAY), why is None)
                got = self.build("lesson", cid=NEXT)
                shaky = dict((item["id"], item["reason"]) for item in got["shaky_prerequisites"])
                # One never started is named once, under blocked_by, not among the shaky ones.
                self.assertEqual(shaky.get("trig_002"), reason)
                self.assertEqual("The Unit Circle" in got["learner"]["blocked_by"], why is not None)

    def test_a_placed_prerequisite_no_quiz_has_checked_is_held_and_still_named(self):
        # Held on the placement's word alone: it unlocks what follows, and the brief says so.
        row = store.row(self.state, "alg_006")
        self.assertEqual((row["seeded"], row["attempts"]), (True, 0))
        self.assertIsNone(session.why_not_held(row, TODAY))
        self.assertIs(session.held(self.state, self.cur, "alg_006", TODAY), True)
        self.assertIn({"id": "alg_006", "title": "Multi-Step Equations", "reason": "unverified placement"},
                      self.build("lesson")["shaky_prerequisites"])

    def test_the_plan_and_the_brief_agree_on_whether_the_last_quiz_passed(self):
        # The plan sizes a review whose last quiz was not a pass as a "refresh", and the brief
        # leads that review with the mistakes: one function of the row decides both.
        day = "2026-12-20"
        rows = (
            ({"streak": 2, "recent": [{"date": day, "kind": "review", "percent": 100}]}, True),
            ({"streak": 2, "recent": [{"date": day, "kind": "mixed", "percent": 67, "passed": True}]}, True),
            ({"streak": 2, "recent": [{"date": day, "kind": "review", "percent": 100, "passed": False}]}, False),
            ({"streak": 0, "recent": [{"date": day, "kind": "review", "percent": 100}]}, False),
            ({"streak": 1, "recent": [{"date": day, "kind": "review", "percent": 60}]}, False),
            ({"streak": 1, "recent": []}, True),
            ({"streak": 0, "recent": []}, False),
        )
        for fields, passed in rows:
            with self.subTest(fields=fields):
                self.set_row(TARGET, mastery=0.85, due=TODAY.isoformat(), **fields)
                self.assertIs(session.last_quiz_passed(store.row(self.state, TARGET)), passed)
                self.assertEqual(self.planned_as_refresh(TARGET), [not passed])
                self.assertEqual(bool(self.build("review")["plan"].get("refresh")), not passed)

    def test_the_plan_and_the_brief_follow_the_one_answer(self):
        # A copy of the rule would not follow the function; both callers do.
        self.set_row(TARGET, mastery=0.85, due=TODAY.isoformat(), streak=2,
                     recent=[{"date": "2026-12-20", "kind": "review", "percent": 100}])
        with mock.patch.object(session, "last_quiz_passed", return_value=False):
            self.assertEqual(self.planned_as_refresh(TARGET), [True])
            self.assertTrue(self.build("review")["plan"]["refresh"])
        self.set_row(TARGET, streak=0)
        with mock.patch.object(session, "last_quiz_passed", return_value=True):
            self.assertEqual(self.planned_as_refresh(TARGET), [False])
            self.assertNotIn("refresh", self.build("review")["plan"])


class CapstoneQuizTests(PlacedLearnerTests):
    MODULES = ["Numbers and Operations", "Expressions", "Linear Equations", "Quadratics", "Functions"]

    def test_a_capstone_quiz_spreads_across_the_subject(self):
        plan = self.build("alg_012", "quiz")["plan"]
        self.assertIs(plan["capstone"], True)
        self.assertEqual(plan["modules"], self.MODULES)
        self.assertEqual(plan["n_questions"], C.QUIZ_KINDS["standard"][2])
        self.assertEqual(plan["mix"], {"across_modules": 10, "transfer": 2})
        self.assertGreaterEqual(plan["difficulty"], [2, 3])
        self.assertTrue(any(note.startswith("Spread the questions across the modules listed") for note in plan["notes"]))
        self.assertFalse(any("'below'" in note for note in plan["notes"]))

    def test_a_capstone_review_carries_the_modules(self):
        quizzed(self.state, "alg_012", mastery=0.9, attempts=1)
        plan = self.build("alg_012", "review")["plan"]
        self.assertEqual(plan["modules"], self.MODULES)
        self.assertEqual((plan["n_questions"], plan["mix"]), (C.QUIZ_KINDS["review"][0],
                                                              {"across_modules": 4, "transfer": 1}))
        self.assertIn("Spread the questions across different modules, with the transfer question combining two.",
                      plan["notes"])

    def test_an_ordinary_concept_quiz_is_unchanged(self):
        plan = self.build("alg_011", "quiz")["plan"]
        for key in ("capstone", "modules"):
            self.assertNotIn(key, plan)
        self.assertEqual((plan["n_questions"], plan["mix"]), (C.QUIZ_KINDS["standard"][0], brief.QUIZ_MIX["standard"]))

    def test_holding_every_earlier_subject_names_only_the_capstone_subject(self):
        placement.credit_subject(self.state, self.cur, "alg_012", TODAY)
        quizzed(self.state, "alg_012", mastery=0.9)
        notes = self.build("trig_005", "testout")["plan"]["notes"]
        self.assertIn("A pass (80% or more) marks 4 concepts as placed, unverified: 4 in Trigonometry. A "
                      "topic it would place is left out if its question is missed: the plan teaches it.", notes)

    def test_a_test_out_says_how_long_it_takes_and_what_it_would_open(self):
        plan = self.build("trig_005", "testout")["plan"]
        self.assertEqual(plan["est_minutes"], session.TESTOUT_MINUTES["capstone"])
        self.assertEqual(plan["est_minutes"], 15)
        # a pass places trig_001..004 and all of algebra: precalc_001 opens, and precalc_002 waits for it
        self.assertEqual(plan["would_unlock"], ["Composite Functions"])
        self.assertIn("A pass would open: Composite Functions.", plan["notes"])
        single = self.build("alg_007", "testout")["plan"]
        self.assertEqual(single["est_minutes"], session.TESTOUT_MINUTES["concept"])
        # Completing the Square rests on alg_007 and alg_006, which is placed
        self.assertEqual(single["would_unlock"], ["Completing the Square"])
        # 1.22: a single topic opens nothing until it is complete, and a pass with two wrong may not complete it.
        self.assertIn("A pass would open: Completing the Square. With more than one wrong it may need one more "
                      "passed quiz first, which can be a short retry the same day.", single["notes"])

    def test_a_failed_capstone_test_out_shows_in_every_brief(self):
        quiz_id = "q-20261221-090000-trig_005"
        verdicts = ["correct"] * 7 + ["incorrect"] * 3
        store.save_quiz_record(self.home, quiz_record(quiz_id, "trig_005", "testout", "2026-12-21", verdicts))
        row = store.row(self.state, "trig_005")
        row.update(last_testout=quiz_id, testouts={"date": "2026-12-21", "n": 1})
        store.set_row(self.state, "trig_005", row)
        want = {"date": "2026-12-21", "score": "7 of 10", "passed": False, "needed": "8 of 10"}
        for purpose in ("explain", "lesson", "testout"):
            self.assertEqual(self.build("trig_005", purpose)["learner"]["testout"], want, purpose)
        self.assertIn("Last test-out on Monday, December 21: 7 of 10, 8 needed; write fresh questions.",
                      self.build("trig_005", "testout")["plan"]["notes"])

    def test_the_test_out_brief_says_when_quiz_new_would_take_it_again(self):
        # C090: two test-outs on it were not passed, the last one yesterday: three days' wait.
        quiz_id = "q-20261220-090000-trig_005"
        verdicts = ["correct"] * 7 + ["incorrect"] * 3
        store.save_quiz_record(self.home, quiz_record(quiz_id, "trig_005", "testout", "2026-12-20", verdicts))
        row = store.row(self.state, "trig_005")
        row.update(last_testout=quiz_id, testouts={"date": "2026-12-20", "n": 1},
                   quiz_ids=[quiz_id, "q-20261219-090000-trig_005"])
        store.set_row(self.state, "trig_005", row)
        wait = ("quiz new refuses this test-out until 2026-12-23 (E_TESTOUT_LIMIT): the wait grows after each "
                "test-out that is not passed. Offer the lesson meanwhile.")
        self.assertEqual(TODAY.isoformat(), "2026-12-21")
        self.assertIn(wait, self.build("trig_005", "testout")["plan"]["notes"])
        row["testouts"] = {"date": "2026-12-18", "n": 1}
        store.set_row(self.state, "trig_005", row)
        self.assertFalse([note for note in self.build("trig_005", "testout")["plan"]["notes"]
                          if "quiz new refuses" in note])

    def test_a_test_out_too_short_to_count_is_described_as_that(self):
        # C089: "5 of 5, 4 needed" would read as a pass that was not given.
        quiz_id = "q-20261221-090000-trig_005"
        record = quiz_record(quiz_id, "trig_005", "testout", "2026-12-21", ["correct"] * 5)
        record["passed"] = False
        store.save_quiz_record(self.home, record)
        row = store.row(self.state, "trig_005")
        row.update(last_testout=quiz_id)
        store.set_row(self.state, "trig_005", row)
        got = self.build("trig_005", "testout")
        self.assertEqual(got["learner"]["testout"], {"date": "2026-12-21", "score": "5 of 5", "passed": False,
                                                     "needed": "6 answers that count"})
        self.assertIn("Last test-out on Monday, December 21: 5 of 5, too few answers to count (6 answers that "
                      "count needed); write fresh questions.", got["plan"]["notes"])
        self.assertFalse([note for note in got["plan"]["notes"] if "quiz new refuses" in note],
                         "it does not count against the day: a fresh one can follow at once")


class ExplainRouteTests(HomeCase):
    """`--for explain` on the shipped curriculum: how far a concept is, and what clears each blocker."""

    def setUp(self):
        super().setUp()
        self.cur = real()
        self.state = self.new_state()

    def credit(self, domain):
        placement.credit_subject(self.state, self.cur, self.cur.capstone(domain), TODAY)

    def explain(self, cid):
        return brief.build(self.state, self.cur, cid, "explain", TODAY, home=self.home)

    def test_a_capstone_counts_its_whole_subject(self):
        self.credit("algebra")
        capstone = self.cur.capstone("trigonometry")
        route = self.explain(capstone)["route"]
        trigonometry = self.cur.domain_concepts("trigonometry")
        self.assertEqual(route["to_learn"], len(trigonometry))
        self.assertEqual(route["by_subject"], {"Trigonometry": len(trigonometry)})
        self.assertEqual(route["testouts"], [{"title": "Trigonometry Capstone", "lessons_saved": len(trigonometry)}])
        self.assertLess(route["after_testouts"], route["to_learn"])
        self.assertEqual(route["est_minutes"], route["after_testouts"] * C.NEW_MINUTES)

    def test_a_blocker_in_another_subject_names_its_capstone_test_out(self):
        self.credit("single_variable_calculus")
        self.credit("classical_mechanics")
        got = self.explain("astro_002")         # The Magnitude System
        blocked = {entry["title"]: entry["clear_with"] for entry in got["learner"]["blocked_by"]}
        self.assertEqual(blocked["Properties of Electromagnetic Waves"], "the Electromagnetism Capstone test-out")
        self.assertEqual(blocked["The Celestial Sphere and Coordinate Systems"], "a lesson")
        testouts = {entry["title"]: entry["lessons_saved"] for entry in got["route"]["testouts"]}
        # The capstone's credit also reaches concepts from earlier subjects on the way, so it
        # places at least every Electromagnetism concept still to learn.
        self.assertGreaterEqual(testouts["Electromagnetism Capstone"],
                                got["route"]["by_subject"]["Electromagnetism"])
        self.assertLess(len(compact(got)), 6 * 1024)

    def test_a_test_out_that_is_closed_is_no_way_out(self):
        capstone = self.cur.capstone("algebra")
        self.assertEqual(self.explain("trig_001")["learner"]["blocked_by"][0]["clear_with"],
                         "the Algebra Capstone test-out")
        row = store.row(self.state, capstone)
        row.update(quiz_ids=["q-1"], testouts={"date": TODAY.isoformat(), "n": 1})
        store.set_row(self.state, capstone, row)
        got = self.explain("trig_001")
        self.assertEqual(got["learner"]["blocked_by"][0]["clear_with"], "a lesson")
        self.assertNotIn("Algebra Capstone", [item["title"] for item in got["route"].get("testouts", [])])

    def test_to_learn_is_what_the_concept_rests_on_not_yet_held(self):
        self.credit("algebra")
        cid = "astro_002"
        on_the_way = self.cur.ancestors(cid) + [cid]
        want = [each for each in on_the_way if not session.held(self.state, self.cur, each, TODAY)]
        route = self.explain(cid)["route"]
        self.assertEqual(route["to_learn"], len(want))
        self.assertEqual(sum(route["by_subject"].values()), len(want))
        self.assertNotIn("Algebra", route["by_subject"])
        self.assertLess(route["after_testouts"], route["to_learn"])
        # subjects in course order
        order = [entry["display_name"] for entry in self.cur.domains()]
        self.assertEqual(list(route["by_subject"]), sorted(route["by_subject"], key=order.index))

    def test_only_explain_carries_the_route(self):
        for purpose in ("lesson", "quiz", "testout"):
            got = brief.build(self.state, self.cur, "astro_002", purpose, TODAY)
            self.assertNotIn("route", got)
            self.assertTrue(all(isinstance(title, str) for title in got["learner"]["blocked_by"]))


class LeadsToTests(HomeCase):
    def test_leads_to_says_what_completing_it_opens(self):
        cur = real()
        state = self.new_state()
        got = brief.build(state, cur, "alg_001", "lesson", TODAY)["concept"]["leads_to"]
        self.assertEqual(got, [{"title": "Order of Operations"}, {"title": "Absolute Value and Distance"},
                               {"title": "Signed Numbers, Fractions, and Percents",
                                "also_needs": ["Absolute Value and Distance"]}])
        # the public form, for `concept`, keeps the empty lists
        self.assertEqual(brief.leads_to(state, cur, "alg_001", TODAY),
                         [{"title": "Order of Operations", "also_needs": []},
                          {"title": "Absolute Value and Distance", "also_needs": []},
                          {"title": "Signed Numbers, Fractions, and Percents",
                           "also_needs": ["Absolute Value and Distance"]}])


class CapstoneTestOutsOnTheShippedCurriculumTests(HomeCase):
    def setUp(self):
        super().setUp()
        self.cur = real()
        self.state = self.new_state()

    def test_the_counts_by_subject_add_up_to_the_total(self):
        pattern = re.compile(r"marks (\d+) concepts as placed, unverified: (.*?)(?:; the sheet samples .* only)?\.$")
        for entry in self.cur.domains():
            capstone = self.cur.capstone(entry["domain"])
            with self.subTest(subject=entry["domain"]):
                notes = brief.build(self.state, self.cur, capstone, "testout", TODAY)["plan"]["notes"]
                found = [pattern.search(note) for note in notes if "as placed, unverified" in note]
                self.assertEqual(len(found), 1, notes)
                total, parts = int(found[0].group(1)), found[0].group(2)
                self.assertEqual(sum(int(n) for n in re.findall(r"(\d+)", parts)), total, parts)
                self.assertEqual(total, len(placement.subject_credit_ids(self.state, self.cur, capstone)))

    def test_a_precalculus_pass_would_open_the_first_calculus_concepts(self):
        for domain in ("algebra", "trigonometry"):
            placement.credit_subject(self.state, self.cur, self.cur.capstone(domain), TODAY)
        plan = brief.build(self.state, self.cur, self.cur.capstone("precalculus"), "testout", TODAY)["plan"]
        calculus = self.cur.domain_concepts("single_variable_calculus")
        first = [self.cur.meta(cid)["title"] for cid in calculus
                 if not any(pid in calculus for pid in self.cur.prereqs(cid))]
        self.assertEqual(len(first), 2)
        self.assertEqual(sorted(plan["would_unlock"]), sorted(first))
        self.assertEqual(plan["est_minutes"], 15)


if __name__ == "__main__":
    unittest.main()
