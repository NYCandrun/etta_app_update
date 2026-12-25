"""projects.py: what is open, what a change unlocks, the brief, and recording an
evaluation (feedback file, corrections and next steps, the submissions journal,
XP and badges). Runs on the small curriculum of test_surfaces_support:

    alg_proj_01  "Model a Line"       needs alg_004 Linear Equations, alg_005 Inequalities
    trig_proj_01 "Measure a Tree"     needs trig_002 Sine and Cosine
    calc1_proj_01 "Area Under a Curve" needs calc1_002 Integrals
"""

import copy
import os
import unittest

import _paths  # noqa: F401  (every test finds the skill through _paths; the support module uses it)
from test_surfaces_support import NOW, SmallHomeCase, TODAY, day

from ettalib import constants as C
from ettalib import dashboard, projects, session, status, store
from ettalib.errors import EttaError

PID = "alg_proj_01"
TITLE = "Model a Line"
REQUIRED = ("alg_004", "alg_005")
GOOD = {"score": 82, "summary": "A clear model with one slip.",
        "strengths": ["Every step is justified"], "improvements": ["State the domain of the model"],
        "patterns": [{"concept_id": "alg_005", "pattern": "sign_error", "note": "flipped the inequality"}],
        "files": ["model.pdf"]}


def result(**changes):
    out = copy.deepcopy(GOOD)
    out.update(changes)
    return out


class ListingTest(SmallHomeCase):
    def test_every_project_is_listed_and_locked_for_a_new_learner(self):
        listed = projects.listing(self.state, self.cur, TODAY)
        self.assertEqual([p["id"] for p in listed], list(self.cur.projects()))
        self.assertEqual([p["id"] for p in listed], [PID, "trig_proj_01", "calc1_proj_01"])
        self.assertEqual({p["status"] for p in listed}, {"locked"})
        first = listed[0]
        self.assertEqual((first["id"], first["title"], first["domain"]), (PID, TITLE, "algebra"))
        self.assertEqual(first["missing"], ["Linear Equations", "Inequalities"])
        self.assertEqual((first["n_missing"], first["n_required"]), (2, 2))
        self.assertEqual(projects.available(self.state, self.cur, TODAY), [])
        self.assertEqual(projects.available_ids(self.state, self.cur, TODAY), set())

    def test_missing_lists_a_few_titles_and_counts_the_rest(self):
        for item in projects.listing(self.state, self.cur, TODAY):
            self.assertLessEqual(len(item["missing"]), projects.MISSING_SHOWN)
            self.assertGreaterEqual(item["n_missing"], len(item["missing"]))

    def test_to_learn_counts_the_prerequisites_still_ahead_as_well(self):
        # Model a Line needs Linear Equations and Inequalities, which rest on Order of Operations
        # and Real Numbers.
        listed = projects.listing(self.state, self.cur, TODAY)
        for item in listed:
            self.assertGreaterEqual(item["n_to_learn"], item["n_missing"], item["id"])
        self.assertEqual(listed[0]["n_to_learn"], 4)
        # Measure a Tree rests on the whole algebra course as well.
        on_the_way = set(self.cur.ancestors("trig_002")) | {"trig_002"}
        self.assertEqual(listed[1]["n_to_learn"], len(on_the_way))

    def test_to_learn_leaves_out_what_is_already_held(self):
        self.complete("alg_001")
        item = projects.listing(self.state, self.cur, TODAY)[0]
        self.assertEqual((item["n_missing"], item["n_to_learn"]), (2, 3))
        self.place("alg_002")       # a placed concept is held
        item = projects.listing(self.state, self.cur, TODAY)[0]
        self.assertEqual((item["n_missing"], item["n_to_learn"]), (2, 2))
        for cid in REQUIRED:
            self.complete(cid)
        item = projects.listing(self.state, self.cur, TODAY)[0]
        self.assertEqual((item["n_missing"], item["n_to_learn"]), (0, 0))

    def test_opens_only_when_every_required_concept_is_completed(self):
        self.complete("alg_004")
        item = projects.listing(self.state, self.cur, TODAY)[0]
        self.assertEqual((item["status"], item["missing"]), ("locked", ["Inequalities"]))
        self.assertEqual(projects.available(self.state, self.cur, TODAY), [])

        self.place("alg_005")   # a placed (seeded, unverified) concept counts as completed
        item = projects.listing(self.state, self.cur, TODAY)[0]
        self.assertEqual((item["status"], item["missing"], item["n_missing"]), ("available", [], 0))
        self.assertEqual([p["id"] for p in projects.available(self.state, self.cur, TODAY)], [PID])
        self.assertEqual(projects.available_ids(self.state, self.cur, TODAY), {PID})

    def test_a_concept_still_in_progress_keeps_the_project_locked(self):
        for cid in REQUIRED:
            self.complete(cid)
        self.update_row("alg_005", mastery=0.6)
        self.assertEqual(session.status(self.state, self.cur, "alg_005", TODAY)["status"], "in_progress")
        self.assertEqual(projects.listing(self.state, self.cur, TODAY)[0]["status"], "locked")

class UnlockedByTest(SmallHomeCase):
    def test_a_change_that_completes_the_last_required_concept_unlocks_the_project(self):
        self.complete("alg_004")
        before = projects.available_ids(self.state, self.cur, TODAY)
        self.complete("alg_005")
        self.assertEqual(projects.unlocked_by(before, self.state, self.cur, TODAY), [{"id": PID, "title": TITLE}])

    def test_before_may_be_a_list_or_the_earlier_state(self):
        earlier = copy.deepcopy(self.state)
        for cid in REQUIRED:
            self.complete(cid)
        self.place("trig_002")
        want = [{"id": PID, "title": TITLE}, {"id": "trig_proj_01", "title": "Measure a Tree"}]
        self.assertEqual(projects.unlocked_by([], self.state, self.cur, TODAY), want)
        self.assertEqual(projects.unlocked_by(earlier, self.state, self.cur, TODAY), want)
        self.assertEqual(projects.unlocked_by(None, self.state, self.cur, TODAY), want)

    def test_nothing_new_is_nothing_unlocked(self):
        for cid in REQUIRED:
            self.complete(cid)
        before = projects.available_ids(self.state, self.cur, TODAY)
        self.complete("alg_001")
        self.assertEqual(projects.unlocked_by(before, self.state, self.cur, TODAY), [])

    def test_a_project_already_handed_out_is_not_called_new_when_its_topic_is_back(self):
        for cid in REQUIRED:
            self.complete(cid)
        projects.brief(self.home, self.state, self.cur, PID, NOW)
        self.update_row("alg_005", mastery=0.6)
        before = projects.available_ids(self.state, self.cur, TODAY)
        self.complete("alg_005")
        self.assertEqual(projects.unlocked_by(before, self.state, self.cur, TODAY, self.home), [])
        self.assertEqual([item["id"] for item in projects.unlocked_by(before, self.state, self.cur, TODAY)], [PID])

    def test_unlocked_by_only_reads(self):
        for cid in REQUIRED:
            self.complete(cid)
        snapshot = copy.deepcopy(self.state)
        projects.unlocked_by(set(), self.state, self.cur, TODAY)
        self.assertEqual(self.state, snapshot)


class BriefTest(SmallHomeCase):
    def test_locked_project_has_no_brief(self):
        self.complete("alg_004")
        with self.assertRaises(EttaError) as caught:
            projects.brief(self.home, self.state, self.cur, PID, NOW)
        self.assertEqual(caught.exception.code, "E_PROJECT_LOCKED")
        self.assertIn("Inequalities", caught.exception.message)
        self.assertNotIn("Linear Equations", caught.exception.message)
        self.assertTrue(caught.exception.fix)
        self.assertFalse(os.path.exists(self.path("projects")))

    def test_unknown_project(self):
        for call in (projects.brief, lambda *a: projects.record(*a[:4], result(), a[4])):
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
        self.assertEqual(out["required_concepts"], [{"id": "alg_004", "title": "Linear Equations"},
                                                    {"id": "alg_005", "title": "Inequalities"}])
        self.assertEqual(out["pass_score"], C.PROJECT_PASS_SCORE)

        text = self.read("projects", PID, "BRIEF.md")
        project = self.cur.project(PID)
        self.assertIn("# Project: " + TITLE, text)
        self.assertIn(project["description"], text)
        for objective in project["learning_objectives"]:
            self.assertIn("- " + objective, text)
        self.assertIn("- Linear Equations (alg_004)", text)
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


class RecordCase(SmallHomeCase):
    def setUp(self):
        super().setUp()
        self.finish_onboarding()
        for cid in REQUIRED:
            self.complete(cid)
        self.save()

    def record(self, **changes):
        return projects.record(self.home, self.state, self.cur, PID, result(**changes), NOW)

    def feedback(self, out):
        return self.read(*out["feedback_path"].split("/"))


class RecordTest(RecordCase):
    def test_end_to_end_fail_then_pass(self):
        """A project goes from locked to available, then its brief, a failed attempt, and a pass
        that pays XP exactly once."""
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
        record = self.state["projects"][PID]
        self.assertEqual({k: record[k] for k in ("status", "score", "date", "attempts")},
                         {"status": "submitted", "score": 55, "date": day(0), "attempts": 1})
        self.assertEqual(projects.listing(self.state, self.cur, TODAY)[0]["status"], "submitted")
        self.assertEqual([p["id"] for p in projects.available(self.state, self.cur, TODAY)], [PID])
        self.assertIn("not a pass yet", failed["say"])

        passed = self.record(score=82)
        self.assertTrue(passed["passed"])
        self.assertEqual((passed["status"], passed["score"], passed["attempts"]), ("passed", 82, 2))
        self.assertEqual([x["amount"] for x in passed["xp"]], [C.PROJECT_XP])
        self.assertEqual(self.state["xp"]["total"], xp_before + C.PROJECT_XP)
        self.assertEqual(self.state["xp"]["by_day"], {day(0): C.PROJECT_XP})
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
        self.update_row("alg_005", mistakes=[{"date": day(-5), "q": "old", "a": "1", "correct": "2",
                                              "pattern": "older_one", "note": None}])
        self.record(score=55, patterns=[
            {"concept_id": "alg_005", "pattern": "sign_error", "note": "flipped the inequality"},
            {"concept_id": "alg_004", "pattern": "skips <b>steps</b> `quickly`"}])
        mistakes = store.row(self.state, "alg_005")["mistakes"]
        self.assertEqual([m["pattern"] for m in mistakes], ["sign_error", "older_one"])   # newest first
        newest = mistakes[0]
        self.assertEqual(newest["date"], day(0))
        self.assertEqual(newest["q"], "Project: " + TITLE)
        self.assertEqual(newest["note"], "flipped the inequality")
        self.assertIn("feedback-%s.md" % day(0), newest["correct"])
        self.assertEqual(set(newest), {"date", "q", "a", "correct", "pattern", "note"})
        other = store.row(self.state, "alg_004")["mistakes"][0]
        self.assertEqual(other["pattern"], "skips bsteps/b quickly")   # markup characters dropped
        self.assertIsNone(other["note"])

    def test_mistakes_are_capped_and_long_text_is_clipped(self):
        patterns = [{"concept_id": "alg_005", "pattern": "p%d" % n, "note": "n" * 500} for n in range(8)]
        patterns.append({"concept_id": "alg_005", "pattern": "x" * 300})
        self.record(patterns=patterns)
        mistakes = store.row(self.state, "alg_005")["mistakes"]
        self.assertEqual(len(mistakes), C.MISTAKES_KEPT)
        for mistake in mistakes:
            self.assertLessEqual(len(mistake["pattern"]), C.ERROR_PATTERN_MAX_CHARS)
            self.assertLessEqual(len(mistake["note"] or ""), C.MISTAKE_NOTE_MAX_CHARS)
        self.assertTrue(mistakes[-1]["note"].endswith("\u2026"))

    def test_a_pattern_may_name_a_concept_outside_the_project(self):
        self.record(patterns=[{"concept_id": "alg_001", "pattern": "arithmetic_slip"}])
        row = store.row(self.state, "alg_001")
        self.assertEqual(row["mistakes"][0]["pattern"], "arithmetic_slip")
        self.assertEqual((row["attempts"], row["mastery"], row["window"], row["due"]), (0, 0.0, [], None))
        self.assertEqual(session.status(self.state, self.cur, "alg_001", TODAY)["status"], "available")

    def test_feedback_file(self):
        out = self.record(score=55, files=["/Users/someone/Desktop/model.pdf", "C:\\work\\notes.docx"])
        self.assertEqual(out["feedback_path"], "projects/%s/feedback-%s.md" % (PID, day(0)))
        text = self.feedback(out)
        self.assertIn("# Feedback: " + TITLE, text)
        self.assertIn("Score: 55 out of 100 - Not passed yet", text)
        self.assertIn("passing score %d" % C.PROJECT_PASS_SCORE, text)
        self.assertIn("A clear model with one slip.", text)
        self.assertIn("- Every step is justified", text)
        self.assertIn("- State the domain of the model", text)
        self.assertIn("- Inequalities: sign_error - flipped the inequality", text)
        self.assertIn("- model.pdf", text)
        self.assertIn("- notes.docx", text)
        self.assertNotIn("Users", text)
        self.assertNotIn("C:", text)
        self.assertIn("Passed", self.feedback(self.record(score=70)))

    def test_feedback_names_the_earlier_concepts_the_project_used(self):
        text = self.feedback(self.record())
        section = text.split("## Earlier concepts this project used\n\n", 1)[1]
        self.assertTrue(section.startswith("- Linear Equations\n- Inequalities\n"))

    def test_two_reviews_on_one_day_keep_both_files(self):
        first = self.record(score=40)
        second = self.record(score=75)
        self.assertNotEqual(first["feedback_path"], second["feedback_path"])
        self.assertIn("Score: 40", self.feedback(first))
        self.assertIn("Score: 75", self.feedback(second))

    def test_one_commit_with_the_event_and_dirty_paths(self):
        seq = self.state["seq"]
        out = self.record(files=["/home/someone/private/model.pdf"])
        self.assertEqual(self.state["seq"], seq + 1)
        event = self.events()[-1]
        self.assertEqual(event["type"], "project_record")
        self.assertEqual((event["payload"]["project"], event["payload"]["score"], event["payload"]["passed"]),
                         (PID, 82, True))
        self.assertEqual(event["payload"]["files"], ["model.pdf"])
        self.assertEqual(event["payload"]["patterns"], [{"concept_id": "alg_005", "pattern": "sign_error"}])
        self.assertEqual(out["dirty"][0], out["feedback_path"])
        self.assertIn("state.json", out["dirty"])
        self.assertTrue(any(path.startswith("history/") for path in out["dirty"]))
        for path in out["dirty"]:
            self.assertTrue(os.path.isfile(self.path(*path.split("/"))), path)
        saved = self.saved_state()
        self.assertEqual(saved["projects"], self.state["projects"])
        self.assertEqual(saved["xp"], self.state["xp"])
        self.assertEqual(saved["concepts"], self.state["concepts"])
        self.assertEqual(saved["badges"], self.state["badges"])

    def test_pass_mark_and_rounding(self):
        self.assertFalse(self.record(score=C.PROJECT_PASS_SCORE - 1)["passed"])
        out = self.record(score=C.PROJECT_PASS_SCORE - 0.5)   # shown as the passing score, so it counts
        self.assertEqual((out["score"], out["passed"]), (C.PROJECT_PASS_SCORE, True))

    def test_a_pass_stays_a_pass_and_keeps_the_best_score(self):
        self.record(score=90)
        later = self.record(score=60)
        self.assertFalse(later["passed"])            # this attempt
        self.assertEqual(later["status"], "passed")  # the project
        self.assertEqual((self.state["projects"][PID]["score"], self.state["projects"][PID]["attempts"]), (90, 2))
        stays = "the project stays passed, with 90 as its best score"
        for text in (later["say"], self.feedback(later), self.record(score=60)["say"]):   # the last: sent again
            self.assertIn(stays, text)
            self.assertNotIn("not a pass yet", text)
            self.assertNotIn("Not passed yet", text)

    def test_an_unknown_key_is_refused_so_that_no_part_of_a_review_is_lost(self):
        with self.assertRaises(EttaError) as caught:
            self.record(next_step=["Redo step 2"], corections=[])
        self.assertEqual(caught.exception.code, "E_BAD_RESULT")
        for key in ("next_step", "corections"):
            self.assertIn('unknown key "%s"' % key, caught.exception.message)
        self.assertNotIn(PID, self.state["projects"])
        with store.replay_origin(NOW):   # from a newer Etta: what this one knows is kept
            self.assertTrue(self.record(next_step=["Redo step 2"])["passed"])

    def test_level_is_reported_only_when_it_changes(self):
        self.state["xp"]["total"] = C.LEVEL_STEP - 10
        out = self.record(score=82)
        self.assertEqual(out["level"]["level"], 2)
        self.assertNotIn("level", self.record(score=85))

    def test_a_first_pass_that_stays_on_the_level_reports_none(self):
        # The level object holds the XP into the level: compared whole, it changed at every first pass.
        out = self.record(score=82)
        self.assertEqual([grant["amount"] for grant in out["xp"]], [C.PROJECT_XP])
        self.assertNotIn("level", out)

    def test_recording_counts_as_a_study_day(self):
        self.assertIsNone(self.state["streak"]["last_active"])
        self.record(score=30)
        # The streak also keeps the study day before the last one (none yet on a first day).
        self.assertEqual(self.state["streak"], {"current": 1, "longest": 1, "last_active": day(0),
                                                "previous_active": None})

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
            result(patterns={"concept_id": "alg_005"}),
            result(patterns=["sign_error"]),
            result(patterns=[{"concept_id": "nope_999", "pattern": "x"}]),
            result(patterns=[{"concept_id": "alg_005", "pattern": "<>`"}]),
            result(next_steps="practice more"),
            result(next_steps=["one", 2]),
            result(next_steps=["one", "two", "three", "four"]),
            result(corrections={"wrong": "a", "right": "b"}),
            result(corrections=["a should be b"]),
            result(corrections=[{"where": "step 2", "wrong": "x = 3"}]),
            result(corrections=[{"wrong": "  ", "right": "x = 3"}]),
            result(corrections=[{"wrong": 3, "right": "x = 3"}]),
        ]
        before = self.saved_state()
        memory = copy.deepcopy((self.state["projects"], self.state["concepts"], self.state["xp"]))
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
            self.record(score=500, summary="", patterns=[{"concept_id": "nope_999", "pattern": "x"}],
                        next_steps=["a", "b", "c", "d"], corrections=[{"wrong": "x"}])
        for expected in ("score", "summary", "nope_999", "next_steps", "corrections[1]"):
            self.assertIn(expected, caught.exception.message)
        self.assertIn("next_steps", caught.exception.fix)
        self.assertIn("corrections", caught.exception.fix)

    def test_optional_parts_may_be_left_out(self):
        out = projects.record(self.home, self.state, self.cur, PID, {"score": 71, "summary": "Fine."}, NOW)
        self.assertTrue(out["passed"])
        self.assertEqual(out["patterns_recorded"], 0)
        text = self.feedback(out)
        for heading in ("Strengths", "To improve", "Patterns to watch", "Files reviewed", "Corrections",
                        "Next steps"):
            self.assertNotIn("## " + heading, text)
        self.assertNotIn("headline", self.state["projects"][PID]["submissions"][0])

    def test_finished_work_is_recorded_though_a_concept_has_slipped(self):
        # `brief` refuses a locked project, before the work. Refusing the review lost work already done.
        self.update_row("alg_005", mastery=0.5)
        self.assertTrue(self.record(score=86)["passed"])

    def test_a_project_handed_out_stays_open_if_a_concept_slips_before_its_first_review(self):
        projects.brief(self.home, self.state, self.cur, PID, NOW)
        self.update_row("alg_005", mastery=0.5)
        item = projects.listing(self.state, self.cur, TODAY, self.home)[0]
        self.assertEqual((item["status"], item["n_missing"]), ("available", 1))
        self.assertEqual(projects.available(self.state, self.cur, TODAY), [])   # nothing to offer anew
        # Every page the learner sees agrees with `project list` that the work can still be handed in.
        opened = [{"id": PID, "title": item["title"]}]
        self.assertEqual(status.payload(self.home, self.state, self.cur, TODAY, NOW)["projects_available"], opened)
        view = dashboard._gather(self.home, self.state, self.cur, TODAY, NOW)
        shown = [each for each in view["projects"] if each["id"] == PID][0]
        self.assertEqual((shown["status"], dashboard._project_notes(shown)), ("available", []),
                         "open, and not \"needs\" the topic that slipped")
        self.assertEqual(projects.brief(self.home, self.state, self.cur, PID, NOW)["status"], "available")
        self.assertTrue(self.record(score=86)["passed"])

    def test_a_submitted_project_stays_open_if_a_concept_slips(self):
        self.record(score=40)
        self.update_row("alg_005", mastery=0.5)
        item = projects.listing(self.state, self.cur, TODAY)[0]
        self.assertEqual((item["status"], item["n_missing"]), ("submitted", 1))
        self.assertEqual(projects.available(self.state, self.cur, TODAY), [item])
        self.assertTrue(self.record(score=80)["passed"])   # work already under way can still be resubmitted


class CorrectionsAndNextStepsTest(RecordCase):
    def test_corrections_and_next_steps_are_written_to_the_feedback(self):
        out = self.record(
            corrections=[{"where": "Step 2", "wrong": "y = 2x + 3 has slope 3", "right": "its slope is 2"},
                         {"wrong": "  x  <  4 ", "right": "x > 4 after dividing by -1"}],
            next_steps=["Redo step 2 with the slope from the equation", "Check the model against two points"])
        text = self.feedback(out)
        self.assertIn("## Corrections\n\n"
                      "- **Step 2:** you wrote y = 2x + 3 has slope 3; it should be its slope is 2\n"
                      "- you wrote x < 4; it should be x > 4 after dividing by -1\n", text)
        self.assertIn("## Next steps\n\n"
                      "1. Redo step 2 with the slope from the equation\n"
                      "2. Check the model against two points\n", text)

    def test_a_missing_where_may_be_null(self):
        out = self.record(corrections=[{"where": None, "wrong": "a", "right": "b"}])
        self.assertIn("- you wrote a; it should be b", self.feedback(out))

    def test_exactly_the_most_next_steps_allowed(self):
        steps = ["step %d" % n for n in range(1, projects.NEXT_STEPS_MAX + 1)]
        out = self.record(next_steps=steps)
        self.assertIn("%d. step %d" % (projects.NEXT_STEPS_MAX, projects.NEXT_STEPS_MAX), self.feedback(out))

    def test_long_corrections_are_clipped_and_more_than_the_limit_refused(self):
        # More corrections than a result may carry were once cut without a word; now the result is
        # refused, as too many next steps are, so the saved feedback never holds less than was said.
        fixes = [{"where": "w" * 600, "wrong": "x" * 600, "right": "y"} for _ in range(projects.LIST_MAX_ITEMS + 3)]
        with self.assertRaises(EttaError) as caught:
            self.record(corrections=fixes)
        self.assertEqual(caught.exception.code, "E_BAD_RESULT")
        self.assertIn("corrections has %d entries; give at most %d"
                      % (projects.LIST_MAX_ITEMS + 3, projects.LIST_MAX_ITEMS), caught.exception.message)
        self.assertFalse(os.path.exists(self.path("projects", PID)))
        text = self.feedback(self.record(corrections=fixes[:projects.LIST_MAX_ITEMS]))
        self.assertEqual(text.count("; it should be y"), projects.LIST_MAX_ITEMS)
        self.assertNotIn("x" * projects.LINE_MAX_CHARS, text)


class SubmissionsJournalTest(RecordCase):
    def test_each_submission_is_kept_newest_first(self):
        self.record(score=55)
        self.record(score=82, strengths=[])
        journal = self.state["projects"][PID]["submissions"]
        # C415: this test once required these four or five fields and no other. An entry now
        # also keeps the digest of its review's result, by which the review sent again is known.
        self.assertEqual([{key: value for key, value in entry.items() if key != "digest"} for entry in journal], [
            {"date": day(0), "score": 82, "status": "pass", "feedback": "feedback-%s-2.md" % day(0)},
            {"date": day(0), "score": 55, "status": "revise", "feedback": "feedback-%s.md" % day(0),
             "headline": "Every step is justified"},
        ])
        for entry in journal:
            self.assertRegex(entry["digest"], r"^[0-9a-f]{64}$")
        self.assertNotEqual(journal[0]["digest"], journal[1]["digest"])
        self.assertEqual(self.saved_state()["projects"][PID]["submissions"], journal)

    def test_the_journal_is_capped(self):
        for n in range(C.SUBMISSIONS_KEPT + 2):
            self.record(score=50 + n)
        record = self.state["projects"][PID]
        self.assertEqual(len(record["submissions"]), C.SUBMISSIONS_KEPT)
        self.assertEqual(record["submissions"][0]["score"], 50 + C.SUBMISSIONS_KEPT + 1)
        self.assertEqual(record["attempts"], C.SUBMISSIONS_KEPT + 2)

    def test_the_headline_is_clipped(self):
        self.record(strengths=["s" * 500])
        headline = self.state["projects"][PID]["submissions"][0]["headline"]
        self.assertEqual(len(headline), projects.HEADLINE_MAX_CHARS)
        self.assertTrue(headline.endswith("\u2026"))

    def test_a_record_saved_before_the_journal_existed_gains_one(self):
        self.state["projects"] = {PID: {"status": "submitted", "score": 40, "date": day(-3), "attempts": 1}}
        self.save()
        self.state = store.load(self.home)
        self.record(score=75)
        record = self.state["projects"][PID]
        self.assertEqual((record["attempts"], record["status"], record["score"]), (2, "passed", 75))
        self.assertEqual([s["score"] for s in record["submissions"]], [75])


class ProjectBadgeTest(RecordCase):
    def setUp(self):
        super().setUp()
        from ettalib import gamify
        gamify.check_badges(self.state, self.cur, TODAY)   # what the earlier quizzes already earned
        self.earlier = dict(self.state["badges"])

    def test_the_first_pass_earns_the_first_project_badge(self):
        failed = self.record(score=40)
        self.assertNotIn("badges", failed)
        passed = self.record(score=90)
        self.assertEqual([badge["id"] for badge in passed["badges"]], ["first_project"])
        self.assertEqual(passed["badges"][0]["earned"], day(0))
        self.assertEqual(self.events()[-1]["payload"]["badges"], ["first_project"])
        self.assertEqual(self.saved_state()["badges"], dict(self.earlier, first_project=day(0)))
        self.assertNotIn("badges", self.record(score=95))


if __name__ == "__main__":
    unittest.main()
