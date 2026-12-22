"""Faults an outside audit found in the plan, the milestone and the tutor's instructions,
each with the behavior that replaced it.

    The milestone: its answers count toward mastery, so a concept they leave under the 80%
        gate is no longer complete. It then comes back the next day, as after any other
        quiz, and the engine's sentence says that it is no longer complete.
    The mixed sheet: a sheet that any `session` call offered can always be planned, whatever
        time or subject that call was given.
    The check: a begun lesson that goes without its check (today's check is used) says so in
        the plan, and the one-check-a-day rule does not forget a check after three more
        quizzes on the same concept.
    A short sitting: "too_short" is still reported while a milestone is due.
    The instructions: the week count and the day streak, the mixed sheet offer, one question
        at a time, the answer checker, and the closing save.

The quiz flow runs on the small curriculum of test_quizflow_support (known shape); the
command line runs on the shipped curriculum, read here and never written in.
"""

import filecmp
import os
import shutil
import unittest

import _paths
from test_cli import NOW, CliCase
from test_sync_replay import DUE, ReplayCase
from test_sync_replay import at as replay_at
from test_quizflow_support import (
    CUR, START, TODAY, QuizCase, answers_for, choice_quiz, completed_row, day, judgments_for,
    later, sheet)
from ettalib import brief, lessons, mastery, quizflow, session, store
from ettalib import constants as C
from ettalib import curriculum

SHIPPED = curriculum.default()
KEY_ERROR = {"verdict": "correct", "basis": "key_error"}
PLACED = {"seeded": True, "seeded_by": "placement", "mastery": C.SEED_MASTERY}

# Sixteen right answers in twenty: mastery exactly at the gate, the lowest a completed
# concept can have. One wrong answer in a milestone's two takes it under.
AT_THE_GATE = [1] * 16 + [0] * 4
# Fifteen right in twenty, held over the gate by two right answers in a new setting that
# are the oldest in the window: two more right answers push those out and mastery falls.
HELD_BY_OLD_ANSWERS = [3, 3] + [1] * 13 + [0] * 5


def recent_pass(offset=-6, kind="standard"):
    return [{"date": day(offset), "kind": kind, "percent": 100}]


def title(cid):
    return CUR.meta(cid)["title"]


def read_text(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as handle:
        return handle.read()


class SheetCase(QuizCase):

    def plan(self, kind, now=START):
        return quizflow.plan(self.home, self.state, CUR, kind, now)

    def sit_sheet(self, kind, concepts, per_concept, wrong=(), now=START):
        quiz = sheet("S", concepts, per_concept)
        quizflow.new(self.home, self.state, CUR, None, kind, quiz, now)
        self.submit(answers_for(quiz, wrong), now)
        return quiz, self.record(judgments_for(quiz, wrong), now=now)

    def build(self, days=0, **kwargs):
        return session.build(self.state, CUR, later(days=days).date(), **kwargs)


class Helpers(unittest.TestCase):

    def test_a_completed_row_stores_the_mastery_its_window_gives(self):
        # It used to store 0.9 beside a window that computes to 1.0, so no test built on it
        # ever met a concept near the gate.
        row = completed_row()
        self.assertEqual(row["mastery"], mastery.composite(row["window"]))


# --- the milestone and the gate -----------------------------------------------------------

class MilestoneUnderTheGate(SheetCase):
    # Twelve completed concepts; the two reviewed most recently stay off the sheet.
    DONE = {"alg_001": -20, "alg_002": -9, "alg_003": -8, "alg_004": -7, "alg_005": -6, "alg_006": -5,
            "alg_007": -4, "alg_008": -3, "alg_019": -2, "alg_020": -1, "trig_001": -25, "trig_002": -24}
    WEAK = "alg_008"            # alg_010, not yet begun, rests on it
    WAITS = "alg_010"

    def setUp(self):
        super().setUp()
        self.set_rows({cid: completed_row(last_attempt=day(offset), last_correct=day(offset), due=day(30),
                                          interval=30, recent=recent_pass(offset))
                       for cid, offset in self.DONE.items()})

    def weaken(self, window):
        self.assertTrue(mastery.at_gate(mastery.composite(window)), "the concept starts out complete")
        self.set_rows({self.WEAK: {"window": window, "mastery": mastery.composite(window)}})
        self.assertEqual(session.status(self.state, CUR, self.WEAK, START.date())["status"], "completed")
        self.assertEqual(session.status(self.state, CUR, self.WAITS, START.date())["status"], "available")

    def take(self, miss_one):
        """The milestone, with one of the weak concept's two questions wrong when asked."""
        chosen = [item["id"] for item in self.plan("milestone")["concepts"]]
        self.assertIn(self.WEAK, chosen)
        first = chosen.index(self.WEAK) * C.MILESTONE_QUESTIONS_PER_CONCEPT + 1
        wrong = ("q%d" % first,) if miss_one else ()
        _quiz, reply = self.sit_sheet("milestone", chosen, C.MILESTONE_QUESTIONS_PER_CONCEPT, wrong)
        return wrong, reply, [item for item in reply["concepts"] if item["id"] == self.WEAK][0]

    def test_a_slip_that_leaves_a_concept_under_the_gate_brings_it_back_the_next_day(self):
        self.weaken(AT_THE_GATE)
        _wrong, reply, outcome = self.take(miss_one=True)
        row = self.row(self.WEAK)
        self.assertEqual(row["mastery"], 0.75)
        self.assertEqual((outcome["mastery"]["status_before"], outcome["mastery"]["status_after"]),
                         ("completed", "in_progress"))
        # It used to keep half its interval (15 days), with what rests on it locked all that time.
        self.assertEqual((row["interval"], row["due"]), (C.INTERVAL_MIN, day(1)))
        self.assertEqual(outcome["schedule"]["next_review"], day(1))
        self.assertEqual(outcome["schedule"]["quality"], "slipped")
        self.assertIn(self.WAITS, [item["id"] for item in reply["relocked"]])
        self.assertEqual([item["id"] for item in self.build(days=0)["queue"] if item["id"] == self.WEAK], [],
                         "not again today: the milestone has just asked about it")
        tomorrow = [item for item in self.build(days=1)["queue"] if item["id"] == self.WEAK]
        self.assertEqual([item["kind"] for item in tomorrow], ["review"], "in the next day's plan")
        self.assertIn(title(self.WAITS), tomorrow[0]["why"])

    def test_the_sentence_says_the_concept_is_no_longer_complete_and_what_waits_on_it(self):
        self.weaken(AT_THE_GATE)
        _wrong, reply, _outcome = self.take(miss_one=True)
        self.assertIn("Needs another look: %s (1 of 2; no longer complete: mastery 75%%, under the 80%% it "
                      "needs; back tomorrow)." % title(self.WEAK), reply["say"])
        self.assertIn("Waiting again until this is solid: %s." % title(self.WAITS), reply["say"])
        self.assertNotIn("Everything held up", reply["say"])

    def test_a_slip_on_a_comfortable_concept_keeps_the_halved_interval_and_stays_complete(self):
        _wrong, reply, outcome = self.take(miss_one=True)
        row = self.row(self.WEAK)
        self.assertTrue(mastery.at_gate(row["mastery"]))
        self.assertEqual(outcome["mastery"]["status_after"], "completed")
        self.assertEqual((row["interval"], row["due"]), (15, day(15)))
        self.assertNotIn("relocked", reply)
        self.assertIn("Needs another look: %s (1 of 2, back on " % title(self.WEAK), reply["say"])
        self.assertNotIn("no longer complete", reply["say"])

    def test_a_milestone_answered_all_right_that_lowers_mastery_also_comes_back_the_next_day(self):
        # Rare: the two right answers push two older right answers in a new setting out of
        # the window, and without them mastery is under the gate.
        self.weaken(HELD_BY_OLD_ANSWERS)
        _wrong, reply, outcome = self.take(miss_one=False)
        row = self.row(self.WEAK)
        self.assertEqual(outcome["score"], {"correct": 2, "total": 2, "percent": 100})
        self.assertEqual(row["mastery"], 0.75)
        self.assertEqual(outcome["mastery"]["status_after"], "in_progress")
        self.assertEqual((row["interval"], row["due"]), (C.INTERVAL_MIN, day(1)),
                         "it used to keep its date, a month away")
        self.assertEqual(outcome["schedule"]["quality"], "held")
        self.assertIn("Answered right, but no longer complete: %s (mastery 75%%; back tomorrow)."
                      % title(self.WEAK), reply["say"])
        self.assertIn("Waiting again until this is solid: %s." % title(self.WAITS), reply["say"])
        self.assertNotIn("Passed", reply["say"], "a milestone's two questions are not a pass or a fail")

    def test_amending_the_slip_away_puts_the_schedule_back_exactly(self):
        self.weaken(AT_THE_GATE)
        before = self.row(self.WEAK)
        wrong, reply, _outcome = self.take(miss_one=True)
        self.assertEqual(self.row(self.WEAK)["due"], day(1))
        amended = quizflow.amend(self.home, self.state, CUR, reply["quiz_id"], {wrong[0]: KEY_ERROR}, START)
        row = self.row(self.WEAK)
        self.assertEqual((row["interval"], row["due"]), (before["interval"], before["due"]))
        self.assertTrue(mastery.at_gate(row["mastery"]))
        self.assertEqual(session.status(self.state, CUR, self.WAITS, START.date())["status"], "available")
        self.assertNotIn("no longer complete", amended["say"])


# --- the mixed sheet: what `session` offers, `quiz plan` plans -----------------------------

class MixedOfferCanAlwaysBePlanned(SheetCase):
    settings = {"daily_goal_minutes": 15}
    DUE = ["alg_001", "alg_002", "alg_003", "alg_019"]

    def due_today(self, ids):
        self.set_rows({cid: completed_row(due=day(0), recent=recent_pass()) for cid in ids})

    def planned(self):
        return [item["id"] for item in self.plan("mixed")["concepts"]]

    def test_a_sheet_offered_for_a_longer_sitting_is_planned(self):
        self.due_today(self.DUE[:3])
        self.assertNotIn("mixed_option", self.build(), "the 15-minute goal fits one review and a lesson")
        offered = self.build(minutes=30)["mixed_option"]["concepts"]
        self.assertEqual(len(offered), 3)
        self.assertEqual(self.planned(), offered, "this used to be refused: the plan was read for 15 minutes")

    def test_a_sheet_offered_for_one_subject_is_planned(self):
        self.due_today(self.DUE[:3])
        offered = self.build(domain="classical_mechanics")["mixed_option"]["concepts"]
        self.assertEqual(self.planned()[:len(offered)], offered)

    def test_every_offer_is_a_leading_part_of_the_planned_sheet(self):
        self.due_today(self.DUE)
        subjects = [None] + [entry["domain"] for entry in CUR.domains()]
        offers = 0
        planned = self.planned()
        for minutes in (None, 5, 10, 15, 20, 30, 45, 60, 120):
            for subject in subjects:
                option = self.build(minutes=minutes, domain=subject).get("mixed_option")
                if option:
                    offers += 1
                    self.assertEqual(planned[:len(option["concepts"])], option["concepts"], (minutes, subject))
        self.assertGreater(offers, 0)
        self.assertLessEqual(len(planned), C.MIXED_MAX_CONCEPTS)

    def test_the_daily_plan_s_own_sheet_is_planned_as_before(self):
        self.settings = {"daily_goal_minutes": 60}
        self.state["settings"]["daily_goal_minutes"] = 60
        self.due_today(self.DUE)
        self.assertEqual(self.planned(), self.build()["mixed_option"]["concepts"])

    def test_fewer_than_three_plain_reviews_due_is_still_refused_and_says_how_many(self):
        self.due_today(self.DUE[:2])
        error = self.assertRaisesCode("E_NOT_ENOUGH_DUE", self.plan, "mixed")
        self.assertIn("at least %d plain reviews due today; 2 are due." % C.MIXED_MIN_DUE, error.message)
        self.assertNotIn("today's plan", error.message, "the plan the tutor read may hold a different number")
        self.assertFalse(self.exists("pending/quiz.json"))

    def test_a_review_after_a_quiz_that_was_not_a_pass_does_not_go_on_the_sheet(self):
        self.due_today(self.DUE[:3])
        self.set_rows({self.DUE[0]: {"recent": [{"date": day(-6), "kind": "review", "percent": 60,
                                                 "passed": False}]}})
        self.assertNotIn("mixed_option", self.build(minutes=60))
        error = self.assertRaisesCode("E_NOT_ENOUGH_DUE", self.plan, "mixed")
        self.assertIn("2 are due", error.message)
        self.assertIn("under the passing score", error.message)

    def test_one_plain_review_is_said_in_the_singular(self):
        self.due_today(self.DUE[:1])
        self.assertIn("1 is due.", self.assertRaisesCode("E_NOT_ENOUGH_DUE", self.plan, "mixed").message)


class MixedOfferThroughTheCommandLine(CliCase):

    def roots(self, n):
        chosen = []
        for cid in SHIPPED.ids():
            if len(chosen) == n:
                break
            if all(pid in chosen for pid in SHIPPED.prereqs(cid)):
                chosen.append(cid)
        return chosen

    def learner(self, due):
        """A learner on the 15-minute goal with `due` plain reviews due today."""
        self.etta("init", "--goal-minutes", "15", "--utc-offset", "0")
        self.etta("placement", "skip")
        state = self.state()
        for cid in self.roots(due):
            store.set_row(state, cid, dict(store.row(state, cid), attempts=2, mastery=1.0, streak=1,
                                           window=[1] * 8 + [3, 3], interval=6, due=NOW[:10],
                                           last_attempt="2026-12-15", last_correct="2026-12-15", awards="qm",
                                           recent=[{"date": "2026-12-15", "kind": "standard", "percent": 100}]))
        store.commit(self.home, state, "test_setup", {})

    def snapshot(self):
        copy = os.path.join(self.tmp, "before")
        shutil.rmtree(copy, True)
        shutil.copytree(self.home, copy)
        return copy

    def assertSameFiles(self, copy):
        def walk(compared):
            self.assertEqual((compared.left_only, compared.right_only, compared.funny_files), ([], [], []))
            _same, different, errors = filecmp.cmpfiles(compared.left, compared.right, compared.common_files,
                                                        shallow=False)
            self.assertEqual((different, errors), ([], []))
            for sub in compared.subdirs.values():
                walk(sub)
        walk(filecmp.dircmp(copy, self.home))

    def test_session_with_minutes_then_quiz_plan(self):
        self.learner(due=3)
        self.assertNotIn("mixed_option", self.etta("session"))
        offered = self.etta("session", "--minutes", "30")["mixed_option"]["concepts"]
        planned = self.etta("quiz", "plan", "--kind", "mixed")
        self.assertEqual([item["id"] for item in planned["concepts"]], offered)
        self.assertEqual(planned["dirty"], ["pending/quiz.json"])

    def test_a_refused_plan_leaves_every_file_as_it_was(self):
        self.learner(due=2)
        before = self.snapshot()
        refused = self.fails("E_NOT_ENOUGH_DUE", "quiz", "plan", "--kind", "mixed")
        self.assertIn("2 are due", refused["message"])
        self.assertIn("one at a time", refused["fix"])
        self.assertSameFiles(before)


# --- the shared record replays these quizzes through the same code -------------------------

class ReplayedSheets(ReplayCase):
    """A sitting set aside on one device and replayed onto the newer record comes out as it
    was recorded: the replay plans and records the sheet again with the engine's own
    functions, so the rules above hold there too."""

    TEN = ("alg_001", "alg_002", "alg_003", "alg_004", "alg_005", "alg_006", "alg_007", "alg_008",
           "alg_019", "alg_020")

    def prepare(self, rows, goal=None):
        """Both devices get these rows (and this daily goal) before their histories part."""
        def call(state):
            if goal:
                state["settings"]["daily_goal_minutes"] = goal
            for cid, values in rows.items():
                store.set_row(state, cid, dict(store.row(state, cid), **values))
            return store.commit(self.other.home, state, "test_setup", {}, replay_at(31))
        self.other.command(replay_at(31), call)
        self.point = self.other.last_seq()
        shutil.rmtree(os.path.dirname(self.mine.home))
        self.mine = self.other.copy_to(self.mine.home)

    def sit_aside_and_replay(self, kind, per_concept, miss=None):
        """This device takes a sheet; the other device saves a note first; the sheet is replayed.
        Returns (the concepts, this device's rows as first recorded, the replay's reply)."""
        mine = self.mine
        planned = mine.command(replay_at(40), lambda state: quizflow.plan(mine.home, state, CUR, kind,
                                                                         replay_at(40)))
        concepts = [entry["id"] for entry in planned["concepts"]]
        wrong = ("q%d" % (concepts.index(miss) * per_concept + 1),) if miss else ()
        mine.quiz(replay_at(41), None, sheet("RS", concepts, per_concept), kind=kind, wrong=wrong)
        recorded = {cid: store.row(mine.state(), cid) for cid in concepts}
        self.other.note(replay_at(45), "Asks for diagrams")
        reply = self.replay(self.set_aside(), now=replay_at(120))
        return concepts, recorded, reply

    def assertSameRows(self, concepts, recorded):
        state = self.mine.state()
        for cid in concepts:
            for field in ("mastery", "window", "interval", "due", "ease", "streak", "attempts", "last_attempt"):
                self.assertEqual(store.row(state, cid)[field], recorded[cid][field], (cid, field))

    def test_a_milestone_slip_under_the_gate_is_replayed_as_it_was_recorded(self):
        rows = {cid: completed_row(last_attempt="2026-12-14", last_correct="2026-12-14", interval=30,
                                   due="2027-01-13") for cid in self.TEN}
        rows["alg_008"].update(window=AT_THE_GATE, mastery=mastery.composite(AT_THE_GATE))
        self.prepare(rows)
        concepts, recorded, reply = self.sit_aside_and_replay("milestone", C.MILESTONE_QUESTIONS_PER_CONCEPT,
                                                              miss="alg_008")
        self.assertEqual((recorded["alg_008"]["interval"], recorded["alg_008"]["due"]),
                         (C.INTERVAL_MIN, "2026-12-22"))
        self.assertEqual((self.kinds(reply["carried"]), reply["not_carried"]), (["quiz"], []))
        self.assertSameRows(concepts, recorded)
        self.assertHealthy()

    def test_a_mixed_sheet_planned_past_the_daily_goal_is_replayed(self):
        due = ("alg_003", "alg_004", "alg_019")
        rows = {cid: completed_row(last_attempt="2026-12-14", last_correct="2026-12-14", interval=7,
                                   due="2026-12-21" if cid in due else "2026-12-28",
                                   recent=[{"date": "2026-12-14", "kind": "standard", "percent": 100}])
                for cid in DUE}
        self.prepare(rows, goal=15)
        state = self.mine.state()
        today = replay_at(40).date()
        self.assertNotIn("mixed_option", session.build(state, CUR, today), "not in the daily plan")
        self.assertEqual(sorted(session.build(state, CUR, today, minutes=45)["mixed_option"]["concepts"]),
                         sorted(due))
        concepts, recorded, reply = self.sit_aside_and_replay("mixed", C.MIXED_QUESTIONS_PER_CONCEPT)
        self.assertEqual(sorted(concepts), sorted(due))
        self.assertEqual((self.kinds(reply["carried"]), reply["not_carried"]), (["quiz"], []))
        self.assertSameRows(concepts, recorded)
        self.assertHealthy()


# --- the check: a begun lesson that goes without it, and one check a day -------------------

class CheckCase(QuizCase):
    """alg_001, alg_002 and alg_003 are placed and never quizzed. alg_019 rests on alg_001,
    trig_001 on alg_002, and alg_004 on alg_003."""

    settings = {"daily_goal_minutes": 60}

    def setUp(self):
        super().setUp()
        self.set_rows({cid: dict(PLACED, due=day(60), last_correct=day(-10))
                       for cid in ("alg_001", "alg_002", "alg_003")})

    def queue(self, days=0, **kwargs):
        return session.build(self.state, CUR, later(days=days).date(), **kwargs)["queue"]

    def kinds(self, **kwargs):
        return [(item["kind"], item["id"]) for item in self.queue(**kwargs)]

    def begin(self, cid, days=-1):
        lessons.start(self.home, self.state, CUR, cid, later(days=days))

    def check(self, cid, wrong=()):
        return self.sit(cid=cid, kind="check", quiz=choice_quiz("C", 6, 1), wrong=wrong)


class BegunLessonWithoutItsCheck(CheckCase):

    def test_with_today_s_check_free_the_begun_lesson_gets_it(self):
        self.begin("trig_001")
        self.assertEqual(self.kinds()[:2], [("check", "alg_002"), ("continue", "trig_001")])
        item = [each for each in self.queue() if each["id"] == "trig_001"][0]
        self.assertEqual(item["why"], "lesson already started")

    def test_with_today_s_check_used_the_plan_says_the_lesson_goes_without_one(self):
        self.begin("trig_001")
        self.check("alg_001")                   # today's check, spent on another topic
        self.assertNotIn(("check", "alg_002"), self.kinds(), "one check a day")
        item = [each for each in self.queue() if each["id"] == "trig_001"][0]
        self.assertEqual(item["kind"], "continue", "a begun lesson always keeps its slot")
        self.assertEqual(item["why"], "lesson already started; %s is placed and not yet checked, and today's "
                                      "check is used: give a quick spoken check first" % title("alg_002"))
        self.assertEqual((self.row("alg_002")["seeded"], self.row("alg_002")["attempts"]), (True, 0))

    def test_the_next_day_the_check_comes_before_the_lesson_again(self):
        self.begin("trig_001")
        self.check("alg_001")
        self.assertEqual(self.kinds(days=1)[:2], [("check", "alg_002"), ("continue", "trig_001")])

    def test_a_lesson_whose_prerequisite_was_checked_today_says_nothing_more(self):
        self.begin("trig_001")
        self.check("alg_002")
        item = [each for each in self.queue() if each["id"] == "trig_001"][0]
        self.assertEqual(item["why"], "lesson already started")


class OneCheckADay(CheckCase):

    def crowd_out(self, cid):
        """Three more quizzes on the checked concept today: `recent` keeps only three."""
        for n, kind in enumerate(("review", "review", "review"), 1):
            self.sit(cid=cid, kind=kind, quiz=choice_quiz("V %d" % (120 + n), 5), now=later(minutes=10 * n))
        recent = self.row(cid)["recent"]
        self.assertEqual(len(recent), C.RECENT_QUIZZES_KEPT)
        self.assertNotIn("check", [quiz["kind"] for quiz in recent])

    def test_the_day_of_the_check_is_kept_on_the_row(self):
        self.assertNotIn("checked_on", self.row("alg_001"))
        self.check("alg_001")
        self.assertEqual(self.row("alg_001")["checked_on"], TODAY)
        self.assertEqual(self.saved()["concepts"]["alg_001"]["checked_on"], TODAY)
        self.assertIn("checked_on", quizflow.TRACKING_FIELDS, "an amendment puts it back")

    def test_no_second_check_after_three_more_quizzes_on_the_checked_concept(self):
        self.check("alg_001")
        self.assertNotIn("check", [kind for kind, _cid in self.kinds()])
        self.crowd_out("alg_001")
        self.assertNotIn("check", [kind for kind, _cid in self.kinds()],
                         "the plan used to offer a second check once `recent` forgot the first")
        self.assertEqual([kind for kind, _cid in self.kinds(days=1)].count("check"), 1, "tomorrow has its own")

    def test_the_brief_names_no_second_check_either(self):
        # alg_005 rests on alg_002 and alg_003: with alg_002 checked today, alg_003 waits.
        today = START.date()
        named = brief.build(self.state, CUR, "alg_005", "lesson", today, home=self.home)["plan"]
        self.assertEqual(named["check_first"]["id"], "alg_002")
        self.check("alg_002")
        self.crowd_out("alg_002")
        plan = brief.build(self.state, CUR, "alg_005", "lesson", today, home=self.home)["plan"]
        self.assertNotIn("check_first", plan)
        tomorrow = brief.build(self.state, CUR, "alg_005", "lesson", later(days=1).date(), home=self.home)["plan"]
        self.assertEqual(tomorrow["check_first"]["id"], "alg_003")

    def test_a_record_from_before_the_field_is_read_from_recent(self):
        self.set_rows({"alg_001": {"attempts": 1, "mastery": 0.9, "window": [1] * 5 + [3], "due": day(6),
                                   "last_attempt": TODAY, "last_correct": TODAY,
                                   "recent": [{"date": TODAY, "kind": "check", "percent": 100}]}})
        self.assertNotIn("checked_on", self.row("alg_001"))
        self.assertTrue(session.checked_on(self.row("alg_001"), TODAY))
        self.assertFalse(session.checked_on(self.row("alg_001"), day(1)))
        self.assertNotIn("check", [kind for kind, _cid in self.kinds()])

    def test_amending_a_check_keeps_its_day_and_an_older_quiz_s_amendment_does_not_lose_it(self):
        reply = self.check("alg_001", wrong=("q1",))
        quizflow.amend(self.home, self.state, CUR, reply["quiz_id"], {"q1": KEY_ERROR}, later(minutes=5))
        self.assertEqual(self.row("alg_001")["checked_on"], TODAY)
        review = self.sit(cid="alg_001", kind="review", quiz=choice_quiz("V 121", 5), wrong=("q1",),
                          now=later(minutes=10))
        quizflow.amend(self.home, self.state, CUR, review["quiz_id"], {"q1": KEY_ERROR}, later(minutes=15))
        self.assertEqual(self.row("alg_001")["checked_on"], TODAY)


# --- a short sitting while a milestone is due ----------------------------------------------

class TooShortWithAMilestoneDue(SheetCase):
    TEN = ["alg_001", "alg_002", "alg_003", "alg_004", "alg_005", "alg_006", "alg_007", "alg_008",
           "alg_019", "alg_020"]

    def complete(self, ids):
        self.set_rows({cid: completed_row(due=day(30), interval=30, recent=recent_pass()) for cid in ids})

    def test_the_flag_without_a_milestone(self):
        self.complete(self.TEN[:9])
        plan = self.build(minutes=10)
        self.assertNotIn("milestone", plan)
        self.assertEqual((plan["queue"][0]["kind"], plan["queue"][0]["est_minutes"]), ("new", C.NEW_MINUTES))
        self.assertIs(plan["too_short"], True)

    def test_the_flag_is_still_there_when_a_milestone_is_due(self):
        self.complete(self.TEN)
        for minutes in (3, 10, C.NEW_MINUTES - 1):
            plan = self.build(minutes=minutes)
            self.assertIs(plan["milestone"]["due"], True)
            self.assertEqual(plan["queue"][0]["est_minutes"], C.NEW_MINUTES)
            self.assertIs(plan.get("too_short"), True,
                          "%d minutes: the first item was compared with the milestone's minutes" % minutes)
        self.assertEqual(self.build(minutes=10)["milestone"],
                         {"due": True, "last": None, "counted": False,
                          "est_minutes": C.MILESTONE_MINUTES_PER_CONCEPT * len(self.TEN)})

    def test_enough_time_is_not_too_short(self):
        self.complete(self.TEN)
        self.assertNotIn("too_short", self.build(minutes=C.NEW_MINUTES))
        self.assertNotIn("too_short", self.build())


# --- what the tutor is told ------------------------------------------------------------------

class Instructions(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.skill = read_text(_paths.SKILL_DIR, "SKILL.md")
        cls.engine = read_text(_paths.SKILL_DIR, "references", "engine.md")
        cls.quizzes = read_text(_paths.SKILL_DIR, "references", "quiz-kinds.md")    # the sheets moved there (C102)
        cls.review_command = read_text(_paths.PLUGIN_DIR, "commands", "review.md")
        cls.spec = read_text(_paths.DESIGN_DIR, "SPEC-2.md")

    def test_a_milestone_slip_can_cost_a_completion_and_the_documents_say_so(self):
        for name, text in (("engine.md", self.engine), ("quiz-kinds.md", self.quizzes), ("SPEC-2.md", self.spec)):
            self.assertIn("no longer complete", text, name)
        self.assertIn("comes back the next day", self.engine)
        self.assertNotIn("not a test they can fail: a slip just brings that concept back sooner.", self.quizzes)

    def test_a_sheet_offered_can_be_planned_and_the_documents_say_so(self):
        self.assertIn("whatever time or subject", self.quizzes)
        self.assertIn("plain reviews due today", self.spec)

    def test_a_begun_lesson_without_its_check_is_described(self):
        self.assertIn("quick spoken check", self.engine)
        self.assertIn("checked_on", self.spec)

    def test_the_week_count_and_the_day_streak_are_told_apart(self):
        self.assertIn("can differ by a day", self.engine)

    def test_the_review_command_offers_the_sheet_the_plan_offers(self):
        self.assertIn("`mixed_option`", self.review_command)
        self.assertNotIn("If three or more are due", self.review_command)

    def test_one_question_at_a_time_is_pointed_to_from_the_quiz_protocol(self):
        step = [line for line in self.skill.splitlines() if "as one numbered sheet in one message" in line]
        self.assertEqual(len(step), 1)
        self.assertIn("`quiz_style`", step[0])

    def test_the_answer_checker_is_used_only_where_there_is_one(self):
        # C391: the rule has one home, amending.md, and the skill's row points there; judging
        # a quiz the first time has the same rule in judging.md.
        line = [each for each in self.skill.splitlines() if '"That answer was right" after a quiz' in each]
        self.assertEqual(len(line), 1)
        self.assertIn("`references/amending.md`", line[0])
        amending = read_text(_paths.SKILL_DIR, "references", "amending.md")
        rule = [each for each in amending.splitlines() if "`answer-checker` agent" in each]
        self.assertEqual(len(rule), 1)
        self.assertIn("when there is one", rule[0])
        self.assertIn("by a different method", rule[0])
        self.assertIn("by a different method", read_text(_paths.SKILL_DIR, "references", "judging.md"))

    def test_the_dashboard_comes_before_the_closing_save_on_a_linked_record(self):
        line = [each for each in self.skill.splitlines() if "run `ETTA dashboard` once" in each]
        self.assertEqual(len(line), 1)
        self.assertIn("sync next --closing", line[0])


if __name__ == "__main__":
    unittest.main()
