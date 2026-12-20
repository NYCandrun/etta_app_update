"""projects.py: what is open, the brief, and recording an evaluation."""

import os
import unittest

from test_surfaces_support import HomeCase, NOW, TODAY, day, needs_gamify

from ettalib import constants as C
from ettalib import projects, session, store
from ettalib.errors import EttaError

PID = "alg_proj_01"                       # "Derive the Quadratic Formula"
REQUIRED = ("alg_045", "alg_048", "alg_049")
GOOD = {"score": 82, "summary": "A clear derivation with one slip.",
        "strengths": ["Every step is justified"], "improvements": ["State the a != 0 condition"],
        "patterns": [{"concept_id": "alg_048", "pattern": "sign_error", "note": "lost the minus under the root"}],
        "files": ["derivation.pdf"]}


def result(**changes):
    out = dict(GOOD)
    out.update(changes)
    return out


class ListingTest(HomeCase):
    def test_every_project_is_listed_and_locked_for_a_new_learner(self):
        listed = projects.listing(self.state, self.cur, TODAY)
        self.assertEqual([p["id"] for p in listed], list(self.cur.projects()))
        self.assertEqual(len(listed), 38)
        self.assertEqual({p["status"] for p in listed}, {"locked"})
        first = listed[0]
        self.assertEqual(first["id"], PID)
        self.assertEqual(first["title"], "Derive the Quadratic Formula")
        self.assertEqual(first["domain"], "algebra")
        self.assertEqual(first["missing"], [self.cur.meta(cid)["title"] for cid in REQUIRED])
        self.assertEqual((first["n_missing"], first["n_required"]), (3, 3))
        self.assertEqual(projects.available(self.state, self.cur, TODAY), [])

    def test_missing_lists_at_most_three_titles(self):
        for item in projects.listing(self.state, self.cur, TODAY):
            self.assertLessEqual(len(item["missing"]), projects.MISSING_SHOWN)
            self.assertGreaterEqual(item["n_missing"], len(item["missing"]))

    def test_opens_only_when_every_required_concept_is_completed(self):
        self.complete("alg_045")
        self.complete("alg_048")
        item = projects.listing(self.state, self.cur, TODAY)[0]
        self.assertEqual(item["status"], "locked")
        self.assertEqual(item["missing"], [self.cur.meta("alg_049")["title"]])
        self.assertEqual(projects.available(self.state, self.cur, TODAY), [])

        self.place("alg_049")   # a placed (seeded, unverified) concept counts as completed
        item = projects.listing(self.state, self.cur, TODAY)[0]
        self.assertEqual((item["status"], item["missing"], item["n_missing"]), ("available", [], 0))
        self.assertEqual([p["id"] for p in projects.available(self.state, self.cur, TODAY)], [PID])

    def test_a_concept_still_in_progress_keeps_the_project_locked(self):
        for cid in REQUIRED:
            self.complete(cid)
        self.update_row("alg_049", mastery=0.6)
        self.assertEqual(session.status(self.state, self.cur, "alg_049", TODAY)["status"], "in_progress")
        self.assertEqual(projects.listing(self.state, self.cur, TODAY)[0]["status"], "locked")

    def test_profile_is_passed_through(self):
        for cid in REQUIRED:
            self.complete(cid, on=-200, due=-150)   # long faded under the desktop app's rules
        self.assertEqual(projects.listing(self.state, self.cur, TODAY, "etta2")[0]["status"], "available")
        self.assertEqual(projects.listing(self.state, self.cur, TODAY, "exact")[0]["status"], "locked")


class BriefTest(HomeCase):
    def test_locked_project_has_no_brief(self):
        self.complete("alg_045")
        with self.assertRaises(EttaError) as caught:
            projects.brief(self.home, self.state, self.cur, PID, NOW)
        self.assertEqual(caught.exception.code, "E_PROJECT_LOCKED")
        self.assertIn(self.cur.meta("alg_048")["title"], caught.exception.message)
        self.assertNotIn(self.cur.meta("alg_045")["title"], caught.exception.message)
        self.assertTrue(caught.exception.fix)
        self.assertFalse(os.path.exists(self.path("projects")))

    def test_unknown_project(self):
        for call in (projects.brief, lambda *a: projects.record(*a[:4], dict(GOOD), a[4])):
            with self.assertRaises(EttaError) as caught:
                call(self.home, self.state, self.cur, "alg_proj_99", NOW)
            self.assertEqual(caught.exception.code, "E_UNKNOWN_PROJECT")

    def test_brief_is_written_for_an_open_project(self):
        for cid in REQUIRED:
            self.complete(cid)
        out = projects.brief(self.home, self.state, self.cur, PID, NOW)
        self.assertEqual(out["folder"], "projects/" + PID)
        self.assertEqual(out["brief_path"], "projects/%s/BRIEF.md" % PID)
        self.assertEqual(out["dirty"], [out["brief_path"]])
        self.assertEqual(out["status"], "available")
        self.assertEqual([c["id"] for c in out["required_concepts"]], list(REQUIRED))
        self.assertEqual(out["pass_score"], C.PROJECT_PASS_SCORE)

        text = self.read("projects", PID, "BRIEF.md")
        project = self.cur.project(PID)
        self.assertIn("# Project: Derive the Quadratic Formula", text)
        self.assertIn(project["description"], text)
        for objective in project["learning_objectives"]:
            self.assertIn("- " + objective, text)
        for cid in REQUIRED:
            self.assertIn(self.cur.meta(cid)["title"], text)
        self.assertIn("projects/%s/" % PID, text)
        self.assertIn("attach the files in the chat", text)
        self.assertIn("%d or more is a pass" % C.PROJECT_PASS_SCORE, text)

    def test_brief_changes_no_state(self):
        for cid in REQUIRED:
            self.complete(cid)
        self.save()
        before = self.saved_state()
        projects.brief(self.home, self.state, self.cur, PID, NOW)
        self.assertEqual(self.saved_state(), before)


@needs_gamify
class RecordTest(HomeCase):
    def setUp(self):
        super().setUp()
        self.finish_onboarding()
        for cid in REQUIRED:
            self.complete(cid)
        self.save()

    def record(self, **changes):
        return projects.record(self.home, self.state, self.cur, PID, result(**changes), NOW)

    def test_end_to_end_fail_then_pass(self):
        """locked -> available -> brief -> a failed attempt -> a pass that pays XP exactly once."""
        engine_before = self.engine_fields()
        xp_before = self.state["xp"]["total"]
        projects.brief(self.home, self.state, self.cur, PID, NOW)

        failed = self.record(score=55)
        self.assertFalse(failed["passed"])
        self.assertEqual((failed["status"], failed["score"], failed["attempts"]), ("submitted", 55, 1))
        self.assertEqual(failed["xp"], [])
        self.assertNotIn("level", failed)
        self.assertEqual(self.state["xp"]["total"], xp_before)
        self.assertEqual(self.state["xp"]["projects"], [])
        self.assertEqual(self.state["projects"][PID],
                         {"status": "submitted", "score": 55, "date": day(0), "attempts": 1})
        self.assertEqual(projects.listing(self.state, self.cur, TODAY)[0]["status"], "submitted")
        self.assertEqual([p["id"] for p in projects.available(self.state, self.cur, TODAY)], [PID])
        self.assertIn("not a pass yet", failed["say"])

        passed = self.record(score=82)
        self.assertTrue(passed["passed"])
        self.assertEqual((passed["status"], passed["score"], passed["attempts"]), ("passed", 82, 2))
        self.assertEqual([x["amount"] for x in passed["xp"]], [C.PROJECT_XP])
        self.assertEqual(self.state["xp"]["total"], xp_before + C.PROJECT_XP)
        self.assertEqual(self.state["xp"]["projects"], [PID])
        self.assertEqual(projects.available(self.state, self.cur, TODAY), [])
        self.assertEqual(projects.listing(self.state, self.cur, TODAY)[0]["status"], "passed")
        self.assertIn("+%d XP" % C.PROJECT_XP, passed["say"])

        again = self.record(score=95)
        self.assertEqual(again["xp"], [])
        self.assertEqual(self.state["xp"]["total"], xp_before + C.PROJECT_XP)
        self.assertEqual(self.state["xp"]["projects"], [PID])

        # Mastery, windows and schedules: not one concept moved.
        self.assertEqual(self.engine_fields(), engine_before)

    def test_patterns_land_in_the_concepts_mistakes(self):
        self.update_row("alg_048", mistakes=[{"date": day(-5), "q": "old", "a": "1", "correct": "2",
                                              "pattern": "older_one", "note": None}])
        self.record(score=55, patterns=[
            {"concept_id": "alg_048", "pattern": "sign_error", "note": "lost the minus under the root"},
            {"concept_id": "alg_045", "pattern": "skips <b>steps</b> `quickly`"}])
        mistakes = store.row(self.state, "alg_048")["mistakes"]
        self.assertEqual([m["pattern"] for m in mistakes], ["sign_error", "older_one"])   # newest first
        newest = mistakes[0]
        self.assertEqual(newest["date"], day(0))
        self.assertEqual(newest["q"], "Project: Derive the Quadratic Formula")
        self.assertEqual(newest["note"], "lost the minus under the root")
        self.assertIn("feedback-%s.md" % day(0), newest["correct"])
        self.assertEqual(set(newest), {"date", "q", "a", "correct", "pattern", "note"})
        other = store.row(self.state, "alg_045")["mistakes"][0]
        self.assertEqual(other["pattern"], "skips bsteps/b quickly")   # markup characters dropped
        self.assertIsNone(other["note"])
        self.assertEqual(store.row(self.state, "alg_049")["mistakes"], [])

    def test_mistakes_are_capped_and_long_text_is_clipped(self):
        patterns = [{"concept_id": "alg_048", "pattern": "p%d" % n, "note": "n" * 500} for n in range(8)]
        patterns.append({"concept_id": "alg_048", "pattern": "x" * 300})
        self.record(patterns=patterns)
        mistakes = store.row(self.state, "alg_048")["mistakes"]
        self.assertEqual(len(mistakes), C.MISTAKES_KEPT)
        for mistake in mistakes:
            self.assertLessEqual(len(mistake["pattern"]), C.ERROR_PATTERN_MAX_CHARS)
            self.assertLessEqual(len(mistake["note"] or ""), projects.MISTAKE_NOTE_MAX_CHARS)
        self.assertTrue(mistakes[-1]["note"].endswith("…"))

    def test_a_pattern_may_name_a_concept_outside_the_project(self):
        self.record(patterns=[{"concept_id": "alg_001", "pattern": "arithmetic_slip"}])
        row = store.row(self.state, "alg_001")
        self.assertEqual(row["mistakes"][0]["pattern"], "arithmetic_slip")
        self.assertEqual((row["attempts"], row["mastery"], row["window"], row["due"]), (0, 0.0, [], None))
        self.assertEqual(session.status(self.state, self.cur, "alg_001", TODAY)["status"], "available")

    def test_feedback_file(self):
        out = self.record(score=55, files=["/Users/ada/Desktop/derivation.pdf", "C:\\work\\notes.docx"])
        self.assertEqual(out["feedback_path"], "projects/%s/feedback-%s.md" % (PID, day(0)))
        text = self.read(*out["feedback_path"].split("/"))
        self.assertIn("# Feedback: Derive the Quadratic Formula", text)
        self.assertIn("Score: 55 out of 100 - Not passed yet", text)
        self.assertIn("pass mark %d" % C.PROJECT_PASS_SCORE, text)
        self.assertIn("A clear derivation with one slip.", text)
        self.assertIn("- Every step is justified", text)
        self.assertIn("- State the a != 0 condition", text)
        self.assertIn("%s: sign_error - lost the minus under the root" % self.cur.meta("alg_048")["title"], text)
        self.assertIn("- derivation.pdf", text)
        self.assertIn("- notes.docx", text)
        self.assertNotIn("Users", text)
        self.assertNotIn("C:", text)
        self.assertIn("Passed", self.read(*self.record(score=70)["feedback_path"].split("/")))

    def test_two_reviews_on_one_day_keep_both_files(self):
        first = self.record(score=40)
        second = self.record(score=75)
        self.assertNotEqual(first["feedback_path"], second["feedback_path"])
        self.assertIn("Score: 40", self.read(*first["feedback_path"].split("/")))
        self.assertIn("Score: 75", self.read(*second["feedback_path"].split("/")))

    def test_one_commit_with_the_event_and_dirty_paths(self):
        seq = self.state["seq"]
        out = self.record(files=["/home/ada/secret/derivation.pdf"])
        self.assertEqual(self.state["seq"], seq + 1)
        event = self.events()[-1]
        self.assertEqual(event["type"], "project_record")
        self.assertEqual(event["payload"]["project"], PID)
        self.assertEqual(event["payload"]["score"], 82)
        self.assertTrue(event["payload"]["passed"])
        self.assertEqual(event["payload"]["files"], ["derivation.pdf"])
        self.assertEqual(event["payload"]["patterns"], [{"concept_id": "alg_048", "pattern": "sign_error"}])
        self.assertEqual(out["dirty"][0], out["feedback_path"])
        self.assertIn("state.json", out["dirty"])
        self.assertTrue(any(path.startswith("history/") for path in out["dirty"]))
        for path in out["dirty"]:
            self.assertTrue(os.path.isfile(self.path(*path.split("/"))), path)
        # What is on disk is what is in memory.
        saved = self.saved_state()
        self.assertEqual(saved["projects"], self.state["projects"])
        self.assertEqual(saved["xp"], self.state["xp"])
        self.assertEqual(saved["concepts"], self.state["concepts"])

    def test_pass_mark_and_rounding(self):
        self.assertFalse(self.record(score=C.PROJECT_PASS_SCORE - 1)["passed"])
        out = self.record(score=C.PROJECT_PASS_SCORE - 0.5)   # shown as 70, so it counts as 70
        self.assertEqual((out["score"], out["passed"]), (C.PROJECT_PASS_SCORE, True))

    def test_a_pass_stays_a_pass_and_keeps_the_best_score(self):
        self.record(score=90)
        later = self.record(score=60)
        self.assertFalse(later["passed"])          # this attempt
        self.assertEqual(later["status"], "passed")  # the project
        self.assertEqual(self.state["projects"][PID]["score"], 90)
        self.assertEqual(self.state["projects"][PID]["attempts"], 2)

    def test_level_is_reported_only_when_it_changes(self):
        self.state["xp"]["total"] = C.LEVEL_STEP - 10
        out = self.record(score=82)
        self.assertEqual(out["level"]["level"], 2)
        self.assertNotIn("level", self.record(score=85))

    def test_recording_counts_as_a_study_day(self):
        self.assertIsNone(self.state["streak"]["last_active"])
        self.record(score=30)
        self.assertEqual(self.state["streak"], {"current": 1, "longest": 1, "last_active": day(0)})

    def test_bad_results_are_refused_before_anything_is_written(self):
        bad = [
            "not an object",
            result(score=0.82),
            result(score=120),
            result(score=-1),
            result(score="82"),
            result(score=True),
            result(score=float("nan")),
            result(summary="   "),
            result(strengths="good"),
            result(files=[1, 2]),
            result(patterns={"concept_id": "alg_048"}),
            result(patterns=["sign_error"]),
            result(patterns=[{"concept_id": "nope_999", "pattern": "x"}]),
            result(patterns=[{"concept_id": "alg_048", "pattern": "<>`"}]),
        ]
        before = self.saved_state()
        memory = dict(self.state["projects"]), dict(self.state["concepts"]), dict(self.state["xp"])
        for item in bad:
            with self.assertRaises(EttaError, msg=repr(item)) as caught:
                projects.record(self.home, self.state, self.cur, PID, item, NOW)
            self.assertEqual(caught.exception.code, "E_BAD_RESULT", repr(item))
            self.assertTrue(caught.exception.fix)
        self.assertEqual(self.saved_state(), before)
        self.assertEqual((self.state["projects"], self.state["concepts"], self.state["xp"]), memory)
        self.assertFalse(os.path.exists(self.path("projects", PID)))

    def test_every_problem_is_listed_at_once(self):
        with self.assertRaises(EttaError) as caught:
            self.record(score=500, summary="", patterns=[{"concept_id": "nope_999", "pattern": "x"}])
        for expected in ("score", "summary", "nope_999"):
            self.assertIn(expected, caught.exception.message)

    def test_optional_parts_may_be_left_out(self):
        out = projects.record(self.home, self.state, self.cur, PID, {"score": 71, "summary": "Fine."}, NOW)
        self.assertTrue(out["passed"])
        self.assertEqual(out["patterns_recorded"], 0)
        text = self.read(*out["feedback_path"].split("/"))
        for heading in ("Strengths", "To improve", "Patterns to watch", "Files reviewed"):
            self.assertNotIn(heading, text)

    def test_a_locked_project_cannot_be_recorded(self):
        self.update_row("alg_049", mastery=0.5)   # no longer completed
        with self.assertRaises(EttaError) as caught:
            self.record()
        self.assertEqual(caught.exception.code, "E_PROJECT_LOCKED")
        self.assertNotIn(PID, self.state["projects"])

    def test_a_submitted_project_stays_open_if_a_concept_slips(self):
        self.record(score=40)
        self.update_row("alg_049", mastery=0.5)
        item = projects.listing(self.state, self.cur, TODAY)[0]
        self.assertEqual((item["status"], item["n_missing"]), ("submitted", 1))
        self.assertEqual(projects.available(self.state, self.cur, TODAY), [])
        self.assertTrue(self.record(score=80)["passed"])   # work already under way can still be resubmitted


if __name__ == "__main__":
    unittest.main()
