"""lessons.py: lesson start / done bookkeeping and tutor notes, on a real home
with the small test curriculum."""

import copy
import hashlib
import os
import shutil
import unittest
from datetime import timedelta
from unittest import mock

from test_flows_core_support import HomeCase, NOW, TODAY, days_from_today, quizzed, seeded

from ettalib import constants as C
from ettalib import gamify, lessons, requestlist, session, store
from ettalib.errors import EttaError

OPEN = "alg_001"        # no prerequisites: open to a brand-new learner
LOCKED = "alg_002"      # needs alg_001


class LessonStartTests(HomeCase):
    def test_start_marks_the_lesson_and_saves_it(self):
        state = self.new_state()
        out = lessons.start(self.home, state, self.cur, OPEN, NOW)
        self.assertEqual(out["concept"], {"id": OPEN, "title": "Real Numbers"})
        self.assertEqual(out["dirty"], ["history/2026-12/2026-12-21.jsonl", "state.json"])
        self.assertEqual(self.reload()["concepts"][OPEN], {"lesson_started": "2026-12-21"})
        last = self.events()[-1]
        self.assertEqual((last["type"], last["payload"]), ("lesson_start", {"concept": OPEN}))

    def test_started_date_is_set_the_first_time_only(self):
        state = self.new_state()
        lessons.start(self.home, state, self.cur, OPEN, NOW)
        lessons.start(self.home, state, self.cur, OPEN, NOW + timedelta(days=3))
        self.assertEqual(self.reload()["concepts"][OPEN]["lesson_started"], "2026-12-21")
        self.assertEqual([e["type"] for e in self.events()][-2:], ["lesson_start", "lesson_start"])

    def test_a_started_lesson_shows_as_in_progress_and_is_offered_first(self):
        state = self.new_state()
        self.assertEqual(session.status(state, self.cur, OPEN, TODAY)["status"], "available")
        lessons.start(self.home, state, self.cur, OPEN, NOW)
        self.assertEqual(session.status(state, self.cur, OPEN, TODAY)["status"], "in_progress")
        first = session.build(state, self.cur, TODAY)["queue"][0]
        self.assertEqual((first["id"], first["kind"]), (OPEN, "continue"))

    def test_locked_concept_is_refused_and_nothing_is_saved(self):
        state = self.new_state()
        before = copy.deepcopy(state["concepts"])
        seq = state["seq"]
        with self.assertRaises(EttaError) as caught:
            lessons.start(self.home, state, self.cur, LOCKED, NOW)
        error = caught.exception
        self.assertEqual(error.code, "E_LOCKED")
        self.assertIn("Real Numbers", error.message)     # the prerequisite, by title
        self.assertIn("testout", error.fix)
        self.assertEqual(state["concepts"], before)
        self.assertEqual(self.reload()["seq"], seq)

    def test_the_learner_may_begin_a_locked_concept_without_its_prerequisites(self):
        # 1.22: "I want to do this now" had no answer but the prerequisites. Skipping them is the learner's
        # choice: the topic is open from then on, and nothing skipped is marked as known.
        state = self.new_state()
        with self.assertRaises(EttaError) as caught:
            lessons.start(self.home, state, self.cur, LOCKED, NOW)
        self.assertIn("lesson start %s --skip-prerequisites" % LOCKED, caught.exception.fix)
        out = lessons.start(self.home, state, self.cur, LOCKED, NOW, skip_prerequisites=True)
        self.assertEqual(out["skipped_prerequisites"], [{"id": OPEN, "title": "Real Numbers"}])
        self.assertEqual(self.events()[-1]["payload"], {"concept": LOCKED, "skipped_prerequisites": [OPEN]})
        self.assertEqual(list(self.reload()["concepts"]), [LOCKED])
        self.assertEqual(session.status(state, self.cur, LOCKED, TODAY)["status"], "in_progress")
        self.assertEqual(session.status(state, self.cur, OPEN, TODAY)["status"], "available")
        first = session.build(state, self.cur, TODAY)["queue"][0]
        self.assertEqual((first["id"], first["why"]), (LOCKED, "lesson already started"))
        lessons.done(self.home, state, self.cur, LOCKED, NOW)      # and it goes on to its quiz like any other
        first = session.build(state, self.cur, TODAY)["queue"][0]
        self.assertEqual((first["id"], first["why"]), (LOCKED, "lesson done; the quiz is next"))

    def test_a_choice_to_jump_needs_no_second_word_at_the_lesson(self):
        # 1.23: on the jump route, and for a topic asked for so with `next`, the plan offers the topic, and its
        # lesson starts like any other. What it rests on is still named.
        fresh = self.new_state()
        for chosen in ("route", "request"):
            state = copy.deepcopy(fresh)
            shutil.rmtree(self.home)
            store.init_home(self.home, {}, {}, NOW)
            if chosen == "route":
                state["learner"]["target"] = self.cur.domain(LOCKED)
                state["settings"]["route"] = "jump"
            else:
                requestlist.add(self.home, state, self.cur, LOCKED, "lesson", TODAY, NOW, skip_prerequisites=True)
            self.assertEqual(session.status(state, self.cur, LOCKED, TODAY)["status"], "available", chosen)
            out = lessons.start(self.home, state, self.cur, LOCKED, NOW)
            self.assertEqual(out["skipped_prerequisites"], [{"id": OPEN, "title": "Real Numbers"}], chosen)
            self.assertEqual(self.events()[-1]["payload"], {"concept": LOCKED, "skipped_prerequisites": [OPEN]})
            self.assertEqual(state.get("requests") or [], [], chosen)
            self.assertEqual(session.status(state, self.cur, LOCKED, TODAY)["status"], "in_progress", chosen)

    def test_skipping_says_nothing_when_there_is_nothing_to_skip(self):
        state = self.new_state()
        out = lessons.start(self.home, state, self.cur, OPEN, NOW, skip_prerequisites=True)
        self.assertNotIn("skipped_prerequisites", out)
        self.assertEqual(self.events()[-1]["payload"], {"concept": OPEN})

    def test_concept_opens_once_its_prerequisite_is_held(self):
        state = self.new_state()
        quizzed(state, OPEN, mastery=0.9)
        out = lessons.start(self.home, state, self.cur, LOCKED, NOW)
        self.assertEqual(out["concept"]["id"], LOCKED)

    def test_placed_prerequisite_also_opens_it(self):
        state = self.new_state()
        seeded(state, OPEN)
        lessons.start(self.home, state, self.cur, LOCKED, NOW)
        self.assertEqual(state["concepts"][LOCKED]["lesson_started"], "2026-12-21")

    def test_unknown_concept(self):
        state = self.new_state()
        with self.assertRaises(EttaError) as caught:
            lessons.start(self.home, state, self.cur, "alg_999", NOW)
        self.assertEqual(caught.exception.code, "E_UNKNOWN_CONCEPT")


class LessonPageTitleTests(HomeCase):
    """1.22: every saved page showed its title twice, the engine's and the one the tutor began the notes with."""

    # (what the tutor wrote, what stands under the page's header)
    CASES = (("# Real Numbers\n\n## The idea\n\nA line.", "## The idea\n\nA line."),
             ("# Real numbers, in short\n\nA line.", "A line."),
             ("No title.\n\nA line.", "No title.\n\nA line."),
             ("# The idea\n\nA.\n\n# Example\n\nB.", "# The idea\n\nA.\n\n# Example\n\nB."),    # sections
             ("# Nothing else", "# Nothing else"))

    def test_a_page_has_one_title_and_loses_nothing_else(self):
        state = self.new_state()
        for wrote, kept in self.CASES:
            with self.subTest(wrote=wrote):
                page = lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text=wrote)["notes_path"]
                self.assertTrue(self.read(page).startswith("# Real Numbers\n"))
                self.assertEqual(self.read(page).split("\n---\n\n", 1)[1], kept + "\n")
                lessons.rewrite_notes(self.home, state, self.cur, OPEN, NOW, wrote)
                self.assertEqual(self.read(page).split("\n---\n\n", 1)[1], "*Corrected 2026-12-21.*\n\n" + kept + "\n")


class FirstLessonTests(HomeCase):
    """`first_lesson` tells the tutor to explain how a lesson runs, once."""

    def test_a_fresh_record_starts_its_first_lesson(self):
        state = self.new_state()
        self.assertIs(lessons.start(self.home, state, self.cur, OPEN, NOW)["first_lesson"], True)

    def test_placement_and_a_passed_testout_finish_no_lesson(self):
        state = self.new_state()
        seeded(state, OPEN)                                   # placed by the placement quiz
        quizzed(state, "alg_002", mastery=0.9)                # a test-out that passed
        out = lessons.start(self.home, state, self.cur, "alg_003", NOW)
        self.assertIs(out["first_lesson"], True)

    def test_after_one_finished_lesson_the_key_is_left_out(self):
        state = self.new_state()
        lessons.start(self.home, state, self.cur, OPEN, NOW)
        lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(minutes=10))
        quizzed(state, OPEN, mastery=0.9)
        out = lessons.start(self.home, state, self.cur, LOCKED, NOW + timedelta(minutes=20))
        self.assertNotIn("first_lesson", out)

    def test_starting_the_same_unfinished_lesson_again_is_still_the_first(self):
        state = self.new_state()
        lessons.start(self.home, state, self.cur, OPEN, NOW)
        again = lessons.start(self.home, state, self.cur, OPEN, NOW + timedelta(minutes=5))
        self.assertIs(again["first_lesson"], True)


class RequestTests(HomeCase):
    def test_starting_a_requested_lesson_takes_it_off_the_list(self):
        state = self.new_state()
        state["requests"] = [{"id": OPEN, "kind": "testout", "date": "2026-12-20"},
                             {"id": OPEN, "kind": "lesson", "date": "2026-12-20"},
                             {"id": "alg_003", "kind": "lesson", "date": "2026-12-20"}]
        lessons.start(self.home, state, self.cur, OPEN, NOW)
        self.assertEqual(self.reload()["requests"], [{"id": OPEN, "kind": "testout", "date": "2026-12-20"},
                                                     {"id": "alg_003", "kind": "lesson", "date": "2026-12-20"}])

    def test_finishing_a_requested_lesson_that_was_never_started_takes_it_off_too(self):
        # A lesson taught with `lesson done` alone left the plan saying "you asked for this" the day after.
        state = self.new_state()
        state["requests"] = [{"id": OPEN, "kind": "lesson", "date": "2026-12-20"},
                             {"id": "alg_003", "kind": "lesson", "date": "2026-12-20"}]
        lessons.done(self.home, state, self.cur, OPEN, NOW)
        self.assertEqual([request["id"] for request in self.reload()["requests"]], ["alg_003"])

    def test_of_a_lesson_and_a_test_out_on_one_topic_the_last_asked_for_counts(self):
        # "I want this next", then "I know it already, test me": the lesson hid the test-out.
        state = self.new_state()
        for cid, kind in ((OPEN, "lesson"), ("alg_003", "lesson"), (OPEN, "testout")):
            requestlist.add(self.home, state, self.cur, cid, kind, TODAY, NOW)
        self.assertEqual([(request["id"], request["kind"]) for request in self.reload()["requests"]],
                         [("alg_003", "lesson"), (OPEN, "testout")])

    def test_drop_request_says_whether_there_was_one(self):
        state = {"requests": [{"id": OPEN, "kind": "lesson", "date": "2026-12-20"}]}
        self.assertFalse(requestlist.drop(state, OPEN, "testout"))
        self.assertTrue(requestlist.drop(state, OPEN, "lesson"))
        self.assertEqual(state["requests"], [])
        self.assertFalse(requestlist.drop({}, OPEN, "lesson"))


class LessonNotesTests(HomeCase):
    """C082: correcting a saved lesson page used to mean running `lesson done` again, which
    also recorded a lesson taken that day (the lesson date, the streak, a history event, and
    through the lesson date a shorter next review). `lesson notes` rewrites the page and
    records no lesson. C411: it does record that the page was replaced, as one event of its
    own, so that a shared record and an export know of the page."""

    PAGE = "lessons/algebra/alg_001-real-numbers.md"

    def folder_bytes(self):
        found = {}
        for folder, _dirs, files in os.walk(self.home):
            for name in files:
                path = os.path.join(folder, name)
                if os.sep + "lessons" + os.sep not in path:
                    with open(path, "rb") as handle:
                        found[os.path.relpath(path, self.home).replace(os.sep, "/")] = handle.read()
        return found

    def page_digest(self):
        with open(os.path.join(self.home, *self.PAGE.split("/")), "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()

    def page_as_it_is(self):
        """The page's bytes and modification time, or None."""
        path = os.path.join(self.home, *self.PAGE.split("/"))
        return (self.page_digest(), os.stat(path).st_mtime_ns) if os.path.exists(path) else None

    def test_a_corrected_page_replaces_the_page_and_changes_nothing_else(self):
        state = self.new_state()
        lessons.start(self.home, state, self.cur, OPEN, NOW)
        done = lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text="first version")
        before, kept, events, was = self.folder_bytes(), copy.deepcopy(state), self.events(), self.page_digest()
        out = lessons.rewrite_notes(self.home, state, self.cur, OPEN, NOW + timedelta(days=9), "corrected version\n")
        # C411: this test once required "dirty" to name the page alone, every other file of the
        # folder to be byte for byte the same and the state to be unchanged: the corrected page
        # was written and nothing was saved. The correction is now one event, "lesson_notes",
        # so the save's own files are named too and the state moves on by that one save.
        self.assertEqual(out, {"concept": {"id": OPEN, "title": "Real Numbers"},
                               "notes_path": done["notes_path"], "lesson_done": "2026-12-21",
                               "dirty": ["history/2026-12/2026-12-30.jsonl", "state.json", done["notes_path"]]})
        text = self.read(out["notes_path"])
        self.assertNotIn("first version", text)
        self.assertTrue(text.endswith("---\n\n*Corrected 2026-12-30.*\n\ncorrected version\n"), text[-80:])
        self.assertIn(OPEN + " \u00b7 2026-12-21", text, "the header keeps the day of the lesson")
        self.assertEqual(os.listdir(os.path.join(self.home, "lessons", "algebra")), ["alg_001-real-numbers.md"])
        # One event, which names the page and what it held before and holds now.
        added = self.events()[len(events):]
        self.assertEqual([(event["type"], event["payload"]) for event in added],
                         [("lesson_notes", {"concept": OPEN, "notes": self.PAGE, "was": was,
                                            "now": self.page_digest()})])
        self.assertNotEqual(was, self.page_digest())
        self.assertEqual((added[0]["patch"]["concepts"], added[0]["patch"]["activity"]["seconds"]), ({}, {}),
                         "the save changed no concept's row and counted no study time")
        # No credit of any kind: the record is the same but for the count and time of its last save.
        saved = {"seq": kept["seq"] + 1, "updated_at": "2026-12-30T15:00:00Z",
                 "activity": dict(kept["activity"], last_event_at="2026-12-30T15:00:00Z",
                                  last_event_kind="lesson_notes")}
        def public(record):
            """The record without what store.commit keeps beside it in memory."""
            return {key: value for key, value in record.items() if not key.startswith("_")}
        self.assertEqual(public(state), public(dict(kept, **saved)))
        self.assertEqual(state["activity"]["seconds"], kept["activity"]["seconds"])
        # And of the folder's other files, only the save's own differ.
        after = self.folder_bytes()
        changed = sorted(rel for rel in set(before) | set(after) if before.get(rel) != after.get(rel))
        self.assertEqual([rel for rel in changed if not rel.startswith("backups/")],
                         ["history/2026-12/2026-12-30.jsonl", "state.json", "state.json.bak"])
        self.assertEqual(len(after["history/2026-12/2026-12-30.jsonl"].splitlines()), 1)

    def test_a_correction_sent_again_is_saved_again_and_says_the_page_did_not_change(self):
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text="first version")
        when = NOW + timedelta(days=9)
        lessons.rewrite_notes(self.home, state, self.cur, OPEN, when, "corrected version")
        lessons.rewrite_notes(self.home, state, self.cur, OPEN, when + timedelta(minutes=1), "corrected version")
        first, second = [event["payload"] for event in self.events()[-2:]]
        self.assertEqual((second["was"], second["now"]), (first["now"], first["now"]))

    def test_a_correction_that_could_not_be_saved_leaves_the_page_as_it_was(self):
        # C454. Failed before the fix: the page stayed corrected with no event to say so, and the
        # command sent again saved an event whose "was" named the corrected page itself.
        for page in (None, "first version"):
            with self.subTest(page=page):
                state = self.new_state()
                lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text=page)
                before, was, when = self.page_as_it_is(), self.page_digest() if page else None, NOW + timedelta(days=9)
                for step, error in (("_append_line", OSError("simulated: the disk is full")),
                                    ("_save_lock", EttaError("E_BUSY", "Another command is running.", "Wait."))):
                    with mock.patch.object(store, step, side_effect=error):
                        with self.assertRaises(EttaError):
                            lessons.rewrite_notes(self.home, state, self.cur, OPEN, when, "corrected version")
                    self.assertEqual(self.page_as_it_is(), before)
                lessons.rewrite_notes(self.home, state, self.cur, OPEN, when, "corrected version")
                self.assertEqual(self.events()[-1]["payload"]["was"], was)
                self.assertIn("corrected version", self.read(self.PAGE))
                shutil.rmtree(self.home)

    def test_a_page_that_cannot_be_read_is_not_replaced(self):
        # It could not be put back if the save failed.
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text="first version")
        before = self.page_as_it_is()
        with mock.patch("builtins.open", side_effect=PermissionError("simulated")):
            with self.assertRaises(EttaError) as caught:
                lessons.rewrite_notes(self.home, state, self.cur, OPEN, NOW + timedelta(days=9), "corrected version")
        self.assertEqual((caught.exception.code, self.page_as_it_is()), ("E_BAD_FILE", before))

    def test_a_correction_that_was_saved_before_the_error_keeps_its_page(self):
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text="first version")
        with mock.patch.object(store, "_keep_safety_copies", side_effect=OSError("simulated")):
            with self.assertRaises(EttaError):
                lessons.rewrite_notes(self.home, state, self.cur, OPEN, NOW + timedelta(days=9), "corrected version")
        self.assertEqual(self.events()[-1]["payload"]["now"], self.page_digest())
        self.assertIn("corrected version", self.read(self.PAGE))

    def test_a_page_is_corrected_only_for_a_finished_lesson_and_with_text(self):
        state = self.new_state()
        for begun in (False, True):
            with self.assertRaises(EttaError) as caught:
                lessons.rewrite_notes(self.home, state, self.cur, OPEN, NOW, "a page")
            self.assertEqual(caught.exception.code, "E_USAGE")
            self.assertIn("lesson done", caught.exception.fix)
            if not begun:
                lessons.start(self.home, state, self.cur, OPEN, NOW)
        lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text="first version")
        for empty in (None, "", "  \n"):
            with self.assertRaises(EttaError) as caught:
                lessons.rewrite_notes(self.home, state, self.cur, OPEN, NOW, empty)
            self.assertEqual(caught.exception.code, "E_USAGE")
        self.assertIn("first version", self.read("lessons/algebra/alg_001-real-numbers.md"))

    def test_a_lesson_finished_without_a_page_can_be_given_one(self):
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW)
        self.assertEqual(state["concepts"][OPEN]["notes"], "")
        out = lessons.rewrite_notes(self.home, state, self.cur, OPEN, NOW + timedelta(days=1), "the page")
        self.assertIn("the page", self.read(out["notes_path"]))
        # C411: the event says that no page was there before, and the record names the new one.
        last = self.events()[-1]
        self.assertEqual((last["type"], last["payload"]),
                         ("lesson_notes", {"concept": OPEN, "notes": self.PAGE, "was": None,
                                           "now": self.page_digest()}))
        self.assertEqual(self.reload()["concepts"][OPEN]["notes"], self.PAGE)
        self.assertEqual(last["patch"]["concepts"], {OPEN: dict(self.reload()["concepts"][OPEN])})

    def test_a_page_of_a_lesson_finished_before_1_16_is_recorded_when_it_is_corrected(self):
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text="first version")
        del state["concepts"][OPEN]["notes"]            # as 1.15 saved the row
        store.commit(self.home, state, "test_setup", {}, NOW)
        before = copy.deepcopy(state["concepts"][OPEN])
        lessons.rewrite_notes(self.home, state, self.cur, OPEN, NOW + timedelta(days=1), "the page")
        self.assertEqual(self.reload()["concepts"][OPEN], dict(before, notes=self.PAGE))


class LessonDoneTests(HomeCase):
    def test_xp_is_given_exactly_once_across_repeated_calls(self):
        state = self.new_state()
        lessons.start(self.home, state, self.cur, OPEN, NOW)
        first = lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(minutes=10))
        self.assertEqual(first["xp"], [{"amount": C.LESSON_XP, "reason": "lesson:" + OPEN}])
        self.assertEqual(state["xp"]["total"], C.LESSON_XP)

        again = lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(minutes=11))
        self.assertEqual(again["xp"], [])
        # ... also from a fresh load (a new script run), and on a later day
        state = self.reload()
        later = lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(days=2))
        self.assertEqual(later["xp"], [])
        lessons.start(self.home, state, self.cur, OPEN, NOW + timedelta(days=2, minutes=1))
        lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(days=2, minutes=5))

        saved = self.reload()
        self.assertEqual(saved["xp"]["total"], C.LESSON_XP)
        self.assertEqual(saved["concepts"][OPEN]["awards"], "l")
        self.assertEqual([e["payload"]["xp"] for e in self.events() if e["type"] == "lesson_done"],
                         [C.LESSON_XP, 0, 0, 0])

    def test_a_lesson_finished_without_notes_says_in_its_event_that_it_wrote_no_page(self):
        # C411: a lesson_done named its page only when it wrote one, and said nothing when
        # it wrote none. Nor does an event written by 1.15.0 say anything, also when it did
        # write a page, so a replay could not tell the two apart. Now the event says "".
        state = self.new_state()
        lessons.start(self.home, state, self.cur, OPEN, NOW)
        lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(minutes=5))
        with_page = lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(minutes=9), notes_text="A page.")
        lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(minutes=12))
        done = [event["payload"] for event in self.events() if event["type"] == "lesson_done"]
        self.assertEqual([payload["notes"] for payload in done], ["", with_page["notes_path"], ""])
        self.assertEqual(list(done[0]), ["concept", "rungs", "worked", "xp", "notes"], "after the fields it had")
        # The row goes on naming the page the lesson has: the last lesson wrote none, and
        # the page of the one before it is still the lesson's page.
        self.assertEqual(self.reload()["concepts"][OPEN]["notes"], with_page["notes_path"])

    def test_done_records_dates_and_touches_the_streak(self):
        state = self.new_state()
        lessons.start(self.home, state, self.cur, OPEN, NOW)
        out = lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(minutes=10))
        self.assertEqual(out["concept"], {"id": OPEN, "title": "Real Numbers"})
        self.assertIsNone(out["notes_path"])
        self.assertEqual(out["dirty"], ["history/2026-12/2026-12-21.jsonl", "state.json"])
        self.assertNotIn("level", out)
        saved = self.reload()
        # C414: this test once required these three fields and no other. A lesson finished for the
        # first time without a notes page now says so in its row ("notes" is ""), so that an
        # export of a working copy need not wonder whether a page is missing.
        self.assertEqual(saved["concepts"][OPEN],
                         {"lesson_started": "2026-12-21", "lesson_done": "2026-12-21", "awards": "l", "notes": ""})
        self.assertEqual(saved["streak"], {"current": 1, "longest": 1, "last_active": "2026-12-21",
                                           "previous_active": None})
        self.assertFalse(os.path.exists(os.path.join(self.home, "lessons")))

        # the next day the streak grows and lesson_done moves to the latest lesson
        lessons.done(self.home, saved, self.cur, OPEN, NOW + timedelta(days=1))
        saved = self.reload()
        self.assertEqual(saved["streak"]["current"], 2)
        self.assertEqual(saved["streak"]["previous_active"], "2026-12-21")   # the study day before
        self.assertEqual(saved["concepts"][OPEN]["lesson_done"], "2026-12-22")
        self.assertEqual(saved["concepts"][OPEN]["lesson_started"], "2026-12-21")

    def test_done_never_touches_mastery_or_the_schedule(self):
        state = self.new_state()
        quizzed(state, OPEN, mastery=0.5, attempts=2, due_in=1)
        before = store.row(state, OPEN)
        lessons.done(self.home, state, self.cur, OPEN, NOW)
        after = store.row(state, OPEN)
        for key in ("mastery", "ease", "interval", "due", "attempts", "streak", "window",
                    "last_attempt", "last_correct", "mistakes"):
            self.assertEqual(after[key], before[key], key)

    def test_notes_file_is_written_with_a_header(self):
        state = self.new_state()
        lessons.start(self.home, state, self.cur, OPEN, NOW)
        notes = "## Key idea\n\nEvery integer is a rational number.\n\n- naturals \u2282 integers\n"
        out = lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text=notes)
        path = "lessons/algebra/alg_001-real-numbers.md"
        self.assertEqual(out["notes_path"], path)
        self.assertEqual(out["dirty"], ["history/2026-12/2026-12-21.jsonl", "state.json", path])

        text = self.read(path)
        lines = text.split("\n")
        self.assertEqual(lines[0], "# Real Numbers")
        self.assertIn("Algebra", lines[2])
        self.assertIn("Numbers and Operations", lines[2])      # the module
        self.assertIn("alg_001", lines[2])
        self.assertIn("2026-12-21", lines[2])
        objectives = self.cur.concept(OPEN)["learning_objectives"]
        self.assertTrue(objectives)
        for objective in objectives:
            self.assertIn("- " + objective, lines)
        header, body = text.split("\n---\n", 1)
        self.assertNotIn("Key idea", header)
        self.assertEqual(body.strip(), notes.strip())
        self.assertTrue(text.endswith("\n"))

    def test_notes_file_is_replaced_by_a_later_lesson(self):
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text="first version")
        out = lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(days=1), notes_text="second version")
        text = self.read(out["notes_path"])
        self.assertIn("second version", text)
        self.assertNotIn("first version", text)
        self.assertIn("2026-12-22", text)
        self.assertEqual(os.listdir(os.path.join(self.home, "lessons", "algebra")),
                         ["alg_001-real-numbers.md"])

    def test_blank_notes_write_no_file(self):
        state = self.new_state()
        out = lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text="  \n ")
        self.assertIsNone(out["notes_path"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "lessons")))

    def test_explain_info_is_stored_when_rungs_were_used(self):
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW, rungs=2, worked="analogy")
        self.assertEqual(self.reload()["concepts"][OPEN]["explain"], {"rungs": 2, "worked": "analogy"})
        event = self.events()[-1]
        self.assertEqual((event["payload"]["rungs"], event["payload"]["worked"]), (2, "analogy"))

    def test_no_explain_info_without_rungs(self):
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW, rungs=0, worked="analogy")
        self.assertNotIn("explain", self.reload()["concepts"][OPEN])

    def test_later_lesson_updates_rungs_and_keeps_the_strategy_unless_a_new_one_is_given(self):
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW, rungs=3, worked="analogy")
        lessons.done(self.home, state, self.cur, OPEN, NOW, rungs=1)
        self.assertEqual(state["concepts"][OPEN]["explain"], {"rungs": 1, "worked": "analogy"})
        lessons.done(self.home, state, self.cur, OPEN, NOW, rungs=0)
        self.assertEqual(state["concepts"][OPEN]["explain"], {"rungs": 1, "worked": "analogy"})
        lessons.done(self.home, state, self.cur, OPEN, NOW, rungs=2, worked="scaffold")
        self.assertEqual(self.reload()["concepts"][OPEN]["explain"], {"rungs": 2, "worked": "scaffold"})

    def test_explain_values_are_bounded(self):
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW, rungs=500, worked="  Worked   EXAMPLE " + "x" * 200)
        explain = state["concepts"][OPEN]["explain"]
        self.assertEqual(explain["rungs"], lessons.EXPLAIN_RUNGS_MAX)
        self.assertTrue(explain["worked"].startswith("worked example x"))
        self.assertEqual(len(explain["worked"]), lessons.STRATEGY_MAX_CHARS)
        self.assertTrue(explain["worked"].endswith(lessons.ELLIPSIS))

        lessons.done(self.home, state, self.cur, "alg_001", NOW, rungs=-4, worked="x")
        self.assertEqual(state["concepts"][OPEN]["explain"]["rungs"], lessons.EXPLAIN_RUNGS_MAX,
                         "a negative count is treated as none, so nothing changes")

    def test_done_without_start_marks_both(self):
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW)
        row = self.reload()["concepts"][OPEN]
        self.assertEqual((row["lesson_started"], row["lesson_done"]), ("2026-12-21", "2026-12-21"))

    def test_done_on_a_locked_concept_is_refused_with_no_xp(self):
        state = self.new_state()
        seq = state["seq"]
        with self.assertRaises(EttaError) as caught:
            lessons.done(self.home, state, self.cur, LOCKED, NOW, notes_text="should not be written")
        self.assertEqual(caught.exception.code, "E_LOCKED")
        saved = self.reload()
        self.assertEqual((saved["seq"], saved["xp"]["total"], saved["concepts"]), (seq, 0, {}))
        self.assertFalse(os.path.exists(os.path.join(self.home, "lessons")))

    def test_level_is_reported_only_when_it_changes(self):
        state = self.new_state()
        state["xp"]["total"] = C.LEVEL_STEP - C.LESSON_XP
        out = lessons.done(self.home, state, self.cur, OPEN, NOW)
        self.assertEqual(out["level"]["level"], 2)
        self.assertEqual(out["level"]["title"], C.LEVEL_TITLES[1])
        self.assertNotIn("level", lessons.done(self.home, state, self.cur, OPEN, NOW))

    def test_lesson_time_is_credited_between_start_and_done(self):
        state = self.new_state()
        lessons.start(self.home, state, self.cur, OPEN, NOW)
        lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(minutes=9))
        self.assertEqual(store.minutes_on(self.reload(), "2026-12-21"), 9)


class TeachAgainTests(HomeCase):
    def test_a_lesson_on_a_completed_concept_earns_no_lesson_xp(self):
        state = self.new_state()
        quizzed(state, OPEN, mastery=0.95, attempts=2)
        out = lessons.done(self.home, state, self.cur, OPEN, NOW, notes_text="the same idea, slower")
        self.assertEqual(out["xp"], [])
        self.assertTrue(out["again"])
        self.assertEqual(out["notes_path"], "lessons/algebra/alg_001-real-numbers.md")
        saved = self.reload()
        self.assertEqual(saved["xp"]["total"], 0)
        self.assertNotIn("l", saved["concepts"][OPEN].get("awards", ""))
        self.assertEqual(saved["concepts"][OPEN]["lesson_done"], "2026-12-21")
        event = self.events()[-1]
        self.assertEqual((event["type"], event["payload"]["xp"], event["payload"]["again"]),
                         ("lesson_done", 0, True))

    def test_the_streak_still_counts_a_lesson_taught_again(self):
        state = self.new_state()
        quizzed(state, OPEN, mastery=0.95, attempts=2)
        lessons.done(self.home, state, self.cur, OPEN, NOW)
        self.assertEqual(self.reload()["streak"]["last_active"], "2026-12-21")

    def test_a_quizzed_concept_not_yet_completed_still_earns_its_first_lesson_xp(self):
        state = self.new_state()
        quizzed(state, OPEN, mastery=0.4, attempts=1)
        out = lessons.done(self.home, state, self.cur, OPEN, NOW)
        self.assertEqual(out["xp"], [{"amount": C.LESSON_XP, "reason": "lesson:" + OPEN}])
        self.assertNotIn("again", out)
        self.assertNotIn("again", self.events()[-1]["payload"])

    def test_a_placed_concept_never_quizzed_is_a_first_lesson(self):
        state = self.new_state()
        seeded(state, OPEN)
        out = lessons.done(self.home, state, self.cur, OPEN, NOW)
        self.assertEqual(out["xp"], [{"amount": C.LESSON_XP, "reason": "lesson:" + OPEN}])
        self.assertNotIn("again", out)

    def test_lesson_xp_is_booked_on_its_day(self):
        state = self.new_state()
        lessons.done(self.home, state, self.cur, OPEN, NOW)
        quizzed(state, OPEN, mastery=0.95)
        lessons.done(self.home, state, self.cur, LOCKED, NOW + timedelta(days=1))
        self.assertEqual(self.reload()["xp"]["by_day"],
                         {"2026-12-21": C.LESSON_XP, "2026-12-22": C.LESSON_XP})


class LessonBadgeTests(HomeCase):
    def test_a_badge_reached_by_lesson_xp_is_returned_logged_and_kept(self):
        state = self.new_state()
        threshold = 100 * gamify.XP_SCALE
        state["xp"]["total"] = threshold - C.LESSON_XP
        out = lessons.done(self.home, state, self.cur, OPEN, NOW)
        self.assertEqual([badge["id"] for badge in out["badges"]], ["xp_100"])
        self.assertEqual(out["badges"][0]["earned"], "2026-12-21")
        self.assertEqual(out["badges"][0]["requirement"], "Earn %d XP" % threshold)
        self.assertEqual(self.events()[-1]["payload"]["badges"], ["xp_100"])
        self.assertEqual(self.reload()["badges"], {"xp_100": "2026-12-21"})

    def test_a_streak_badge_can_come_from_a_lesson(self):
        state = self.new_state()
        state["streak"] = {"current": 2, "longest": 2, "last_active": days_from_today(-1)}
        out = lessons.done(self.home, state, self.cur, OPEN, NOW)
        self.assertEqual([badge["id"] for badge in out["badges"]], ["streak_3"])

    def test_no_badges_key_when_nothing_new_is_earned(self):
        state = self.new_state()
        out = lessons.done(self.home, state, self.cur, OPEN, NOW)
        self.assertNotIn("badges", out)
        self.assertNotIn("badges", self.events()[-1]["payload"])

    def test_a_badge_is_earned_once(self):
        state = self.new_state()
        state["xp"]["total"] = 100 * gamify.XP_SCALE
        self.assertEqual([b["id"] for b in lessons.done(self.home, state, self.cur, OPEN, NOW)["badges"]],
                         ["xp_100"])
        again = lessons.done(self.home, state, self.cur, OPEN, NOW + timedelta(days=4))
        self.assertNotIn("badges", again)
        self.assertEqual(self.reload()["badges"], {"xp_100": "2026-12-21"})


class AddNoteTests(HomeCase):
    def test_note_is_stored_newest_first_with_its_date(self):
        state = self.new_state()
        lessons.add_note(self.home, state, "Prefers worked examples before theory", NOW)
        out = lessons.add_note(self.home, state, "Works in short evening sessions", NOW + timedelta(days=1))
        self.assertEqual(out["note"], {"date": "2026-12-22", "text": "Works in short evening sessions"})
        self.assertEqual(out["notes"], 2)
        self.assertEqual(out["dirty"], ["history/2026-12/2026-12-22.jsonl", "state.json"])
        self.assertEqual(self.reload()["learner"]["notes"], [
            {"date": "2026-12-22", "text": "Works in short evening sessions"},
            {"date": "2026-12-21", "text": "Prefers worked examples before theory"},
        ])
        last = self.events()[-1]
        self.assertEqual((last["type"], last["payload"]), ("note", {"text": "Works in short evening sessions"}))

    def test_only_the_newest_notes_are_kept(self):
        state = self.new_state()
        for n in range(C.NOTES_KEPT + 3):
            out = lessons.add_note(self.home, state, "observation %d" % n, NOW)
        self.assertEqual(out["notes"], C.NOTES_KEPT)
        texts = [note["text"] for note in self.reload()["learner"]["notes"]]
        self.assertEqual(len(texts), C.NOTES_KEPT)
        self.assertEqual(texts[0], "observation %d" % (C.NOTES_KEPT + 2))
        self.assertEqual(texts[-1], "observation 3")

    def test_a_long_note_is_refused_never_cut(self):
        state = self.new_state()
        self.assertEqual(C.NOTE_MAX_CHARS, 400)
        exactly = "a" * C.NOTE_MAX_CHARS
        self.assertEqual(lessons.add_note(self.home, state, exactly, NOW)["note"]["text"], exactly)
        self.assertEqual(self.reload()["learner"]["notes"][0]["text"], exactly)     # saved whole
        seq = self.reload()["seq"]
        with self.assertRaises(EttaError) as caught:
            lessons.add_note(self.home, state, "b" * (C.NOTE_MAX_CHARS + 1), NOW)
        error = caught.exception
        self.assertEqual(error.code, "E_NOTE_TOO_LONG")
        self.assertEqual(error.message, "The note is 401 characters; at most 400 are kept. Nothing was saved.")
        self.assertEqual(error.fix, "Shorten it, with any date or agreed next step first, or split it into "
                                    "two notes, then run note again.")
        saved = self.reload()
        self.assertEqual(saved["seq"], seq)
        self.assertEqual([note["text"] for note in saved["learner"]["notes"]], [exactly])

    def test_whitespace_is_collapsed_to_one_line(self):
        state = self.new_state()
        out = lessons.add_note(self.home, state, "  mixes up\n\n sine   and\tcosine  ", NOW)
        self.assertEqual(out["note"]["text"], "mixes up sine and cosine")

    def test_empty_note_is_refused(self):
        state = self.new_state()
        seq = state["seq"]
        for text in ("", "   \n\t ", None):
            with self.assertRaises(EttaError) as caught:
                lessons.add_note(self.home, state, text, NOW)
            self.assertEqual(caught.exception.code, "E_EMPTY_NOTE")
            self.assertTrue(caught.exception.fix)
        self.assertEqual(self.reload()["seq"], seq)
        self.assertEqual(self.reload()["learner"]["notes"], [])

    def test_repeating_a_note_moves_it_to_the_top(self):
        state = self.new_state()
        lessons.add_note(self.home, state, "likes astronomy examples", NOW)
        lessons.add_note(self.home, state, "rushes sign changes", NOW)
        out = lessons.add_note(self.home, state, "likes astronomy examples", NOW + timedelta(days=5))
        self.assertEqual(out["notes"], 2)
        self.assertEqual(state["learner"]["notes"], [
            {"date": "2026-12-26", "text": "likes astronomy examples"},
            {"date": "2026-12-21", "text": "rushes sign changes"},
        ])

    def test_notes_do_not_touch_xp_or_streak(self):
        state = self.new_state()
        lessons.add_note(self.home, state, "anything", NOW)
        saved = self.reload()
        self.assertEqual(saved["xp"]["total"], 0)
        self.assertIsNone(saved["streak"]["last_active"])


class PreferenceTests(HomeCase):
    """A preference the learner stated is kept apart from the notes, so notes never push it out."""

    def test_a_preference_is_kept_apart_from_the_notes(self):
        state = self.new_state()
        out = lessons.add_note(self.home, state, "No badge talk, please", NOW, preference=True)
        self.assertEqual(out["preference"], {"date": "2026-12-21", "text": "No badge talk, please"})
        self.assertEqual(out["preferences"], 1)
        saved = self.reload()
        self.assertEqual(saved["learner"]["preferences"], [{"date": "2026-12-21", "text": "No badge talk, please"}])
        self.assertEqual(saved["learner"]["notes"], [])
        last = self.events()[-1]
        self.assertEqual((last["type"], last["payload"]), ("preference", {"text": "No badge talk, please"}))

    def test_many_later_notes_never_push_a_preference_out(self):
        state = self.new_state()
        lessons.add_note(self.home, state, "Three questions at a time at most", NOW, preference=True)
        for n in range(C.NOTES_KEPT):
            lessons.add_note(self.home, state, "observation %d" % n, NOW + timedelta(days=1))
        self.assertEqual([item["text"] for item in self.reload()["learner"]["preferences"]],
                         ["Three questions at a time at most"])

    def test_only_the_newest_preferences_are_kept_and_the_reply_names_the_one_dropped(self):
        state = self.new_state()
        for n in range(C.PREFERENCES_KEPT):
            out = lessons.add_note(self.home, state, "preference %d" % n, NOW, preference=True)
            self.assertNotIn("dropped", out)
        out = lessons.add_note(self.home, state, "one more", NOW, preference=True)
        self.assertEqual(out["dropped"], ["preference 0"])
        texts = [item["text"] for item in self.reload()["learner"]["preferences"]]
        self.assertEqual(texts, ["one more", "preference 4", "preference 3", "preference 2", "preference 1"])

    def test_the_learner_hears_which_wish_was_let_go_and_can_keep_it(self):
        # The oldest wish may be the one the learner cannot do without ("describe graphs in words"),
        # and only the word "dropped" in the reply said that it was gone.
        state = self.new_state()
        wishes = ["Describe graphs in words", "No badges.", "with proofs", "no file paths", "shorter wrap-ups"]
        for wish in wishes:
            self.assertNotIn("say", lessons.add_note(self.home, state, wish, NOW, preference=True))
        out = lessons.add_note(self.home, state, "short lines", NOW, preference=True)
        self.assertEqual(out["say"], 'I keep your 5 newest wishes. "Describe graphs in words" was the oldest, so '
                                     'it was let go. If you still want it, say so and I will save it together '
                                     'with "No badges.", as one wish, shortened if it is long.')
        # Joined with the oldest one left, it pushes out only what it holds itself, and says nothing: the
        # capital letter and the period are lost when two sentences are made one.
        joined = "Describe graphs in words, and no badges"
        out = lessons.add_note(self.home, state, joined, NOW, preference=True)
        self.assertNotIn("dropped", out)
        self.assertNotIn("say", out)
        self.assertEqual([item["text"] for item in self.reload()["learner"]["preferences"]],
                         [joined, "short lines", "shorter wrap-ups", "no file paths", "with proofs"])

    def test_saying_a_preference_again_moves_it_to_the_top(self):
        state = self.new_state()
        lessons.add_note(self.home, state, "short sessions", NOW, preference=True)
        lessons.add_note(self.home, state, "plain words", NOW, preference=True)
        lessons.add_note(self.home, state, "short sessions", NOW + timedelta(days=2), preference=True)
        self.assertEqual(state["learner"]["preferences"], [
            {"date": "2026-12-23", "text": "short sessions"},
            {"date": "2026-12-21", "text": "plain words"},
        ])

    def test_a_long_preference_is_refused(self):
        state = self.new_state()
        lessons.add_note(self.home, state, "p" * C.PREFERENCE_MAX_CHARS, NOW, preference=True)
        with self.assertRaises(EttaError) as caught:
            lessons.add_note(self.home, state, "p" * (C.PREFERENCE_MAX_CHARS + 1), NOW, preference=True)
        self.assertEqual(caught.exception.code, "E_NOTE_TOO_LONG")
        self.assertIn("The preference is 241 characters; at most 240 are kept.", caught.exception.message)
        self.assertEqual(len(self.reload()["learner"]["preferences"]), 1)


class ClipTests(unittest.TestCase):
    def test_clip(self):
        self.assertEqual(lessons.clip("short", 10), "short")
        self.assertEqual(lessons.clip("exactly10!", 10), "exactly10!")
        self.assertEqual(lessons.clip("one two three", 8), "one two\u2026")
        self.assertEqual(lessons.clip("one two three", 9), "one two\u2026")   # no space before the ellipsis


if __name__ == "__main__":
    unittest.main()
