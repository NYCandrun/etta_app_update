"""brief.py: the tutoring brief for each purpose, on a learner with real history
(mistakes, shaky prerequisites, tutor notes, explanations that worked), on the
small test curriculum; and size bounds on the shipped curriculum (properties only).
"""

import copy
import json
import tempfile
import unittest

from test_flows_core_support import (HomeCase, NOW, TODAY, concept, days_from_today, ids, quizzed, real,
                                     seeded, small_files, write_curriculum)

from ettalib import brief, lessons, placement, session, store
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
    return {"quiz_id": quiz_id, "kind": kind, "concept": cid, "title": cid, "date": day,
            "questions": questions, "results": results,
            "score": {"correct": correct, "total": len(verdicts),
                      "percent": int(100.0 * correct / len(verdicts) + 0.5)},
            "passed": correct >= C.PASS_FRACTION * len(verdicts)}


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

                # the learner's ACTUAL mistakes, newest first, word for word
                self.assertEqual(got["mistakes"][0], MISTAKES[0])
                self.assertEqual(got["mistakes"][1], MISTAKES[1])
                self.assertEqual(got["mistakes"][2], {k: v for k, v in MISTAKES[2].items() if v != ""})
                self.assertEqual(list(got["mistakes"][0]), ["date", "q", "a", "correct", "pattern", "note"])
                text = compact(got).decode("utf-8")
                self.assertIn("x = -6 +- sqrt(34)", text)
                self.assertIn("added 36 instead of 9 to both sides", text)
                if purpose in ("lesson", "explain", "review"):
                    # a re-teach (mastery under BAND_LOW) works from every distinct mistake kept:
                    # the older ones by their pattern alone
                    self.assertEqual(len(got["mistakes"]), len(MISTAKES))
                    self.assertEqual(got["mistakes"][3], {"date": MISTAKES[3]["date"],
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
            "unlocks": ["The Quadratic Formula", "Graphing Parabolas", "Pythagorean Identities"]})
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
            "recent": RECENT,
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
        store.save_quiz_record(self.home, quiz_record(
            quiz_id, None, "mixed", "2026-12-20",
            ["correct", "correct", "incorrect", "incorrect", "incorrect", "incorrect"], transfer=(2,),
            concepts=[TARGET, TARGET, TARGET, "alg_007", "alg_007", "alg_007"]))
        self.set_row(TARGET, last_quiz=quiz_id)
        got = self.build("retry")
        self.assertEqual(got["learner"]["last_quiz"], {"date": "2026-12-20", "percent": 67})
        self.assertEqual(got["plan"]["mix"], {"targeted": 3, "transfer": 1})

    def test_recurring_patterns_span_the_concept_and_its_direct_prerequisites(self):
        got = self.build("quiz")["recurring_patterns"]
        self.assertEqual(got, [
            "uses_b_instead_of_b_over_2_when_completing_the_square",    # twice on this concept
            "drops_the_negative_sign",                                  # once here, once on alg_007
        ])
        self.assertNotIn("forgets_to_subtract_added_constant_to_maintain_equality", got)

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
            "Re-test the listed mistakes with fresh numbers.",
            "Aim the 'below' questions at the shaky prerequisites.",
            "Write new questions: questions from the last quiz, or from any quiz on it today, are rejected.",
        ])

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

    def test_retry_plan_targets_the_listed_mistakes(self):
        plan = self.build("retry")["plan"]
        self.assertEqual((plan["kind"], plan["n_questions"]), ("retry", C.QUIZ_KINDS["retry"][0]))
        self.assertEqual(plan["mix"], {"targeted": 4})
        self.assertIn("One question per listed mistake, with fresh numbers; "
                      "a transfer question is not required.", plan["notes"])
        self.assertFalse(any("below" in note for note in plan["notes"]))

    def test_retry_after_a_transfer_miss_asks_one_fresh_transfer_question(self):
        store.save_quiz_record(self.home, quiz_record(
            QUIZ_ID, TARGET, "review", "2026-12-19",
            ["correct", "incorrect", "incorrect", "correct", "incorrect"], transfer=(4,)))
        plan = self.build("retry")["plan"]
        self.assertEqual(plan["mix"], {"targeted": 3, "transfer": 1})
        self.assertEqual(sum(plan["mix"].values()), plan["n_questions"])
        self.assertTrue(plan["notes"][0].startswith("The last quiz missed a transfer question"))

    def test_without_the_record_a_transfer_miss_is_read_from_the_mistakes_of_that_day(self):
        mistakes = copy.deepcopy(MISTAKES)
        mistakes[0]["transfer"] = True
        self.set_row(TARGET, mistakes=mistakes)
        self.assertEqual(self.build("retry", home=None)["plan"]["mix"], {"targeted": 3, "transfer": 1})
        mistakes[0]["date"] = "2026-12-10"      # an older transfer miss is not the last quiz's
        self.set_row(TARGET, mistakes=mistakes)
        self.assertEqual(self.build("retry", home=None)["plan"]["mix"], {"targeted": 4})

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
        self.assertEqual(plan["mix"], {"at_level": 3, "above": 2, "below": 1, "transfer": 2})
        self.assertEqual(plan["difficulty"], [2, 3], "a test-out is never pitched at beginner level")
        # trig_001 is the one prerequisite never started and not placed
        self.assertIn("A pass (80% or more) also marks 1 unstarted prerequisites as placed, unverified.",
                      plan["notes"])

    def test_testout_on_an_attempted_concept_is_flagged(self):
        self.assertTrue(self.build("testout")["plan"]["notes"][0].startswith("Already quizzed"))

    def test_review_of_a_never_quizzed_concept_is_flagged(self):
        for purpose in ("review", "retry"):
            notes = self.build(purpose, cid="alg_006")["plan"]["notes"]
            self.assertEqual(notes[0], "Never quizzed: quiz new refuses kind %s here. Use a standard quiz."
                             % purpose)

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
        plan = self.build("alg_011", "lesson")["plan"]       # rests only on alg_006, placed
        self.assertEqual(plan, {"warm_start": True, "depth": "standard"})
        self.assertEqual(self.build("alg_007", "explain")["plan"]["warm_start"], True)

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
        # trig_001..004 and alg_007..alg_008 are not started; alg_001..006 are placed already
        credited = placement.subject_credit_ids(self.state, self.cur, "trig_005")
        self.assertEqual(set(credited), ids(1, 4, "trig") | {"alg_007", "alg_008"})
        self.assertIn("A pass (80% or more) places 6 concepts (the rest of the subject and what it "
                      "builds on) as placed, unverified.", plan["notes"])

    def test_nothing_left_to_credit_is_not_mentioned(self):
        placement.credit_subject(self.state, self.cur, "alg_012", TODAY)
        notes = self.build("alg_012", "testout")["plan"]["notes"]
        self.assertFalse(any("places" in note for note in notes))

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
            "A measurement, not a lesson: ask the questions without teaching first; teach afterwards "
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
        # a placed concept never comes due, so no review date is shown
        self.assertEqual(learner, {"status": "completed", "unverified": True,
                                   "mastery": round(C.SEED_MASTERY, 2), "band": "high", "attempts": 0})

    def test_unstarted_prerequisite_is_reported_for_a_testout(self):
        state = self.new_state()
        got = brief.build(state, self.cur, "alg_002", "testout", TODAY)
        self.assertEqual(got["learner"]["blocked_by"], ["Real Numbers"])
        self.assertIn("A pass (80% or more) also marks 1 unstarted prerequisites as placed, unverified.",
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
                left = placement.subject_left_out(self.cur, capstone)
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
            lessons.add_note(self.home, state, "%d " % n + "x" * 400, NOW)
        size = max(len(compact(brief.build(state, self.cur, wordiest, purpose, TODAY)))
                   for purpose in brief.PURPOSES)
        self.assertLess(size, 8 * 1024, "worst-case brief is %d bytes" % size)
        self.assertGreater(size, 4 * 1024, "the fixture should really be a large brief")


if __name__ == "__main__":
    unittest.main()
