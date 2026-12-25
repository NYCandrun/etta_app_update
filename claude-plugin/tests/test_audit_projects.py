"""Faults an outside audit found in projects, curriculum checks and charts, each with the
test that fails on the code as it was.

Projects (ettalib/projects.py, references/extras.md, agents/project-reviewer.md):
- a review never writes over an earlier review's files, even when the learner's date comes
  round again after a change of time zone (dates A, B, A), and a replay of those reviews
  reads each one's own result;
- what a brief says the learner is given is provided by the tutor: the brief says so, the
  tutor's and the reviewer's instructions say how, and every shipped brief that depends on
  such material calls it supplied or given;
- a project score is a whole number;
- a result with more than the most entries a list may carry is refused, not cut short, and
  the instructions no longer say the journal keeps every submission.

Curriculum data (ettalib/curriculum.py, ettalib/placement.py):
- `validate` reports a project with no title, description or objectives, and an index whose
  concepts or projects are listed in another order than the domain files;
- the placement plan refuses a min_rung that is not a rung of the ladder.

Charts (ettalib/chart.py, references/charts.md):
- a bar chart whose series disagree about the x of a bar is reported (a warning in a lesson
  chart, an error in a quiz figure);
- neighboring ticks of a large or tiny axis no longer share one label.

Standard library only.
"""

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from unittest import mock

import _paths
from test_cli import CliCase
from test_quizflow_support import CUR as REPLAY_CUR
from test_surfaces_projects import PID as SMALL_PID
from test_surfaces_projects import RecordCase
from test_surfaces_support import NOW as SMALL_NOW
from test_surfaces_support import SmallHomeCase, day, small_curriculum_files
from test_sync_replay import PID as REPLAY_PID
from test_sync_replay import RESULT as REPLAY_RESULT
from test_sync_replay import ReplayCase, at

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

import etta  # noqa: E402
from ettalib import chart, curriculum, placement, projects, store
from ettalib import constants as C
from ettalib.errors import EttaError

CUR = curriculum.default()
REFERENCES = os.path.join(_paths.SKILL_DIR, "references")
AGENTS = os.path.join(_paths.PLUGIN_DIR, "agents")

# Shipped projects whose brief depends on data or formulas that the tutor provides.
SUPPLIED = ("astro_proj_01", "astro_proj_03", "astro_proj_04", "astro_proj_05", "astro_proj_06",
            "astro_proj_07", "astro_proj_08", "astro_proj_09", "precalc_proj_01", "linalg_proj_03")


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as handle:
        return handle.read()


def project_events(home):
    """Every project_record event of a folder, oldest first."""
    events = []
    for path in store.history_paths(home):
        events.extend(event for event in store.events_in(path) if event["type"] == "project_record")
    return sorted(events, key=lambda event: event["seq"])


# --- C1: a review never writes over an earlier review's files ---------------------------------

class ReviewFilesOnTheCommandLine(CliCase):
    """`project record` on the shipped curriculum, with the learner's date going A, B, A."""

    PID = "alg_proj_01"

    def open_project(self):
        self.init(now="2026-01-01T15:00:00Z")
        self.etta("placement", "skip", now="2026-01-01T15:01:00Z")
        state = self.state()
        for cid in CUR.projects()[self.PID]["req"]:
            store.set_row(state, cid, dict(store.row(state, cid), attempts=1, mastery=0.9, due="2026-03-01",
                                           last_attempt="2025-12-30", last_correct="2025-12-30"))
        store.commit(self.home, state, "test_setup", {}, datetime(2026, 1, 1, 15, 2, tzinfo=timezone.utc))

    def review(self, now, score, code=0, **more):
        body = dict({"score": score, "summary": "The review that scored %d." % score,
                     "strengths": ["Noted on the review that scored %d" % score]}, **more)
        return self.etta("project", "record", self.PID, "--file", self.write("result.json", body),
                         now=now, code=code)

    def test_dates_a_b_a_keep_three_pairs_of_files(self):
        self.open_project()
        first = self.review("2026-01-02T00:30:00Z", 55)                 # January 2 where days are counted
        self.etta("set", "utc_offset_minutes", "-300", now="2026-01-02T00:40:00Z")
        second = self.review("2026-01-02T01:00:00Z", 62)                # January 1 again, five hours behind
        third = self.review("2026-01-02T14:00:00Z", 81)                 # the morning of January 2
        replies = (first, second, third)
        self.assertEqual(first["feedback_path"], "projects/%s/feedback-2026-01-02.md" % self.PID)
        self.assertEqual(second["feedback_path"], "projects/%s/feedback-2026-01-01.md" % self.PID)
        self.assertEqual(third["feedback_path"], "projects/%s/feedback-2026-01-02-3.md" % self.PID)
        for key in ("feedback_path", "evaluation_path"):
            self.assertEqual(len(set(reply[key] for reply in replies)), 3, key)
        for reply, score in zip(replies, (55, 62, 81)):
            self.assertIn("**Score: %d out of 100" % score, self.read(reply["feedback_path"]))
            kept = json.loads(self.read(reply["evaluation_path"]))
            self.assertEqual((kept["result"]["score"], kept["feedback"]),
                             (score, os.path.basename(reply["feedback_path"])))
        self.assertEqual([entry["attempt"] for entry in
                          (json.loads(self.read(reply["evaluation_path"])) for reply in replies)], [1, 2, 3])

        # The journal names a different file for each review, and so does the history: what a
        # replay of each event would read is that review's own result.
        journal = self.state()["projects"][self.PID]["submissions"]
        self.assertEqual([(entry["score"], entry["feedback"]) for entry in journal],
                         [(81, "feedback-2026-01-02-3.md"), (62, "feedback-2026-01-01.md"),
                          (55, "feedback-2026-01-02.md")])
        events = project_events(self.home)
        self.assertEqual([event["payload"]["score"] for event in events], [55, 62, 81])
        for event in events:
            kept = projects.read_evaluation(self.home, self.PID, event["payload"]["evaluation"])
            self.assertEqual(kept["score"], event["payload"]["score"])

    def test_a_second_review_on_the_same_day_is_named_as_before(self):
        self.open_project()
        first = self.review("2026-01-02T10:00:00Z", 40)
        second = self.review("2026-01-02T11:00:00Z", 75)
        self.assertEqual((first["feedback_path"], second["feedback_path"]),
                         ("projects/%s/feedback-2026-01-02.md" % self.PID,
                          "projects/%s/feedback-2026-01-02-2.md" % self.PID))
        self.assertEqual(second["evaluation_path"], "projects/%s/evaluation-2026-01-02-2.json" % self.PID)

    def test_a_refused_result_leaves_every_file_as_it_was(self):
        self.open_project()
        self.review("2026-01-02T10:00:00Z", 40)
        before = self.snapshot()
        fixes = [{"wrong": "wrong %d" % n, "right": "right %d" % n} for n in range(1, projects.LIST_MAX_ITEMS + 2)]
        refused = self.review("2026-01-02T11:00:00Z", 75, code=2, corrections=fixes)
        self.assertEqual(refused["code"], "E_BAD_RESULT")
        self.assertIn("corrections has %d entries; give at most %d"
                      % (projects.LIST_MAX_ITEMS + 1, projects.LIST_MAX_ITEMS), refused["message"])
        self.assertIn("at most %d entries" % projects.LIST_MAX_ITEMS, refused["fix"])
        self.assertEqual(self.snapshot(), before)

    def snapshot(self):
        """Every file of the learner's folder with its bytes."""
        found = {}
        for folder, _, names in os.walk(self.home):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, "rb") as handle:
                    found[os.path.relpath(path, self.home)] = handle.read()
        return found


class AReviewSentAgainAfterAFailedWrite(CliCase):
    """C126: a review whose save failed partway, sent again as the error says to. When the
    save had reached the history, the second sending was counted as a second attempt; when
    it had not, the first sending's feedback page stayed in the folder under the date's name
    and the review was filed under another."""

    PID = ReviewFilesOnTheCommandLine.PID
    open_project = ReviewFilesOnTheCommandLine.open_project
    review = ReviewFilesOnTheCommandLine.review
    snapshot = ReviewFilesOnTheCommandLine.snapshot
    BODY = {"score": 85, "summary": "A clear model.", "strengths": ["Every step is justified"],
            "improvements": ["State the domain"], "files": ["model.txt"]}
    WHEN = "2026-01-02T10:00:00Z"

    def setUp(self):
        super().setUp()
        previous = os.environ.get("ETTA_NOW")
        self.addCleanup(self.restore_now, previous)
        self.open_project()
        self.result = self.write("result.json", self.BODY)

    @staticmethod
    def restore_now(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    def record_here(self, now=WHEN):
        """`project record` in this process, so that one of its writes can be refused."""
        return etta.run(["--home", self.home, "--now", now, "project", "record", self.PID, "--file", self.result])

    def refusing(self, function, wanted):
        """Refuse the store's write of the file whose path ends with `wanted`."""
        real = getattr(store, function)

        def write(path, *more):
            if str(path).replace(os.sep, "/").endswith(wanted):
                raise OSError(28, "No space left on device")
            return real(path, *more)
        return mock.patch.object(store, function, side_effect=write)

    def review_files(self):
        folder = os.path.join(self.home, "projects", self.PID)
        return sorted(os.listdir(folder)) if os.path.isdir(folder) else []

    def test_a_review_that_reached_the_history_is_not_counted_a_second_time(self):
        with self.refusing("_write_file", "state.json"):
            code, refused = self.record_here()
        self.assertEqual((code, refused["code"]), (2, "E_WRITE_FAILED"), refused)
        self.assertIn("status", refused["fix"])
        self.etta("status", now="2026-01-02T10:01:00Z")         # as the error says: the save is in the history
        self.assertEqual(self.state()["projects"][self.PID]["attempts"], 1)
        code, again = self.record_here(now="2026-01-02T10:02:00Z")
        self.assertEqual(code, 0, again)
        self.assertIs(again["already_recorded"], True)
        self.assertEqual((again["score"], again["passed"], again["attempts"], again["xp"]), (85, True, 1, []))
        self.assertEqual(again["feedback_path"], "projects/%s/feedback-2026-01-02.md" % self.PID)
        self.assertEqual(again["evaluation_path"], "projects/%s/evaluation-2026-01-02.json" % self.PID)
        self.assertEqual(again["dirty"], [])
        self.assertIn("already", again["say"])
        self.assertEqual(len(project_events(self.home)), 1)
        state = self.state()
        self.assertEqual(state["projects"][self.PID]["attempts"], 1)
        self.assertEqual([(entry["score"], entry["feedback"]) for entry in state["projects"][self.PID]["submissions"]],
                         [(85, "feedback-2026-01-02.md")])
        self.assertEqual(state["xp"]["total"], C.PROJECT_XP)
        self.assertEqual(self.review_files(), ["evaluation-2026-01-02.json", "feedback-2026-01-02.md"])
        # The second sending saved nothing, so state.json is still the copy from before the
        # review, and each load adds the review from the history. The next saved change writes it.
        self.etta("note", "--file", self.write("note.json", {"text": "Works carefully."}), now="2026-01-02T10:03:00Z")
        self.assertIs(self.etta("doctor", now="2026-01-02T10:04:00Z")["healthy"], True)
        self.assertEqual(self.state()["projects"][self.PID]["attempts"], 1)

    def test_a_review_whose_save_never_reached_the_history_leaves_no_page_behind(self):
        for function, wanted in (("_append_line", ".jsonl"), ("_write_file_at", "evaluation-2026-01-02.json")):
            with self.subTest(refused=wanted):
                before = self.snapshot()
                with self.refusing(function, wanted):
                    code, refused = self.record_here()
                self.assertEqual((code, refused["code"]), (2, "E_WRITE_FAILED"), refused)
                self.assertEqual(self.snapshot(), before, "nothing was saved, and no file is left")
                self.assertEqual(project_events(self.home), [])
        code, again = self.record_here(now="2026-01-02T10:02:00Z")
        self.assertEqual(code, 0, again)
        self.assertNotIn("already_recorded", again)
        self.assertEqual((again["attempts"], again["feedback_path"]),
                         (1, "projects/%s/feedback-2026-01-02.md" % self.PID))
        self.assertEqual(self.review_files(), ["evaluation-2026-01-02.json", "feedback-2026-01-02.md"])

    def test_the_same_result_sent_again_in_a_later_sitting_is_the_review_already_saved(self):
        """references/extras.md has the tutor keep a result it could not record and record it
        next time: when it had been recorded after all, the second sending adds nothing."""
        first = self.etta("project", "record", self.PID, "--file", self.result, now=self.WHEN)
        before = self.snapshot()
        again = self.etta("project", "record", self.PID, "--file", self.result, now="2026-01-05T09:00:00Z")
        self.assertIs(again["already_recorded"], True)
        self.assertEqual((again["attempts"], again["feedback_path"], again["evaluation_path"]),
                         (1, first["feedback_path"], first["evaluation_path"]))
        self.assertEqual(self.snapshot(), before, "nothing was written")
        # Another review, or the same words with another score, is a new attempt as before.
        other = self.review("2026-01-05T09:10:00Z", 85)
        self.assertNotIn("already_recorded", other)
        self.assertEqual(other["attempts"], 2)
        changed = self.etta("project", "record", self.PID, "--file",
                            self.write("changed.json", dict(self.BODY, score=90)), now="2026-01-05T09:20:00Z")
        self.assertEqual((changed["attempts"], changed.get("already_recorded")), (3, None))
        # Only the newest review is compared: the first result, sent now, is a fourth attempt.
        fourth = self.etta("project", "record", self.PID, "--file", self.result, now="2026-01-05T09:30:00Z")
        self.assertEqual(fourth["attempts"], 4)

    def test_a_review_saved_under_an_earlier_date_than_the_newest_history_file_keeps_its_files(self):
        """Guards the fix (C126): the learner's date can come round again after a change of time
        zone. The review's files then carry an earlier date than the newest history file, which
        is where its line goes all the same (store._day_file) and where it is looked for: the
        save is not taken for one that never reached the history, and its files stay."""
        self.etta("project", "record", self.PID, "--file", self.write("first.json", dict(self.BODY, score=55)),
                  now="2026-01-02T00:30:00Z")                           # January 2 where days are counted
        self.etta("set", "utc_offset_minutes", "-300", now="2026-01-02T00:40:00Z")
        with self.refusing("_write_file", "state.json"):
            code, refused = self.record_here(now="2026-01-02T01:00:00Z")    # January 1 again, five hours behind
        self.assertEqual((code, refused["code"]), (2, "E_WRITE_FAILED"), refused)
        self.assertEqual([event["payload"]["score"] for event in project_events(self.home)], [55, 85])
        self.assertEqual(self.review_files(), ["evaluation-2026-01-01.json", "evaluation-2026-01-02.json",
                                               "feedback-2026-01-01.md", "feedback-2026-01-02.md"])
        self.etta("status", now="2026-01-02T01:01:00Z")                 # as the error says
        code, again = self.record_here(now="2026-01-02T01:02:00Z")
        self.assertEqual((code, again.get("already_recorded"), again["attempts"]), (0, True, 2), again)
        self.assertEqual(again["feedback_path"], "projects/%s/feedback-2026-01-01.md" % self.PID)
        self.assertEqual(len(project_events(self.home)), 2)


class AReviewSentAgainWhereItsFilesAreNot(CliCase):
    """C415: the guard of C126 knew the newest review by rereading its evaluation file. In a
    working copy made as references/storage.md lists it (no projects/ folder), and in a folder
    imported from an export of such a copy, that file is not there: the same review sent again
    was counted as a second attempt, with a second journal entry, a second event and its
    patterns counted twice. The journal entry now keeps a digest of the review's result, saved
    with it, and the guard compares that first."""

    PID = ReviewFilesOnTheCommandLine.PID
    open_project = ReviewFilesOnTheCommandLine.open_project
    BODY = {"score": 82, "summary": "Careful model and fit.", "strengths": ["Reasonable assumptions."],
            "patterns": [{"concept_id": "alg_001", "pattern": "sign_error", "note": "Dropped a minus sign."}]}
    WHEN = "2026-01-02T10:00:00Z"
    LATER = "2026-01-02T10:05:00Z"

    def setUp(self):
        super().setUp()
        self.open_project()
        self.result = self.write("result.json", self.BODY)
        self.first = self.etta("project", "record", self.PID, "--file", self.result, now=self.WHEN)

    def working_copy(self, name, also=()):
        """A copy of the folder as references/storage.md lists it for a folder the scripts
        cannot reach: the marker, the state, the newest day of the history, and `also`."""
        copy = os.path.join(self.tmp, name, "Etta")
        newest = os.path.relpath(store.history_paths(self.home)[-1], self.home)
        for rel in ("etta.json", "state.json", newest) + tuple(also):
            os.makedirs(os.path.dirname(os.path.join(copy, rel)), exist_ok=True)
            shutil.copy2(os.path.join(self.home, rel), os.path.join(copy, rel))
        return copy

    @staticmethod
    def files_of(home):
        """Every file of a folder with its bytes."""
        found = {}
        for folder, _, names in os.walk(home):
            for name in names:
                with open(os.path.join(folder, name), "rb") as handle:
                    found[os.path.relpath(os.path.join(folder, name), home)] = handle.read()
        return found

    def send_again(self, home, now=LATER, body=None):
        path = self.result if body is None else self.write("other.json", body)
        return self.etta("project", "record", self.PID, "--file", path, now=now, home=home)

    def assert_recorded_once(self, home, again):
        self.assertIs(again.get("already_recorded"), True, again)
        self.assertEqual((again["attempts"], again["xp"], again["dirty"]), (1, [], []))
        self.assertEqual((again["feedback_path"], again["evaluation_path"]),
                         (self.first["feedback_path"], self.first["evaluation_path"]))
        state = store.load(home)
        self.assertEqual(state["projects"][self.PID]["attempts"], 1)
        self.assertEqual(len(state["projects"][self.PID]["submissions"]), 1)
        self.assertEqual(len(project_events(home)), 1)
        self.assertEqual([mistake.get("count") for mistake in state["concepts"]["alg_001"]["mistakes"]], [None],
                         "the pattern is counted once")

    def test_the_journal_entry_keeps_a_digest_of_the_result_saved_with_the_review(self):
        entry = self.state()["projects"][self.PID]["submissions"][0]
        kept = projects.read_evaluation(self.home, self.PID, os.path.basename(self.first["evaluation_path"]))
        self.assertEqual(entry["digest"], projects.result_digest(kept))
        self.assertRegex(entry["digest"], r"^[0-9a-f]{64}$")
        self.assertEqual(sorted(entry), ["date", "digest", "feedback", "headline", "score", "status"])
        event = project_events(self.home)[0]
        self.assertEqual(event["patch"]["projects"][self.PID]["submissions"][0]["digest"], entry["digest"],
                         "in the same save as the review")

    def test_in_the_whole_folder_the_review_sent_again_is_the_one_already_saved(self):
        self.assert_recorded_once(self.home, self.send_again(self.home))

    def test_as_reported_in_a_working_copy_without_the_projects_folder(self):
        copy = self.working_copy("minimal")
        before = self.files_of(copy)
        again = self.send_again(copy)
        self.assert_recorded_once(copy, again)
        self.assertEqual(self.files_of(copy), before, "nothing was written")
        self.assertIs(self.etta("doctor", home=copy, now=self.LATER)["healthy"], True)

    def test_in_a_working_copy_that_holds_the_evaluation_file(self):
        copy = self.working_copy("plus-evaluation", also=(self.first["evaluation_path"],))
        self.assert_recorded_once(copy, self.send_again(copy))

    def test_as_reported_in_a_folder_imported_from_an_export_that_lacked_the_project_files(self):
        copy = self.working_copy("for-export")
        shutil.rmtree(os.path.join(copy, "history"))
        shutil.copytree(os.path.join(self.home, "history"), os.path.join(copy, "history"))     # the whole history
        exported = self.etta("export", home=copy, now=self.LATER)
        self.assertEqual(exported["carried"]["project_files"], 0)
        restored = os.path.join(self.tmp, "restored", "Etta")
        self.etta("init", home=restored, now="2026-01-02T10:06:00Z")
        self.etta("import", os.path.join(copy, exported["path"]), "--apply", home=restored,
                  now="2026-01-02T10:07:00Z")
        self.assert_recorded_once(restored, self.send_again(restored, now="2026-01-02T10:08:00Z"))

    def test_a_revised_submission_still_counts_wherever_it_is_sent(self):
        for name, home in (("whole", self.home), ("copy", self.working_copy("revised"))):
            with self.subTest(folder=name):
                revised = self.send_again(home, body=dict(self.BODY, score=90))
                self.assertEqual((revised["attempts"], revised.get("already_recorded")), (2, None))
                self.assertEqual(len(project_events(home)), 2)
                # The same words with another summary are another review too.
                reworded = self.send_again(home, now="2026-01-02T10:09:00Z",
                                           body=dict(self.BODY, score=90, summary="A second look."))
                self.assertEqual((reworded["attempts"], reworded.get("already_recorded")), (3, None))

    def test_a_review_saved_by_1_15_has_no_digest_and_is_still_known_by_its_file(self):
        """A record written before the digest was kept opens and works unchanged: the guard
        falls back to the evaluation file, as it did, and nothing is added to the old entry."""
        state = self.state()
        del state["projects"][self.PID]["submissions"][0]["digest"]
        store.commit(self.home, state, "test_setup", {}, datetime(2026, 1, 2, 10, 1, tzinfo=timezone.utc))
        again = self.send_again(self.home)
        self.assertIs(again.get("already_recorded"), True, again)
        self.assertNotIn("digest", self.state()["projects"][self.PID]["submissions"][0])
        # Where neither the digest nor the file is there, nothing says it is the same review.
        copy = self.working_copy("old-entry")
        counted = self.send_again(copy)
        self.assertEqual((counted["attempts"], counted.get("already_recorded")), (2, None))

    def test_a_replay_of_another_devices_review_is_never_taken_for_the_one_saved_here(self):
        state = store.load(self.home)
        with open(self.result, encoding="utf-8") as handle:
            body = json.load(handle)
        with store.replay_origin("2026-01-02T09:00:00Z", origin="d-other-7-20260102T090000Z"):
            replayed = projects.record(self.home, state, CUR, self.PID, body,
                                       datetime(2026, 1, 2, 10, 5, tzinfo=timezone.utc))
        self.assertEqual((replayed["attempts"], replayed.get("already_recorded")), (2, None))


class ReviewFileNames(RecordCase):
    """projects.record on the small curriculum: the names it may not take."""

    def test_files_the_record_does_not_know_are_not_written_over(self):
        # As after the record was restored from an older copy: the folder holds a review of today
        # that the record has no entry for.
        for name in ("feedback-%s.md" % day(0), "evaluation-%s.json" % day(0)):
            store.write_text(self.home, "projects/%s/%s" % (SMALL_PID, name), "an earlier review\n")
        out = self.record(score=75)
        self.assertEqual(out["feedback_path"], "projects/%s/feedback-%s-1.md" % (SMALL_PID, day(0)))
        self.assertEqual(out["evaluation_path"], "projects/%s/evaluation-%s-1.json" % (SMALL_PID, day(0)))
        for name in ("feedback-%s.md" % day(0), "evaluation-%s.json" % day(0)):
            self.assertEqual(self.read("projects", SMALL_PID, name), "an earlier review\n")
        again = self.record(score=80)
        self.assertEqual(again["feedback_path"], "projects/%s/feedback-%s-2.md" % (SMALL_PID, day(0)))

    def test_one_file_of_a_pair_is_enough_to_keep_the_name(self):
        store.write_text(self.home, "projects/%s/evaluation-%s.json" % (SMALL_PID, day(0)), "{}\n")
        out = self.record(score=75)
        self.assertEqual(out["feedback_path"], "projects/%s/feedback-%s-1.md" % (SMALL_PID, day(0)))

    def test_a_name_in_the_journal_is_not_reused_where_its_file_is_absent(self):
        # A device that holds the record but not yet the other device's project files.
        self.state["projects"] = {SMALL_PID: {
            "status": "submitted", "score": 62, "date": day(-1), "attempts": 2,
            "submissions": [{"date": day(-1), "score": 62, "status": "revise", "feedback": "feedback-%s.md" % day(-1)},
                            {"date": day(0), "score": 55, "status": "revise", "feedback": "feedback-%s.md" % day(0)}]}}
        self.save()
        self.state = store.load(self.home)
        out = self.record(score=81)
        self.assertEqual(out["feedback_path"], "projects/%s/feedback-%s-3.md" % (SMALL_PID, day(0)))
        self.assertEqual([entry["feedback"] for entry in self.state["projects"][SMALL_PID]["submissions"]],
                         ["feedback-%s-3.md" % day(0), "feedback-%s.md" % day(-1), "feedback-%s.md" % day(0)])

    def test_the_mistake_a_review_leaves_names_its_own_feedback_file(self):
        store.write_text(self.home, "projects/%s/feedback-%s.md" % (SMALL_PID, day(0)), "an earlier review\n")
        out = self.record(score=75)
        mistake = store.row(self.state, "alg_005")["mistakes"][0]
        self.assertEqual(mistake["correct"], "(see %s)" % os.path.basename(out["feedback_path"]))


class ReviewsReplayed(ReplayCase):
    """A sitting with project reviews, set aside and replayed onto the newer record."""

    def review(self, when, score, **more):
        body = dict(copy.deepcopy(REPLAY_RESULT), score=score, summary="The review that scored %d." % score, **more)
        return self.mine.command(when, lambda state: projects.record(self.mine.home, state, REPLAY_CUR, REPLAY_PID,
                                                                     body, when))

    def test_reviews_on_dates_a_b_a_are_replayed_with_their_own_scores(self):
        next_day = 24 * 60
        self.mine.set(at(35), "utc_offset_minutes", 600)        # ten hours ahead: already December 22
        first = self.review(at(40), 55)
        self.mine.set(at(41), "utc_offset_minutes", -300)       # five hours behind: December 21 again
        second = self.review(at(45), 62)
        third = self.review(at(40 + next_day), 81)              # the morning of December 22
        names = [os.path.basename(out["evaluation_path"]) for out in (first, second, third)]
        self.assertEqual(names, ["evaluation-2026-12-22.json", "evaluation-2026-12-21.json",
                                 "evaluation-2026-12-22-3.json"])
        self.other.note(at(50), "A note on the other device, saved first")
        aside = self.set_aside()
        reply = self.replay(aside, now=at(120 + next_day))
        carried = [item for item in reply["carried"] if item["kind"] == "project"]
        self.assertEqual(len(carried), 3, reply)
        for item, score in zip(carried, (55, 62, 81)):
            self.assertIn("(%d out of 100)" % score, item["text"])
        record = store.load(self.mine.home)["projects"][REPLAY_PID]
        self.assertEqual((record["attempts"], record["score"]), (3, 81))
        self.assertEqual(sorted(entry["score"] for entry in record["submissions"]), [55, 62, 81])
        feedback = [entry["feedback"] for entry in record["submissions"]]
        self.assertEqual(len(set(feedback)), 3)
        for entry in record["submissions"]:
            text = read(self.mine.path("projects/%s/%s" % (REPLAY_PID, entry["feedback"])))
            self.assertIn("**Score: %d out of 100" % entry["score"], text)
        self.assertHealthy()

    def test_a_review_with_the_most_entries_a_list_may_carry_is_replayed_whole(self):
        # What an evaluation file written before lists over the limit were refused could hold at
        # most: the limit itself. It is read back and recorded again without loss.
        fixes = [{"where": "step %d" % n, "wrong": "wrong %d" % n, "right": "right %d" % n}
                 for n in range(1, projects.LIST_MAX_ITEMS + 1)]
        strengths = ["strength %d" % n for n in range(1, projects.LIST_MAX_ITEMS + 1)]
        out = self.review(at(40), 82, corrections=fixes, strengths=strengths)
        kept = projects.read_evaluation(self.mine.home, REPLAY_PID, os.path.basename(out["evaluation_path"]))
        self.assertEqual((kept["corrections"], kept["strengths"]), (fixes, strengths))
        self.other.note(at(50), "A note on the other device, saved first")
        aside = self.set_aside()
        reply = self.replay(aside)
        self.assertEqual(self.kinds(reply["carried"]), ["project"])
        record = store.load(self.mine.home)["projects"][REPLAY_PID]
        text = read(self.mine.path("projects/%s/%s" % (REPLAY_PID, record["submissions"][0]["feedback"])))
        self.assertEqual(text.count("; it should be right "), projects.LIST_MAX_ITEMS)
        self.assertIn("- strength %d\n" % projects.LIST_MAX_ITEMS, text)
        self.assertHealthy()


# --- C4: a list over its limit is refused, and the journal sentence ---------------------------

class ListLimits(RecordCase):

    def over(self, key):
        count = projects.LIST_MAX_ITEMS + 1
        if key == "corrections":
            return [{"wrong": "wrong %d" % n, "right": "right %d" % n} for n in range(1, count + 1)]
        return ["%s %d" % (key, n) for n in range(1, count + 1)]

    def test_one_entry_too_many_is_refused_and_nothing_is_written(self):
        before = self.saved_state()
        for key in ("corrections", "strengths", "improvements", "files"):
            with self.subTest(key=key):
                with self.assertRaises(EttaError) as caught:
                    self.record(**{key: self.over(key)})
                self.assertEqual(caught.exception.code, "E_BAD_RESULT")
                self.assertIn("%s has %d entries; give at most %d (" % (key, projects.LIST_MAX_ITEMS + 1,
                                                                       projects.LIST_MAX_ITEMS),
                              caught.exception.message)
                self.assertIn("Nothing was saved", caught.exception.fix)
                self.assertFalse(os.path.exists(self.path("projects", SMALL_PID)))
        self.assertEqual(self.saved_state(), before)
        self.assertNotIn(SMALL_PID, self.state.get("projects") or {})

    def test_a_score_no_float_can_hold_is_refused_like_any_other_out_of_range(self):
        """C127: a whole number of a thousand digits ended the command with an internal
        error; it is refused as outside 0 to 100, named by its length."""
        before = self.saved_state()
        for score, words in ((10 ** 1000, "score of 1001 digits is outside 0 to 100"),
                             (-(10 ** 400), "score of 401 digits is outside 0 to 100"),
                             (101, "score 101 is outside 0 to 100"),
                             (float("inf"), "score must be a number from 0 to 100")):
            with self.subTest(score=str(score)[:12]):
                with self.assertRaises(EttaError) as caught:
                    self.record(score=score)
                self.assertEqual(caught.exception.code, "E_BAD_RESULT")
                self.assertIn(words, caught.exception.message)
                self.assertLess(len(caught.exception.message), 300)
        self.assertEqual(self.saved_state(), before)

    def test_every_list_at_its_limit_is_kept_whole(self):
        lists = {key: self.over(key)[:-1] for key in ("corrections", "strengths", "improvements", "files")}
        out = self.record(**lists)
        text = self.feedback(out)
        kept = json.loads(self.read(*out["evaluation_path"].split("/")))["result"]
        for key, items in lists.items():
            self.assertEqual(len(kept[key]), projects.LIST_MAX_ITEMS, key)
        self.assertEqual(text.count("; it should be right "), projects.LIST_MAX_ITEMS)
        for key in ("strengths", "improvements", "files"):
            self.assertIn("- %s %d\n" % (key, projects.LIST_MAX_ITEMS), text)

    def test_empty_entries_do_not_count_toward_the_limit(self):
        out = self.record(strengths=self.over("strengths")[:-1] + ["   ", ""])
        self.assertIn("- strengths %d\n" % projects.LIST_MAX_ITEMS, self.feedback(out))

    def test_too_many_next_steps_are_counted_in_full(self):
        with self.assertRaises(EttaError) as caught:
            self.record(next_steps=["step %d" % n for n in range(20)])
        self.assertIn("next_steps has 20 entries; give at most %d" % projects.NEXT_STEPS_MAX,
                      caught.exception.message)

    def test_the_instructions_name_the_limit_and_describe_the_journal_truly(self):
        extras = read(REFERENCES, "extras.md")
        self.assertIn("at most %d entries each" % projects.LIST_MAX_ITEMS, extras)
        self.assertNotIn("every submission is kept in the journal", extras)
        self.assertEqual(C.SUBMISSIONS_KEPT, 10, "extras.md says the journal lists the ten most recent reviews")
        self.assertIn("lists the ten most recent reviews", extras)
        self.assertIn("feedback file stays in the project's folder", extras)
        self.assertEqual(projects.LIST_MAX_ITEMS, 12, "project-reviewer.md says at most twelve entries")
        self.assertIn("at most twelve entries", read(AGENTS, "project-reviewer.md"))


# --- C2 and C3: what a brief says the learner is given; the score ---------------------------

class GivenMaterial(SmallHomeCase):

    def test_the_brief_tells_the_learner_to_ask_for_what_is_supplied(self):
        for cid in ("alg_004", "alg_005"):
            self.complete(cid)
        projects.brief(self.home, self.state, self.cur, SMALL_PID, SMALL_NOW)
        text = self.read("projects", SMALL_PID, "BRIEF.md")
        section = text.split("## How to submit\n", 1)[1].split("## How it is assessed", 1)[0]
        self.assertIn("supplied or given to you, ask Etta for it before you start", section)
        self.assertIn("`%s`" % projects.GIVEN_FILE, section)
        self.assertIn("simulated", section)
        self.assertIn("not real measurements", section)

    def test_the_tutor_is_told_to_make_check_and_save_it(self):
        extras = read(REFERENCES, "extras.md")
        bullet = extras.split("**What a brief says is supplied or given, you provide", 1)[1].split("\n\n", 1)[0]
        for words in ("before the learner starts", "from the model the project is about", "Check it before",
                      "every objective has something to work out", "`projects/<id>/`",
                      "`%s`" % projects.GIVEN_FILE, "simulated, not real measurements",
                      "Do not tell the learner the values behind the data", "do not save them anywhere in their folder"):
            self.assertIn(words, bullet)
        review = extras.split("**Reviewing a submission.**", 1)[1].split("\n", 1)[0]
        self.assertIn("what the learner was given (`%s` and the data files it names" % projects.GIVEN_FILE, review)
        self.assertIn(projects.GIVEN_FILE, read(REFERENCES, "storage.md"))

    def test_the_reviewer_is_told_about_the_given_files(self):
        agent = read(AGENTS, "project-reviewer.md")
        self.assertIn("`%s`" % projects.GIVEN_FILE, agent)
        self.assertIn("not part of the work to assess", agent)
        self.assertIn("redoing the key steps on the same data", agent)
        for text in (agent, read(REFERENCES, "extras.md")):   # a table can have a few hundred rows
            self.assertIn("with a short script of your own, not by eye", text)

    def test_a_project_score_is_a_whole_number_in_the_instructions(self):
        self.assertIn("a score from 0 to 100, a whole number", read(REFERENCES, "extras.md"))
        self.assertIn("The score is a whole number from 0 to 100", read(AGENTS, "project-reviewer.md"))


class ShippedBriefs(unittest.TestCase):

    def test_every_brief_that_depends_on_provided_material_says_supplied_or_given(self):
        for pid in SUPPLIED:
            with self.subTest(project=pid):
                description = CUR.project(pid)["description"]
                self.assertRegex(description, r"\bsupplied\b|^Given\b")

    def test_data_and_formulas_once_left_unmarked_are_now_called_supplied(self):
        for pid, phrases in {
                "astro_proj_01": ("a supplied catalog", "supplied tabulated isochrones"),
                "astro_proj_04": ("a supplied, simplified CMB angular power spectrum",),
                "astro_proj_05": ("a supplied table of the periods",),
                "astro_proj_06": ("the supplied calibrated period-luminosity relation",),
                "astro_proj_07": ("the supplied 21-cm rotation curve", "the supplied velocity contribution"),
                "astro_proj_08": ("supplied radial-velocity measurements", "the supplied light curve"),
                "astro_proj_09": ("a supplied table of the cumulative shift",)}.items():
            for phrase in phrases:
                self.assertIn(phrase, CUR.project(pid)["description"], pid)

    def test_the_collider_project_states_a_task_with_numbers(self):
        description = CUR.project("mech_proj_03")["description"]
        self.assertNotIn("Analyze particle collision data", description)
        for words in ("400 GeV", "200 GeV", "p + p → p + p + π⁰", "(1.64, 0.56, 4.62)", "(−0.74, −1.06, 1.38)",
                      "J/ψ (3.097 GeV/c²)"):
            self.assertIn(words, description)
        # The two muons really do come from a J/psi: the invariant mass of the pair is 3.10 GeV/c^2.
        muon = 0.106
        one, two = (1.64, 0.56, 4.62), (-0.74, -1.06, 1.38)
        energy = sum((muon ** 2 + sum(p * p for p in momentum)) ** 0.5 for momentum in (one, two))
        total = [a + b for a, b in zip(one, two)]
        mass = (energy ** 2 - sum(p * p for p in total)) ** 0.5
        self.assertAlmostEqual(mass, 3.097, delta=0.01)

    def test_briefs_that_left_the_inputs_open_now_say_whose_they_are(self):
        self.assertIn("Take h₀ = 2, v₀ = 14.7 and u = 6, or choose launch values of your own",
                      CUR.project("alg_proj_04")["description"])
        self.assertNotIn("For given", CUR.project("alg_proj_04")["description"])
        self.assertIn("that you look up", CUR.project("trig_proj_02")["description"])
        self.assertNotIn("given dates", CUR.project("trig_proj_02")["description"])
        self.assertIn("measured values that you look up", CUR.project("qm_proj_02")["description"])
        self.assertIn("measure the angle to each landmark from both points", CUR.project("trig_proj_01")["description"])

    def test_project_ids_are_unchanged(self):
        with open(_paths.LEGACY_IDS, encoding="utf-8") as handle:
            legacy = json.load(handle)["projects"]
        for pid, domain in legacy.items():
            self.assertEqual(CUR.projects()[pid]["d"], domain, pid)


# --- C5: what `validate` and the placement plan now refuse ------------------------------------

class DamagedData(unittest.TestCase):
    """Checks on copies of the shipped data folder, damaged the way a hand edit might."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-audit-data-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data = os.path.join(self.tmp, "data")
        shutil.copytree(_paths.DATA_DIR, self.data)
        self.folder = os.path.join(self.data, "curriculum")

    def load(self, name):
        with open(os.path.join(self.data, name), encoding="utf-8") as handle:
            return json.load(handle)

    def dump(self, name, value, **options):
        with open(os.path.join(self.data, name), "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, **options)

    def problems(self):
        return curriculum.Curriculum(self.folder).validate()

    def with_first_algebra_project(self, change):
        data = self.load("curriculum/algebra.json")
        change(data["projects"][0])
        self.dump("curriculum/algebra.json", data)
        return data["projects"][0]["id"]

    def test_the_shipped_data_is_sound(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(CUR.validate(), [])

    def test_a_project_without_a_description_or_objectives_is_reported(self):
        for field, change in (("description", lambda project: project.pop("description")),
                              ("description", lambda project: project.update(description="   ")),
                              ("learning_objectives", lambda project: project.pop("learning_objectives")),
                              ("learning_objectives", lambda project: project.update(learning_objectives=[])),
                              ("learning_objectives", lambda project: project.update(learning_objectives=["", "x"]))):
            with self.subTest(field=field):
                shutil.rmtree(self.data)
                shutil.copytree(_paths.DATA_DIR, self.data)
                pid = self.with_first_algebra_project(change)
                self.assertEqual(self.problems(), ["%s: %s is empty" % (pid, field)])

    def test_a_project_with_an_empty_title_is_named(self):
        pid = self.with_first_algebra_project(lambda project: project.update(title=" "))
        self.assertIn("%s: title is empty" % pid, self.problems())

    def test_the_check_reports_the_same_for_source_records(self):
        files = small_curriculum_files()
        index = curriculum.build_index(files)
        self.assertEqual(curriculum.check(index, files), [])
        del files[0]["projects"][0]["description"]
        files[0]["projects"][0]["learning_objectives"] = []
        self.assertEqual(curriculum.check(index, files),
                         ["alg_proj_01: description is empty", "alg_proj_01: learning_objectives is empty"])

    def test_an_index_in_another_order_is_reported(self):
        index = self.load("curriculum/index.json")
        self.dump("curriculum/index.json", index, sort_keys=True)
        moved = curriculum.Curriculum(self.folder)
        self.assertNotEqual(moved.ids(), CUR.ids(), "sorting the keys moved concepts")
        self.assertEqual(moved.validate(),
                         ["index.json lists its concepts or projects in another order than the domain files; "
                          "rebuild it with tools/build_curriculum.py"])

    def test_projects_in_another_order_are_reported_too(self):
        index = self.load("curriculum/index.json")
        index["projects"] = dict(reversed(list(index["projects"].items())))
        self.dump("curriculum/index.json", index)
        self.assertEqual(len(self.problems()), 1)
        self.assertIn("another order", self.problems()[0])

    def test_an_index_with_other_content_keeps_its_own_message(self):
        index = self.load("curriculum/index.json")
        first = next(iter(index["concepts"]))
        index["concepts"][first]["t"] = "Another Title"
        self.dump("curriculum/index.json", index)
        self.assertEqual(self.problems(), ["index.json does not match the domain files; "
                                           "rebuild it with tools/build_curriculum.py"])

    def test_a_min_rung_that_is_not_a_rung_of_the_ladder_is_refused(self):
        plan = self.load(placement.PLACEMENT_FILE)
        rungs = len(plan["ladder"])
        cur = curriculum.Curriculum(self.folder)
        results = [{"concept_id": step["probe"], "correct": True} for step in plan["ladder"] + plan["side"]]
        for bad in ("3", "three", 2.5, True, 0, -1, rungs + 1, 99, None, [1]):
            with self.subTest(min_rung=bad):
                damaged = copy.deepcopy(plan)
                damaged["side"][0]["min_rung"] = bad
                self.dump(placement.PLACEMENT_FILE, damaged)
                state = self.new_state()
                before = read(self.tmp, "Etta", "state.json")
                for call in (lambda: placement.probes(cur),
                             lambda: placement.apply_result(os.path.join(self.tmp, "Etta"), state, cur,
                                                            results, SMALL_NOW)):
                    with self.assertRaises(EttaError) as caught:
                        call()
                    self.assertEqual(caught.exception.code, "E_CURRICULUM_DATA")
                    self.assertIn("min_rung", caught.exception.message)
                    self.assertTrue(caught.exception.fix)
                self.assertEqual(read(self.tmp, "Etta", "state.json"), before, "nothing was recorded")
        self.dump(placement.PLACEMENT_FILE, plan)
        self.assertEqual(len(placement.probes(cur)), len(plan["ladder"]) + len(plan["side"]))

    def test_every_rung_of_the_ladder_is_accepted(self):
        plan = self.load(placement.PLACEMENT_FILE)
        cur = curriculum.Curriculum(self.folder)
        for rung in range(1, len(plan["ladder"]) + 1):
            changed = copy.deepcopy(plan)
            changed["side"][0]["min_rung"] = rung
            self.dump(placement.PLACEMENT_FILE, changed)
            self.assertTrue(placement.probes(cur), rung)

    def new_state(self):
        home = os.path.join(self.tmp, "Etta")
        shutil.rmtree(home, ignore_errors=True)
        return store.init_home(home, {"daily_goal_minutes": 30}, {"name": "Ada"}, SMALL_NOW)


# --- D2: bars that would stand under another series' x value ------------------------------------

def bars(*series, **more):
    return dict({"kind": "bar", "data": [{"label": label, "points": points} for label, points in series]}, **more)


class BarOrder(CliCase):

    SPARSE = bars(("A", [[2019, 1], [2020, 2]]), ("B", [[2020, 9]]))
    REORDERED = bars(("A", [[2019, 1], [2020, 2]]), ("B", [[2020, 9], [2019, 8]]))

    def test_a_series_with_another_x_in_a_bars_place_is_reported(self):
        for spec in (self.SPARSE, self.REORDERED):
            drawn, problems, _ = chart.check(spec)
            self.assertIsNotNone(drawn, "a lesson chart is still drawn")
            self.assertEqual(len(problems), 1)
            self.assertIn("series 2: bar 1 has x = 2020 where series 1 has x = 2019", problems[0])
            self.assertIn('"categories"', problems[0])
            with self.assertRaises(EttaError) as caught:
                chart.parse_spec(spec, strict=True)          # a quiz figure
            self.assertEqual(caught.exception.code, "E_BAD_CHART")
            self.assertIn("series 2: bar 1", caught.exception.message)

    def test_each_series_is_compared_with_the_one_that_names_the_bar(self):
        spec = bars(("A", [[2019, 1]]), ("B", [[2019, 9], [2020, 8]]), ("C", [[2019, 4], [2021, 5], [2022, 6]]))
        problems = chart.check(spec)[1]
        self.assertEqual(len(problems), 1, "one problem for a series, at its first bar out of place")
        self.assertIn("series 3: bar 2 has x = 2021 where series 2 has x = 2020", problems[0])

    def test_specs_the_chart_draws_truly_are_left_alone(self):
        for spec in (bars(("A", [[2019, 1], [2020, 2]]), ("B", [[2019, 9], [2020, 8]])),      # the same order
                     bars(("A", [[2019, 1], [2020, 2]]), ("B", [[2019, 9]])),                  # bars left out at the end
                     bars(("A", [[2019, 1]]), ("B", [[2019, 9], [2020, 8]])),                  # a longer later series
                     bars(("A", [[2019, 1], [2020, 2]]), ("B", [[2020, 9]]), categories=["North", "South"]),
                     bars(("A", [[2019, 1], [2020, 2]])),
                     # A line chart places points by x, so the rule about bars does not apply. (C123: the
                     # second series had one point, for which a line chart draws nothing; that is now
                     # refused in a quiz figure for its own reason, so it has two here.)
                     {"kind": "line", "data": [{"points": [[2019, 1], [2020, 2]]},
                                               {"points": [[2020, 9], [2021, 7]]}]}):
            self.assertEqual(chart.check(spec)[1], [], spec)
            chart.parse_spec(spec, strict=True)

    def test_the_chart_command_warns_and_the_table_shows_why(self):
        self.placed()
        reply = self.etta("chart", "--file", self.write("bars.json", self.SPARSE), "--name", "bars")
        self.assertEqual(len(reply["warnings"]), 1)
        self.assertIn("series 2: bar 1 has x = 2020 where series 1 has x = 2019", reply["warnings"][0])
        self.assertIn("| 2019 | 1 | 9 |", reply["table"], "the table the warning is about")
        fine = dict(self.SPARSE, data=[self.SPARSE["data"][0], {"label": "B", "points": [[2019, 0], [2020, 9]]}])
        reply = self.etta("chart", "--file", self.write("bars.json", fine), "--name", "bars-again")
        self.assertNotIn("warnings", reply)
        self.assertIn("| 2020 | 2 | 9 |", reply["table"])

    def test_the_instructions_say_how_bars_are_placed(self):
        text = read(REFERENCES, "charts.md")
        self.assertIn("Bars are placed in the order given, not by x", text)
        self.assertIn("reported in a warning (in a quiz figure, an error)", text)


# --- D3: neighboring ticks with one label -------------------------------------------------------

class TickLabels(CliCase):

    def labels(self, low, high):
        values, step = chart._ticks(low, high)
        return [chart._fmt(value, step) for value in values]

    def test_the_audits_axis_has_seven_different_labels(self):
        self.assertEqual(self.labels(100000, 100006),
                         ["100000", "100001", "100002", "100003", "100004", "100005", "100006"])

    def test_a_population_axis_reads_true(self):
        self.assertEqual(self.labels(249000, 270000), ["250000", "255000", "260000", "265000", "270000"])
        self.assertEqual(self.labels(101000, 101650),
                         ["101000", "101100", "101200", "101300", "101400", "101500", "101600"])

    def test_tiny_and_huge_axes_gain_the_decimals_their_step_needs(self):
        self.assertEqual(chart._fmt(1.005e-5, 5e-8), "1.005e-5")
        self.assertEqual(chart._fmt(1.21e8, 1e6), "1.21e+8")
        self.assertEqual(chart._fmt(1.2e8, 1e6), "1.2e+8", "zeros at the end of the mantissa are dropped")
        self.assertEqual(chart._fmt(-255000, 5000), "-255000")
        self.assertEqual(chart._fmt(-2.55e-5, 5e-7), "-2.55e-5")
        self.assertEqual(chart._to_exponential(255000, 2), "2.55e+5")
        self.assertEqual(chart._to_exponential(999999, 2), "1.0e+6")

    def test_neighboring_ticks_differ_wherever_the_label_has_room(self):
        # Axes from 100,000 up and below 0.0001, with spans from the whole value down to a
        # thousandth of it (finer needs more decimals than the margin holds above ten million).
        for exponent in (-9, -7, -5, 5, 6, 7, 9, 12):
            for lead in (1.0, 2.5, 9.3):
                low = lead * 10 ** exponent
                for fraction in (1.0, 0.3, 0.07, 0.02, 0.006):
                    labels = self.labels(low, low * (1 + fraction))
                    self.assertGreater(len(labels), 2)
                    self.assertEqual(len(set(labels)), len(labels), (low, fraction, labels))
        for low, high in ((100000, 100006), (123456, 123470), (9999990, 9999999), (5000000, 5000040)):
            labels = self.labels(low, high)
            self.assertEqual(len(set(labels)), len(labels), (low, high, labels))

    def test_axes_that_already_read_true_are_unchanged(self):
        self.assertEqual(self.labels(100000, 160000),
                         ["1.0e+5", "1.1e+5", "1.2e+5", "1.3e+5", "1.4e+5", "1.5e+5", "1.6e+5"])
        self.assertEqual(self.labels(0, 5e6), ["0", "1.0e+6", "2.0e+6", "3.0e+6", "4.0e+6", "5.0e+6"])
        self.assertEqual(self.labels(0, 1e-5), ["0", "2.0e-6", "4.0e-6", "6.0e-6", "8.0e-6", "1.0e-5"])
        for value, expected in ((100000, "1.0e+5"), (125000, "1.3e+5"), (123456789, "1.2e+8"), (1e-7, "1.0e-7")):
            self.assertEqual(chart._fmt(value), expected, "without a step, as before")

    def test_the_chart_command_draws_the_labels(self):
        self.placed()
        spec = {"kind": "line", "title": "Population", "xlabel": "year", "ylabel": "people",
                "data": [{"label": "town", "points": [[2019, 251000], [2020, 256200], [2021, 262900], [2022, 268400]]}]}
        reply = self.etta("chart", "--file", self.write("town.json", spec), "--name", "town")
        svg = self.read(reply["path"])
        for label in ("250000", "255000", "260000", "265000"):
            self.assertIn(">%s</text>" % label, svg)
        self.assertNotIn("e+5", svg)


if __name__ == "__main__":
    unittest.main()
