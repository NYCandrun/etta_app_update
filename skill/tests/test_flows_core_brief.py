"""brief.py: the tutoring brief for each purpose, on a learner with real history:
mistakes, shaky prerequisites, tutor notes and explanations that worked."""

import copy
import json
import unittest

from test_flows_core_support import CUR, HomeCase, NOW, TODAY, alg, days_from_today, quizzed, seeded

from ettalib import brief, lessons, placement, session, store
from ettalib import constants as C
from ettalib.errors import EttaError

TARGET = "alg_048"          # Completing the Square; needs alg_033 and alg_047
QUIZ_ID = "q-20261219-180000-alg_048"
SIX_KB = 6 * 1024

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
     "pattern": "drops_the_negative_sign", "note": "an older slip, outside the brief's three"},
]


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


class LearnerWithHistory(HomeCase):
    """Placed at rung 3 a while ago, then struggling in the quadratics module."""

    def setUp(self):
        super().setUp()
        state = self.new_state(
            placed=False,
            learner={"name": "Sam", "goal": "understand orbital mechanics", "target": "astrophysics",
                     "interests": ["rockets", "guitar"]})
        answers = [{"concept_id": p["id"], "correct": p["id"] in ("alg_010", "alg_025", "alg_042")}
                   for p in placement.probes(CUR)]
        placement.apply_result(self.home, state, CUR, answers, NOW)
        self.assertEqual(set(state["concepts"]), alg(1, 42))

        # alg_043: learned well, but its review is 9 days overdue
        quizzed(state, "alg_043", mastery=0.9, attempts=2, due_in=-9, last_days_ago=15)
        # alg_047: quizzed twice, still under the gate, with a mistake of its own
        quizzed(state, "alg_047", mastery=0.55, attempts=2, due_in=1, last_days_ago=3,
                mistakes=[{"date": "2026-12-18", "q": "Solve x^2 - 9 = 0.", "a": "x = 3",
                           "correct": "x = 3 or x = -3", "pattern": "Drops_the_negative_sign",
                           "note": "gave only the positive root"}])
        # alg_044: an earlier lesson where a scaffolded explanation landed
        quizzed(state, "alg_044", mastery=0.9, lesson_done="2026-12-20",
                explain={"rungs": 1, "worked": "scaffold"})
        # the concept in question: three quizzes, low mastery, no streak
        quizzed(state, TARGET, mastery=0.25, attempts=3, due_in=-1, last_days_ago=2,
                ease=2.1, interval=1, streak=0, window=[0, 2, 1, 0, 0, 1, 0, 0],
                mistakes=copy.deepcopy(MISTAKES), awards="lq",
                lesson_started="2026-12-15", lesson_done="2026-12-16",
                explain={"rungs": 2, "worked": "analogy"}, last_quiz=QUIZ_ID)
        store.save_quiz_record(self.home, {"quiz_id": QUIZ_ID, "kind": "review", "date": "2026-12-19",
                                           "score": {"correct": 2, "total": 5, "percent": 40}})
        store.commit(self.home, state, "test_setup", {}, NOW)
        for n in range(7):
            lessons.add_note(self.home, state, "tutor note %d: prefers pictures before algebra" % n, NOW)
        self.state = self.reload()

    def build(self, purpose, cid=TARGET, **kwargs):
        kwargs.setdefault("home", self.home)
        return brief.build(self.state, CUR, cid, purpose, TODAY, **kwargs)


class BriefForEveryPurposeTests(LearnerWithHistory):
    def test_every_purpose_is_small_complete_and_carries_the_real_mistakes(self):
        for purpose in brief.PURPOSES:
            with self.subTest(purpose=purpose):
                got = self.build(purpose)
                size = len(compact(got))
                self.assertLess(size, SIX_KB, "brief is %d bytes" % size)
                assert_nothing_empty(self, got)
                self.assertEqual(got["purpose"], purpose)

                # the learner's ACTUAL mistakes: the newest three, word for word
                self.assertEqual(len(got["mistakes"]), C.MISTAKES_IN_BRIEF)
                self.assertEqual(got["mistakes"][0], MISTAKES[0])
                self.assertEqual(got["mistakes"][1], MISTAKES[1])
                self.assertEqual(got["mistakes"][2],
                                 {k: v for k, v in MISTAKES[2].items() if v != ""})
                self.assertEqual(list(got["mistakes"][0]), ["date", "q", "a", "correct", "pattern", "note"])
                text = compact(got).decode("utf-8")
                self.assertIn("x = -6 +- sqrt(34)", text)
                self.assertIn("added 36 instead of 9 to both sides", text)
                self.assertNotIn("Find the vertex", text, "the fourth mistake stays out")

                for section in ("concept", "learner", "mistakes", "recurring_patterns",
                                "shaky_prerequisites", "what_worked", "profile", "struggle", "plan"):
                    self.assertIn(section, got)

    def test_concept_section(self):
        concept = self.build("lesson")["concept"]
        record = CUR.concept(TARGET)
        self.assertEqual(concept["id"], TARGET)
        self.assertEqual(concept["title"], "Completing the Square")
        self.assertEqual(concept["domain"], "algebra")
        self.assertEqual(concept["module"], "Quadratic Equations")
        self.assertEqual(concept["tier"], 2)
        self.assertEqual(concept["objectives"], record["learning_objectives"])
        self.assertEqual(concept["error_patterns"], record["error_patterns"])
        self.assertEqual(concept["prerequisites"], [
            {"id": "alg_033", "title": "Special Products", "status": "completed", "mastery": 0.85},
            {"id": "alg_047", "title": "Solving Quadratics by Factoring", "status": "in_progress",
             "mastery": 0.55},
        ])
        self.assertEqual(concept["unlocks"], ["The Quadratic Formula", "Graphing Quadratic Functions",
                                              "Parabolas"])

    def test_learner_section(self):
        learner = self.build("review")["learner"]
        self.assertEqual(learner, {
            "status": "in_progress", "review_due": True, "mastery": 0.25, "band": "low",
            "attempts": 3, "streak": 0, "ease": 2.1, "days_since_last": 2,
            "next_review": days_from_today(-1),
            "last_quiz": {"date": "2026-12-19", "percent": 40},
        })

    def test_last_quiz_without_the_home_still_gives_the_date(self):
        learner = self.build("review", home=None)["learner"]
        self.assertEqual(learner["last_quiz"], {"date": "2026-12-19"})

    def test_last_quiz_with_a_lost_record_still_gives_the_date(self):
        self.state["concepts"][TARGET]["last_quiz"] = "q-20261218-090000-alg_048"   # no such file
        self.assertEqual(self.build("review")["learner"]["last_quiz"], {"date": "2026-12-18"})

    def test_recurring_patterns_span_the_concept_and_its_direct_prerequisites(self):
        got = self.build("quiz")["recurring_patterns"]
        self.assertEqual(got, [
            "uses_b_instead_of_b_over_2_when_completing_the_square",    # twice on this concept
            "drops_the_negative_sign",                                  # once here, once on alg_047
        ])
        self.assertNotIn("forgets_to_subtract_added_constant_to_maintain_equality", got)

    def test_shaky_prerequisites_and_their_reasons(self):
        self.assertEqual(self.build("lesson")["shaky_prerequisites"], [
            {"id": "alg_033", "title": "Special Products", "reason": "unverified placement"},
            {"id": "alg_047", "title": "Solving Quadratics by Factoring", "reason": "mastery 0.55"},
        ])
        # the next concept along has an overdue prerequisite and a weak one
        self.assertEqual(self.build("testout", cid="alg_049")["shaky_prerequisites"], [
            {"id": "alg_043", "title": "Simplifying Radical Expressions", "reason": "review overdue 9 days"},
            {"id": "alg_048", "title": "Completing the Square", "reason": "mastery 0.25"},
        ])

    def test_a_prerequisite_inside_its_grace_period_is_not_shaky(self):
        quizzed(self.state, "alg_043", mastery=0.9, due_in=-C.OVERDUE_GRACE_DAYS)
        reasons = [p["id"] for p in self.build("lesson", cid="alg_049")["shaky_prerequisites"]]
        self.assertEqual(reasons, [TARGET])
        quizzed(self.state, "alg_043", mastery=0.9, due_in=-C.OVERDUE_GRACE_DAYS - 1)
        shaky = self.build("lesson", cid="alg_049")["shaky_prerequisites"]
        self.assertEqual(shaky[0]["reason"], "review overdue %d days" % (C.OVERDUE_GRACE_DAYS + 1))

    def test_a_prerequisite_just_under_the_gate_is_shaky(self):
        quizzed(self.state, "alg_043", mastery=0.7049, due_in=5)
        shaky = self.build("lesson", cid="alg_049")["shaky_prerequisites"]
        self.assertEqual(shaky[0], {"id": "alg_043", "title": "Simplifying Radical Expressions",
                                    "reason": "mastery 0.70"})
        quizzed(self.state, "alg_043", mastery=C.GATE, due_in=5)
        self.assertEqual([p["id"] for p in self.build("lesson", cid="alg_049")["shaky_prerequisites"]],
                         [TARGET])

    def test_numbers_are_shown_to_two_places_rounding_half_up(self):
        self.state["concepts"][TARGET]["mastery"] = 0.125      # Python's round() would give 0.12
        self.state["concepts"][TARGET]["ease"] = 2.2999999
        self.state["concepts"]["alg_047"]["mastery"] = 0.5549
        got = self.build("lesson")
        self.assertEqual(got["learner"]["mastery"], 0.13)
        self.assertEqual(got["learner"]["ease"], 2.3)
        self.assertEqual(got["concept"]["prerequisites"][1]["mastery"], 0.55)

    def test_what_worked(self):
        self.assertEqual(self.build("explain")["what_worked"],
                         {"this_concept": "analogy", "recent": ["scaffold", "analogy"]})
        # for a concept with no explanation history only the recent list is given
        self.assertEqual(self.build("lesson", cid="alg_049")["what_worked"],
                         {"recent": ["scaffold", "analogy"]})

    def test_profile_has_the_newest_five_notes(self):
        profile = self.build("lesson")["profile"]
        self.assertEqual(profile["goal"], "understand orbital mechanics")
        self.assertEqual(profile["target"], "astrophysics")
        self.assertEqual(profile["interests"], ["rockets", "guitar"])
        self.assertEqual(profile["notes"],
                         ["tutor note %d: prefers pictures before algebra" % n for n in (6, 5, 4, 3, 2)])
        self.assertNotIn("name", profile)

    def test_struggle_flag_with_the_detour(self):
        struggle = self.build("lesson")["struggle"]
        self.assertEqual(struggle, session.struggling(self.state, CUR, TARGET, TODAY))
        self.assertTrue(struggle["flag"])
        self.assertEqual(struggle["detour"], [
            {"id": "alg_033", "title": "Special Products", "reason": "unverified"},
            {"id": "alg_047", "title": "Solving Quadratics by Factoring", "reason": "weak"},
        ])
        self.assertNotIn("struggle", self.build("lesson", cid="alg_047"))

    def test_build_only_reads(self):
        before = copy.deepcopy(self.state)
        for purpose in brief.PURPOSES:
            self.build(purpose)
        self.assertEqual(self.state, before)
        self.assertEqual(self.reload()["seq"], before["seq"])


class PlanTests(LearnerWithHistory):
    def test_lesson_plan(self):
        self.assertEqual(self.build("lesson")["plan"], {"depth": "fundamentals", "reinforce": True})

    def test_explain_plan_adds_the_rungs_already_used(self):
        self.assertEqual(self.build("explain")["plan"],
                         {"depth": "fundamentals", "reinforce": True, "rungs_used": 2})

    def test_standard_quiz_plan(self):
        plan = self.build("quiz")["plan"]
        self.assertEqual(plan["kind"], "standard")
        self.assertEqual(plan["n_questions"], 10)
        self.assertEqual(plan["mix"], {"at_level": 4, "below": 2, "above": 2, "transfer": 2})
        self.assertEqual(plan["difficulty"], [1, 2])
        self.assertEqual(plan["notes"], [
            "Re-test the listed mistakes with fresh numbers.",
            "Aim the 'below' questions at the shaky prerequisites.",
            "Write new questions: a repeat of the last quiz is rejected.",
        ])

    def test_review_plan(self):
        plan = self.build("review")["plan"]
        self.assertEqual((plan["kind"], plan["n_questions"]), ("review", 5))
        self.assertEqual(plan["mix"], {"at_level": 2, "below": 1, "above": 1, "transfer": 1})

    def test_retry_plan_targets_the_listed_mistakes(self):
        plan = self.build("retry")["plan"]
        self.assertEqual((plan["kind"], plan["n_questions"]), ("retry", 4))
        self.assertEqual(plan["mix"], {"targeted": 4})
        self.assertIn("One question per listed mistake, with fresh numbers; "
                      "a transfer question is not required.", plan["notes"])
        self.assertFalse(any("below" in note for note in plan["notes"]))

    def test_retry_with_nothing_to_target_says_so(self):
        notes = self.build("retry", cid="alg_043")["plan"]["notes"]
        self.assertIn("No mistakes on record to target. Use a review instead.", notes)

    def test_testout_plan(self):
        plan = self.build("testout", cid="alg_049")["plan"]
        self.assertEqual((plan["kind"], plan["n_questions"]), ("testout", 8))
        self.assertEqual(plan["mix"], {"at_level": 3, "above": 2, "below": 1, "transfer": 2})
        self.assertEqual(plan["difficulty"], [2, 3], "a test-out is never pitched at beginner level")

    def test_testout_says_what_a_pass_would_place(self):
        # precalc_018 (Parabolas) needs alg_048 and alg_050; alg_049..050 are unstarted
        notes = self.build("testout", cid="precalc_018")["plan"]["notes"]
        self.assertIn("A pass (80% or more) also marks 2 unstarted prerequisites as placed, unverified.", notes)
        unstarted = [aid for aid in CUR.ancestors("precalc_018")
                     if aid not in self.state["concepts"]]
        self.assertEqual(unstarted, ["alg_049", "alg_050"])

    def test_testout_on_an_attempted_concept_is_flagged(self):
        notes = self.build("testout")["plan"]["notes"]
        self.assertTrue(notes[0].startswith("Already quizzed"))

    def test_review_of_a_never_quizzed_concept_is_flagged(self):
        for purpose in ("review", "retry"):
            notes = self.build(purpose, cid="alg_033")["plan"]["notes"]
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
        self.assertEqual(set(brief.QUIZ_MIX), set(C.QUIZ_KINDS) - {"placement"})
        for kind, mix in brief.QUIZ_MIX.items():
            self.assertEqual(sum(mix.values()), C.QUIZ_KINDS[kind][0], kind)
        self.assertEqual(set(brief.QUIZ_KIND_FOR.values()), set(brief.QUIZ_MIX))
        self.assertEqual(set(brief.DIFFICULTY_BY_BAND), {"low", "mid", "high"})

    def test_locked_concept_names_what_blocks_it(self):
        got = self.build("lesson", cid="alg_050")      # needs alg_048 (0.25) and alg_049 (unstarted)
        self.assertEqual(got["learner"]["status"], "locked")
        self.assertEqual(got["learner"]["blocked_by"], ["Completing the Square", "The Quadratic Formula"])
        self.assertTrue(got["plan"]["notes"][0].startswith("Locked:"))
        testout = self.build("testout", cid="alg_050")
        self.assertFalse(any(note.startswith("Locked:") for note in testout["plan"]["notes"]))


class FreshLearnerTests(HomeCase):
    def test_empty_sections_are_left_out(self):
        state = self.new_state()
        got = brief.build(state, CUR, "alg_001", "lesson", TODAY, home=self.home)
        self.assertEqual(sorted(got), ["concept", "learner", "plan", "purpose"])
        self.assertEqual(got["learner"], {"status": "available", "mastery": 0.0, "band": "low",
                                          "attempts": 0})
        self.assertEqual(got["plan"], {"depth": "fundamentals"})
        self.assertNotIn("prerequisites", got["concept"])
        assert_nothing_empty(self, got)

    def test_placed_concept_is_marked_unverified(self):
        state = self.new_state()
        seeded(state, "alg_001")
        learner = brief.build(state, CUR, "alg_001", "quiz", TODAY)["learner"]
        self.assertEqual(learner, {"status": "completed", "unverified": True, "mastery": 0.85,
                                   "band": "high", "attempts": 0,
                                   "next_review": days_from_today(C.SEED_REVIEW_DAYS)})

    def test_unstarted_prerequisite_is_reported_for_a_testout(self):
        state = self.new_state()
        got = brief.build(state, CUR, "alg_002", "testout", TODAY)
        self.assertEqual(got["shaky_prerequisites"],
                         [{"id": "alg_001", "title": "Real Number System", "reason": "not started"}])
        self.assertIn("A pass (80% or more) also marks 1 unstarted prerequisites as placed, unverified.",
                      got["plan"]["notes"])

    def test_every_concept_gives_a_small_brief_for_every_purpose(self):
        state = self.new_state()
        largest = 0
        for cid in CUR.ids():
            for purpose in ("lesson", "testout"):
                largest = max(largest, len(compact(brief.build(state, CUR, cid, purpose, TODAY))))
        self.assertLess(largest, 2 * 1024)

    def test_worst_case_brief_stays_bounded(self):
        # every stored text at its maximum length, on the wordiest concept in the curriculum
        state = self.new_state(learner={"goal": "g" * 200, "target": "astrophysics",
                                        "interests": ["i" * 40] * 5})
        wordiest = max(CUR.ids(), key=lambda cid: len(compact(CUR.concept(cid))))
        longest = {"date": "2026-12-20", "q": "q" * 300, "a": "a" * 160, "correct": "c" * 160,
                   "pattern": "p" * C.ERROR_PATTERN_MAX_CHARS, "note": "n" * 200}
        quizzed(state, wordiest, mastery=0.2, attempts=5, streak=0,
                mistakes=[dict(longest, pattern="p%d" % n + "p" * 118) for n in range(C.MISTAKES_KEPT)])
        for pid in CUR.prereqs(wordiest):
            quizzed(state, pid, mastery=0.5, mistakes=[dict(longest)] * C.MISTAKES_KEPT)
        for n in range(C.NOTES_KEPT):
            lessons.add_note(self.home, state, "%d " % n + "x" * 400, NOW)
        size = max(len(compact(brief.build(state, CUR, wordiest, purpose, TODAY)))
                   for purpose in brief.PURPOSES)
        self.assertLess(size, 8 * 1024, "worst-case brief is %d bytes" % size)
        self.assertGreater(size, 4 * 1024, "the fixture should really be a large brief")

    def test_unknown_purpose(self):
        state = self.new_state()
        with self.assertRaises(EttaError) as caught:
            brief.build(state, CUR, "alg_001", "homework", TODAY)
        self.assertEqual(caught.exception.code, "E_BAD_PURPOSE")
        self.assertIn("testout", caught.exception.fix)

    def test_unknown_concept(self):
        state = self.new_state()
        with self.assertRaises(EttaError) as caught:
            brief.build(state, CUR, "alg_999", "lesson", TODAY)
        self.assertEqual(caught.exception.code, "E_UNKNOWN_CONCEPT")

    def test_exact_profile_reports_a_faded_prerequisite(self):
        state = self.new_state()
        # quizzed 30 days ago, next review not yet due
        quizzed(state, "alg_001", mastery=0.82, last_days_ago=30, due_in=10)
        etta2 = brief.build(state, CUR, "alg_002", "lesson", TODAY, profile="etta2")
        self.assertNotIn("shaky_prerequisites", etta2)
        self.assertEqual(etta2["learner"]["status"], "available")
        exact = brief.build(state, CUR, "alg_002", "lesson", TODAY, profile="exact")
        self.assertEqual(exact["shaky_prerequisites"],
                         [{"id": "alg_001", "title": "Real Number System",
                           "reason": "mastery faded to 0.35"}])
        self.assertEqual(exact["learner"]["status"], "locked")

    def test_profile_defaults_to_the_learner_setting(self):
        state = self.new_state(settings={"engine_profile": "exact"})
        quizzed(state, "alg_001", mastery=0.82, last_days_ago=30, due_in=10)
        self.assertEqual(brief.build(state, CUR, "alg_002", "lesson", TODAY)["learner"]["status"], "locked")


if __name__ == "__main__":
    unittest.main()
