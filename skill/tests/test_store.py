"""Tests for ettalib.store: the learner's data folder, saving and recovery."""

import json
import os
import random
import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "etta-tutor", "scripts")
sys.path.insert(0, os.path.abspath(SCRIPTS))

from ettalib import constants, store  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

# Local time is UTC-5, so the learner's midnight is 05:00Z.
SETTINGS = {"utc_offset_minutes": -300, "daily_goal_minutes": 45}
LEARNER = {"name": "Ada", "goal": "physics", "target": "astrophysics"}
START = "2026-12-20T15:00:00Z"


def at(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(timezone.utc)


def saved_part(state):
    """A state as it is compared in these tests: no transient keys, no updated_at/checksum."""
    return {k: v for k, v in state.items()
            if not k.startswith("_") and k not in ("updated_at", "checksum")}


def read_events(home):
    events = []
    for folder, _dirs, names in sorted(os.walk(os.path.join(home, "history"))):
        for name in sorted(names):
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                events.extend(json.loads(line) for line in handle if line.strip())
    return sorted(events, key=lambda e: e["seq"])


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-store-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "Etta")
        previous = os.environ.get("ETTA_NOW")
        os.environ["ETTA_NOW"] = START
        self.addCleanup(self._restore_now, previous)

    @staticmethod
    def _restore_now(previous):
        if previous is None:
            os.environ.pop("ETTA_NOW", None)
        else:
            os.environ["ETTA_NOW"] = previous

    def init(self):
        return store.init_home(self.home, SETTINGS, LEARNER)

    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def commit_row(self, when, cid="alg_001", **fields):
        """One load-change-commit cycle, as a separate CLI call would do it."""
        state = store.load(self.home)
        row = store.row(state, cid)
        row.update(fields)
        store.set_row(state, cid, row)
        result = store.commit(self.home, state, "test", {"cid": cid}, now=at(when))
        return state, result


class InitAndLoad(StoreCase):
    def test_init_then_load_round_trip(self):
        state = self.init()
        self.assertEqual(state["seq"], 0)
        self.assertEqual(state["created_at"], START)
        self.assertEqual(state["settings"]["daily_goal_minutes"], 45)
        self.assertEqual(state["settings"]["engine_profile"], constants.DEFAULT_PROFILE)
        self.assertEqual(state["settings"]["new_concepts_per_session"], constants.NEW_PER_SESSION_DEFAULT)
        self.assertEqual(state["learner"]["name"], "Ada")
        self.assertEqual(state["learner"]["interests"], [])
        self.assertEqual(state["onboarding"], {"complete": False, "placement": None})
        self.assertEqual(state["_dirty"], ["etta.json", "history/2026-12/2026-12-20.jsonl", "state.json"])

        loaded = store.load(self.home)
        self.assertEqual(saved_part(loaded), saved_part(state))
        self.assertNotIn("_recovered_from", loaded)

        with open(self.path("etta.json"), encoding="utf-8") as handle:
            marker = json.load(handle)
        self.assertEqual(marker, {"app": "Etta", "kind": "learner-home",
                                  "schema_version": constants.SCHEMA_VERSION,
                                  "curriculum": {"id": constants.CURRICULUM_ID,
                                                 "version": constants.CURRICULUM_VERSION},
                                  "created_at": START})
        events = read_events(self.home)
        self.assertEqual([(e["seq"], e["type"], e["date"]) for e in events], [(0, "init", "2026-12-20")])

    def test_init_twice_is_refused(self):
        self.init()
        with self.assertRaises(EttaError) as caught:
            self.init()
        self.assertEqual(caught.exception.code, "E_ALREADY_INITIALISED")

    def test_init_refuses_to_start_over_on_data_without_a_marker(self):
        self.init()
        os.remove(self.path("etta.json"))
        with self.assertRaises(EttaError) as caught:
            self.init()
        self.assertEqual(caught.exception.code, "E_ALREADY_INITIALISED")
        self.assertTrue(os.path.exists(self.path("state.json")))

    def test_load_without_marker(self):
        os.makedirs(self.home)
        with self.assertRaises(EttaError) as caught:
            store.load(self.home)
        self.assertEqual(caught.exception.code, "E_NO_HOME")

    def test_none_settings_keep_the_defaults(self):
        state = store.new_state({"daily_goal_minutes": None, "tz": "Europe/Paris"}, None, at(START))
        self.assertEqual(state["settings"]["daily_goal_minutes"], constants.GOAL_DEFAULT)
        self.assertEqual(state["settings"]["tz"], "Europe/Paris")

    def test_newer_schema_in_marker(self):
        self.init()
        with open(self.path("etta.json"), encoding="utf-8") as handle:
            marker = json.load(handle)
        marker["schema_version"] = constants.SCHEMA_VERSION + 1
        with open(self.path("etta.json"), "w", encoding="utf-8") as handle:
            json.dump(marker, handle)
        with self.assertRaises(EttaError) as caught:
            store.load(self.home)
        self.assertEqual(caught.exception.code, "E_NEWER_SCHEMA")
        self.assertIn("Update", caught.exception.fix)

    def test_newer_schema_in_state(self):
        self.init()
        with open(self.path("state.json"), encoding="utf-8") as handle:
            snapshot = json.load(handle)
        snapshot["schema_version"] = constants.SCHEMA_VERSION + 1
        snapshot["checksum"] = store.checksum(snapshot)
        with open(self.path("state.json"), "w", encoding="utf-8") as handle:
            json.dump(snapshot, handle)
        with self.assertRaises(EttaError) as caught:
            store.load(self.home)
        self.assertEqual(caught.exception.code, "E_NEWER_SCHEMA")


class Rows(unittest.TestCase):
    def test_missing_row_has_the_defaults(self):
        state = {"concepts": {}}
        self.assertEqual(store.row(state, "alg_001"), {
            "mastery": 0.0, "ease": 2.5, "interval": 1, "due": None, "last_correct": None,
            "last_attempt": None, "attempts": 0, "streak": 0, "seeded": False,
            "window": [], "mistakes": [], "awards": ""})

    def test_row_is_a_copy(self):
        state = {"concepts": {"alg_001": {"window": [1, 0]}}}
        row = store.row(state, "alg_001")
        row["window"].append(3)
        row["mistakes"].append({"q": "x"})
        self.assertEqual(state["concepts"]["alg_001"], {"window": [1, 0]})
        self.assertEqual(store.row(state, "alg_002")["mistakes"], [])

    def test_set_row_stores_only_what_differs(self):
        state = {"concepts": {}}
        row = store.row(state, "alg_001")
        row.update(mastery=0.86, attempts=1, window=[1, 3], lesson_done="2026-12-20", review_xp_date=None)
        store.set_row(state, "alg_001", row)
        self.assertEqual(state["concepts"]["alg_001"],
                         {"mastery": 0.86, "attempts": 1, "window": [1, 3], "lesson_done": "2026-12-20"})
        self.assertEqual(store.row(state, "alg_001")["ease"], 2.5)
        row["window"].append(0)   # the stored row does not share lists with the caller's
        self.assertEqual(state["concepts"]["alg_001"]["window"], [1, 3])

    def test_set_row_back_to_defaults_removes_it(self):
        state = {"concepts": {"alg_001": {"attempts": 2}}}
        store.set_row(state, "alg_001", store.row({"concepts": {}}, "alg_001"))
        self.assertEqual(state["concepts"], {})


class Commit(StoreCase):
    def test_commit_writes_event_state_and_reports_dirty(self):
        self.init()
        state = store.load(self.home)
        row = store.row(state, "alg_026")
        row.update(mastery=0.5, attempts=1, window=[1, 0])
        store.set_row(state, "alg_026", row)
        state["xp"]["total"] = 20
        os.environ["ETTA_NOW"] = "2026-12-20T15:03:00Z"
        result = store.commit(self.home, state, "quiz_record", {"quiz_id": "q-1"})

        self.assertEqual(result, {"seq": 1, "dirty": ["history/2026-12/2026-12-20.jsonl", "state.json"]})
        event = read_events(self.home)[-1]
        self.assertEqual(list(event), ["seq", "at", "date", "type", "payload", "patch"])
        self.assertEqual((event["seq"], event["at"], event["date"], event["type"], event["payload"]),
                         (1, "2026-12-20T15:03:00Z", "2026-12-20", "quiz_record", {"quiz_id": "q-1"}))
        self.assertEqual(event["patch"], {
            "concepts": {"alg_026": {"mastery": 0.5, "attempts": 1, "window": [1, 0]}},
            "xp": {"total": 20, "modules": [], "domains": [], "projects": []},
            "activity": {"seconds": {"2026-12-20": 180}, "last_event_at": "2026-12-20T15:03:00Z",
                         "last_event_kind": "quiz_record"},
        })

        with open(self.path("state.json"), encoding="utf-8") as handle:
            text = handle.read()
        on_disk = json.loads(text)
        self.assertEqual(on_disk["seq"], 1)
        self.assertEqual(on_disk["updated_at"], "2026-12-20T15:03:00Z")
        self.assertEqual(on_disk["checksum"], store.checksum(on_disk))
        self.assertGreater(text.count("\n"), 20)                      # pretty-printed
        self.assertEqual(text, json.dumps(on_disk, sort_keys=True, indent=1, ensure_ascii=False) + "\n")
        self.assertFalse(any(k.startswith("_") for k in on_disk))    # transient keys stay in memory
        leftovers = [n for _f, _d, names in os.walk(self.home) for n in names if n.endswith(".tmp")]
        self.assertEqual(leftovers, [])

        with open(self.path("state.json.bak"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["seq"], 0)

    def test_state_is_replaced_by_rename(self):
        self.init()
        state = store.load(self.home)
        with mock.patch("ettalib.store.os.replace", wraps=os.replace) as replace:
            store.commit(self.home, state, "test", {})
        self.assertIn(mock.call(self.path("state.json.tmp"), self.path("state.json")), replace.call_args_list)

    def test_falls_back_to_overwrite_when_rename_is_refused(self):
        self.init()
        state = store.load(self.home)
        state["xp"]["total"] = 5
        with mock.patch("ettalib.store.os.replace", side_effect=OSError("rename not permitted")):
            result = store.commit(self.home, state, "test", {})
        self.assertEqual(result["seq"], 1)
        self.assertEqual(store.load(self.home)["xp"]["total"], 5)
        self.assertFalse(os.path.exists(self.path("state.json.tmp")))

    def test_write_that_does_not_read_back_is_reported(self):
        self.init()
        state = store.load(self.home)
        with mock.patch("ettalib.store._write_file"):      # the write silently does nothing
            with self.assertRaises(EttaError) as caught:
                store.commit(self.home, state, "test", {})
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")

    def test_unsaveable_value_stops_before_anything_is_written(self):
        self.init()
        state = store.load(self.home)
        state["xp"]["total"] = float("nan")
        with self.assertRaises(EttaError) as caught:
            store.commit(self.home, state, "test", {})
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        self.assertEqual(len(read_events(self.home)), 1)
        self.assertEqual(store.load(self.home)["seq"], 0)

    def test_several_commits_on_one_loaded_state(self):
        self.init()
        state = store.load(self.home)
        state["xp"]["total"] = 10
        store.commit(self.home, state, "a", {}, now=at("2026-12-20T15:01:00Z"))
        state["streak"]["current"] = 1
        store.commit(self.home, state, "b", {}, now=at("2026-12-20T15:02:00Z"))
        second = read_events(self.home)[-1]
        self.assertEqual(second["seq"], 2)
        self.assertNotIn("xp", second["patch"])       # already recorded by the first commit
        self.assertEqual(second["patch"]["streak"]["current"], 1)
        self.assertEqual(saved_part(store.rebuild(self.home)), saved_part(store.load(self.home)))

    def test_removed_row_is_recorded_as_null(self):
        self.init()
        self.commit_row("2026-12-20T15:01:00Z", "alg_001", attempts=1)
        state = store.load(self.home)
        store.set_row(state, "alg_001", {})
        store.commit(self.home, state, "test", {}, now=at("2026-12-20T15:02:00Z"))
        self.assertEqual(read_events(self.home)[-1]["patch"]["concepts"], {"alg_001": None})
        self.assertEqual(store.rebuild(self.home)["concepts"], {})

    def test_event_date_and_file_follow_the_local_day(self):
        self.init()
        _state, result = self.commit_row("2027-01-01T03:00:00Z")      # still 31 December at UTC-5
        self.assertEqual(result["dirty"][0], "history/2026-12/2026-12-31.jsonl")
        self.assertEqual(read_events(self.home)[-1]["date"], "2026-12-31")


class Backups(StoreCase):
    def test_one_backup_per_day_newest_seven_kept(self):
        self.init()
        for day in range(1, 10):
            stamp = at(START) + timedelta(days=day)
            self.commit_row(stamp.isoformat(), attempts=day)
            self.commit_row((stamp + timedelta(minutes=3)).isoformat(), streak=day)
        names = sorted(os.listdir(self.path("backups")))
        self.assertEqual(len(names), constants.BACKUPS_KEPT)
        self.assertEqual(names[0], "state-2026-12-23.json")
        self.assertEqual(names[-1], "state-2026-12-29.json")
        # A backup holds the state as it stood before that day's first write.
        with open(self.path("backups", names[-1]), encoding="utf-8") as handle:
            backup = json.load(handle)
        self.assertEqual(backup["concepts"]["alg_001"], {"attempts": 8, "streak": 8})
        self.assertEqual(backup["checksum"], store.checksum(backup))


class Recovery(StoreCase):
    def setUp(self):
        super().setUp()
        self.init()
        self.commit_row("2026-12-21T15:00:00Z", attempts=1)
        self.commit_row("2026-12-22T15:00:00Z", attempts=2)
        self.good, _ = self.commit_row("2026-12-23T15:00:00Z", attempts=3)

    def corrupt(self, *parts):
        with open(self.path(*parts), "w", encoding="utf-8") as handle:
            handle.write('{"seq": 3, "concepts": {"alg_0')

    def test_healthy_load(self):
        state = store.load(self.home)
        self.assertNotIn("_recovered_from", state)
        self.assertEqual(state["seq"], 3)

    def test_checksum_mismatch_is_treated_as_corrupt(self):
        with open(self.path("state.json"), encoding="utf-8") as handle:
            snapshot = json.load(handle)
        snapshot["xp"]["total"] = 99999          # edited by hand, still valid JSON
        with open(self.path("state.json"), "w", encoding="utf-8") as handle:
            json.dump(snapshot, handle)
        state = store.load(self.home)
        self.assertEqual(state["_recovered_from"], "state.json.bak")
        self.assertEqual(state["xp"]["total"], 0)

    def test_corrupt_state_uses_bak_and_replays_the_last_event(self):
        self.corrupt("state.json")
        state = store.load(self.home)
        self.assertEqual(state["_recovered_from"], "state.json.bak")
        self.assertEqual(state["_replayed_events"], 1)       # the .bak was one write behind
        self.assertEqual(saved_part(state), saved_part(self.good))

    def test_bak_alone_is_one_write_behind(self):
        self.corrupt("state.json")
        shutil.rmtree(self.path("history"))
        state = store.load(self.home)
        self.assertEqual(state["_recovered_from"], "state.json.bak")
        self.assertEqual((state["seq"], state["concepts"]["alg_001"]["attempts"]), (2, 2))

    def test_both_corrupt_uses_newest_backup(self):
        self.corrupt("state.json")
        self.corrupt("state.json.bak")
        state = store.load(self.home)
        self.assertEqual(state["_recovered_from"], "backups/state-2026-12-23.json")
        self.assertEqual(saved_part(state), saved_part(self.good))

    def test_corrupt_newest_backup_falls_to_the_one_before(self):
        self.corrupt("state.json")
        self.corrupt("state.json.bak")
        self.corrupt("backups", "state-2026-12-23.json")
        state = store.load(self.home)
        self.assertEqual(state["_recovered_from"], "backups/state-2026-12-22.json")
        self.assertEqual(saved_part(state), saved_part(self.good))

    def test_nothing_left_rebuilds_from_history(self):
        os.remove(self.path("state.json"))
        os.remove(self.path("state.json.bak"))
        shutil.rmtree(self.path("backups"))
        state = store.load(self.home)
        self.assertEqual(state["_recovered_from"], "history")
        self.assertEqual(saved_part(state), saved_part(self.good))

    def test_recovered_state_is_saved_by_the_next_commit(self):
        self.corrupt("state.json")
        state = store.load(self.home)
        store.commit(self.home, state, "test", {}, now=at("2026-12-23T15:01:00Z"))
        again = store.load(self.home)
        self.assertNotIn("_recovered_from", again)
        self.assertEqual(again["seq"], 4)
        # The damaged file must not have replaced the good previous snapshot.
        with open(self.path("state.json.bak"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["seq"], 2)

    def test_unrecoverable(self):
        os.remove(self.path("state.json"))
        os.remove(self.path("state.json.bak"))
        shutil.rmtree(self.path("backups"))
        shutil.rmtree(self.path("history"))
        with self.assertRaises(EttaError) as caught:
            store.load(self.home)
        self.assertEqual(caught.exception.code, "E_STATE_UNRECOVERABLE")

    def test_a_log_with_no_beginning_is_not_mistaken_for_a_new_learner(self):
        # A working copy made without state.json: the marker and the newest day file only.
        # Folding that day's changes onto nothing would look like a learner who never started.
        copy = os.path.join(self.tmp, "copy", "Etta")
        os.makedirs(os.path.join(copy, "history", "2026-12"))
        shutil.copy(self.path("etta.json"), os.path.join(copy, "etta.json"))
        shutil.copy(self.path("history", "2026-12", "2026-12-23.jsonl"),
                    os.path.join(copy, "history", "2026-12", "2026-12-23.jsonl"))
        with self.assertRaises(EttaError) as caught:
            store.load(copy)
        self.assertEqual(caught.exception.code, "E_STATE_UNRECOVERABLE")
        self.assertIn("working copy", caught.exception.fix)
        self.assertEqual(sorted(os.listdir(copy)), ["etta.json", "history"], "nothing was written")

    def test_a_record_recovered_from_a_holed_log_is_checkpointed(self):
        os.remove(self.path("state.json"))
        os.remove(self.path("state.json.bak"))
        shutil.rmtree(self.path("backups"))
        os.remove(self.path("history", "2026-12", "2026-12-22.jsonl"))       # event 2 is gone
        state = store.load(self.home)
        self.assertEqual((state["_recovered_from"], state["_log_missing"]), ("history", 1))
        self.assertEqual(state["concepts"]["alg_001"]["attempts"], 3, "the best the log can tell")
        store.commit(self.home, state, "test", {}, now=at("2026-12-23T15:01:00Z"))
        self.assertTrue(read_events(self.home)[-1]["full"])
        rebuilt = store.rebuild(self.home)
        self.assertNotIn("_log_missing", rebuilt)
        self.assertEqual(saved_part(rebuilt), saved_part(store.load(self.home)))

    def test_crash_between_history_append_and_state_write_is_healed(self):
        with open(self.path("state.json"), "rb") as handle:
            before = handle.read()
        after, _ = self.commit_row("2026-12-23T15:05:00Z", "alg_002", attempts=1, mastery=0.4)
        with open(self.path("state.json"), "wb") as handle:
            handle.write(before)                     # as if the process died before step 6
        self.assertEqual(json.loads(before)["seq"], 3)
        self.assertEqual(read_events(self.home)[-1]["seq"], 4)

        state = store.load(self.home)
        self.assertEqual(state["_recovered_from"], "history-tail")
        self.assertEqual(state["_replayed_events"], 1)
        self.assertEqual(state["seq"], 4)
        self.assertEqual(saved_part(state), saved_part(after))
        self.assertEqual(state["updated_at"], after["updated_at"])

        store.commit(self.home, state, "test", {}, now=at("2026-12-23T15:06:00Z"))
        final = store.load(self.home)
        self.assertNotIn("_recovered_from", final)
        self.assertEqual(final["seq"], 5)
        self.assertEqual(saved_part(store.rebuild(self.home)), saved_part(final))

    def test_failed_state_write_leaves_a_healable_folder(self):
        state = store.load(self.home)
        state["xp"]["total"] = 40
        real_write = store._write_file

        def refuse_state(path, data):
            if path.endswith("state.json"):
                raise OSError("disk went away")
            real_write(path, data)

        with mock.patch("ettalib.store._write_file", side_effect=refuse_state):
            with self.assertRaises(EttaError) as caught:
                store.commit(self.home, state, "test", {}, now=at("2026-12-23T15:05:00Z"))
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        healed = store.load(self.home)
        self.assertEqual((healed["seq"], healed["xp"]["total"]), (4, 40))
        self.assertEqual(healed["_recovered_from"], "history-tail")


class History(StoreCase):
    def test_rebuild_matches_thirty_mixed_commits(self):
        rng = random.Random(421)
        self.init()
        now = at(START)
        cids = ["alg_%03d" % n for n in range(1, 9)]
        state = store.load(self.home)
        for step in range(30):
            now += timedelta(minutes=rng.choice([2, 9, 30, 600, 1440, 4000, 20000]))
            if step % 3 == 0:                # most commits come from a fresh process
                state = store.load(self.home)
            action = rng.choice(["quiz", "quiz", "lesson", "xp", "setting", "note", "project", "forget"])
            cid = rng.choice(cids)
            if action == "quiz":
                row = store.row(state, cid)
                row["window"] = (row["window"] + [rng.randrange(4)])[-constants.WINDOW:]
                row["attempts"] += 1
                row["mastery"] = rng.random()
                row["ease"] = 1.3 + rng.random()
                row["due"] = (now + timedelta(days=rng.randrange(1, 30))).date().isoformat()
                row["mistakes"] = [{"date": "2026-12-20", "q": "2x = 8 \u2192 x?", "a": "16",
                                    "pattern": "sign_error"}] + row["mistakes"][:2]
                store.set_row(state, cid, row)
                state["streak"] = {"current": step, "longest": step, "last_active": row["due"]}
            elif action == "lesson":
                row = store.row(state, cid)
                row["lesson_started"] = "2026-12-20"
                row["awards"] = "l"
                store.set_row(state, cid, row)
            elif action == "xp":
                state["xp"]["total"] += 20
                state["xp"]["modules"].append("alg_m%02d" % step)
            elif action == "setting":
                state["settings"]["daily_goal_minutes"] = rng.choice(constants.GOAL_CHOICES)
            elif action == "note":
                state["learner"]["notes"].insert(0, {"date": "2026-12-20", "text": "note %d \u00e9" % step})
            elif action == "project":
                state["projects"]["alg_proj_01"] = {"status": "passed", "score": 70 + step}
                state["onboarding"] = {"complete": True, "placement": {"rung": step}}
            else:
                store.set_row(state, cid, {})
            result = store.commit(self.home, state, action, {"step": step}, now=now)
            self.assertEqual(result["seq"], step + 1)

        final = store.load(self.home)
        self.assertEqual(final["seq"], 30)
        self.assertNotIn("_recovered_from", final)
        self.assertGreater(len(final["concepts"]), 2)
        self.assertGreater(len(os.listdir(self.path("history"))), 1)      # spans several months
        rebuilt = store.rebuild(self.home)
        self.assertEqual(saved_part(rebuilt), saved_part(final))
        self.assertEqual(saved_part(final), saved_part(state))
        # Ordinary events are small patches, not copies of the state.
        self.assertEqual([e.get("full", False) for e in read_events(self.home)], [True] + [False] * 30)

    def test_torn_last_line_is_skipped(self):
        self.init()
        before, _ = self.commit_row("2026-12-20T15:05:00Z", attempts=1)
        day_file = self.path("history", "2026-12", "2026-12-20.jsonl")
        with open(day_file, "a", encoding="utf-8") as handle:
            handle.write('{"seq": 2, "at": "2026-12-20T15:06:00Z", "type": "quiz_rec')   # no newline
        rebuilt = store.rebuild(self.home)
        self.assertEqual(saved_part(rebuilt), saved_part(before))
        self.assertNotIn("_recovered_from", store.load(self.home))

        # The next event starts on its own line instead of being glued to the torn one.
        after, result = self.commit_row("2026-12-20T15:07:00Z", attempts=2)
        self.assertEqual(result["seq"], 2)
        with open(day_file, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        self.assertEqual(len(lines), 4)
        self.assertEqual(json.loads(lines[3])["seq"], 2)
        self.assertEqual(saved_part(store.rebuild(self.home)), saved_part(after))

    def test_lost_history_is_checkpointed_by_the_next_commit(self):
        self.init()
        self.commit_row("2026-12-20T15:05:00Z", "alg_001", attempts=1)
        self.commit_row("2026-12-21T15:05:00Z", "alg_002", attempts=2)
        shutil.rmtree(self.path("history"))
        after, _ = self.commit_row("2026-12-22T15:05:00Z", "alg_003", attempts=3)
        event = read_events(self.home)[0]
        self.assertTrue(event["full"])
        self.assertEqual(sorted(event["patch"]["concepts"]), ["alg_001", "alg_002", "alg_003"])
        self.assertEqual(saved_part(store.rebuild(self.home)), saved_part(after))
        # Once the log is whole again, events go back to being small.
        self.commit_row("2026-12-22T15:06:00Z", "alg_003", attempts=4)
        self.assertNotIn("full", read_events(self.home)[-1])

    def test_load_reads_only_the_newest_day_file(self):
        self.init()
        for day in range(1, 6):
            self.commit_row((at(START) + timedelta(days=day)).isoformat(), attempts=day)
        with mock.patch("ettalib.store._read_events", wraps=store._read_events) as read:
            store.load(self.home)
        self.assertEqual(read.call_count, 1)

    def test_a_local_date_that_moves_back_never_writes_into_an_older_day_file(self):
        # 03:00Z on 22 December is still the 21st at UTC-5. The learner then turns out to be
        # at UTC+2 (the 22nd), and is corrected back to UTC-5: the local date goes back a day.
        self.init()
        self.commit_row("2026-12-22T03:00:00Z", attempts=1)
        state = store.load(self.home)
        state["settings"]["utc_offset_minutes"] = 120
        ahead = store.commit(self.home, state, "setting", {}, now=at("2026-12-22T03:01:00Z"))
        self.assertEqual(ahead["dirty"][0], "history/2026-12/2026-12-22.jsonl")
        state = store.load(self.home)
        state["settings"]["utc_offset_minutes"] = -300
        back = store.commit(self.home, state, "setting", {}, now=at("2026-12-22T03:02:00Z"))
        after, last = self.commit_row("2026-12-22T03:03:00Z", attempts=2)

        # The events keep their own date but stay in the newest file, so files in name
        # order hold seq order and the newest file always ends with the newest event.
        self.assertEqual(back["dirty"][0], "history/2026-12/2026-12-22.jsonl")
        self.assertEqual(last["dirty"][0], "history/2026-12/2026-12-22.jsonl")
        self.assertTrue(os.path.isfile(self.path(last["dirty"][0])))
        in_file_order = []
        for folder, _dirs, names in sorted(os.walk(self.path("history"))):
            for name in sorted(names):
                with open(os.path.join(folder, name), encoding="utf-8") as handle:
                    in_file_order.extend(json.loads(line) for line in handle if line.strip())
        self.assertEqual([event["seq"] for event in in_file_order], [0, 1, 2, 3, 4])
        self.assertEqual([event["date"] for event in in_file_order],
                         ["2026-12-20", "2026-12-21", "2026-12-22", "2026-12-21", "2026-12-21"])
        # Nothing looked lost, so no event after the first had to carry the whole state.
        self.assertEqual([event.get("full", False) for event in in_file_order], [True] + [False] * 4)
        self.assertNotIn("_history_behind", store.load(self.home))
        self.assertEqual(saved_part(store.rebuild(self.home)), saved_part(after))

        # A save cut short after its history line is still found and finished.
        with open(self.path("state.json"), "rb") as handle:
            before = handle.read()
        newest, _ = self.commit_row("2026-12-22T03:04:00Z", attempts=3)
        with open(self.path("state.json"), "wb") as handle:
            handle.write(before)
        healed = store.load(self.home)
        self.assertEqual(healed["_recovered_from"], "history-tail")
        self.assertEqual(saved_part(healed), saved_part(newest))

        # Once the local date passes the newest file, a new day file starts as usual.
        _state, tomorrow = self.commit_row("2026-12-23T15:00:00Z", attempts=4)
        self.assertEqual(tomorrow["dirty"][0], "history/2026-12/2026-12-23.jsonl")

    def test_rebuild_says_how_much_of_the_log_is_missing(self):
        self.init()
        for minute in range(1, 6):
            self.commit_row("2026-12-20T15:%02d:00Z" % minute, attempts=minute)
        self.assertNotIn("_log_missing", store.rebuild(self.home))
        day_file = self.path("history", "2026-12", "2026-12-20.jsonl")
        with open(day_file, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
        with open(day_file, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines[:2] + lines[4:]) + "\n")        # events 2 and 3 are gone
        self.assertEqual(store.rebuild(self.home)["_log_missing"], 2)
        with open(day_file, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines[3:]) + "\n")                    # the log starts at event 3
        self.assertEqual(store.rebuild(self.home)["_log_missing"], 3)
        # A whole-state event makes up for everything missing before it.
        shutil.rmtree(self.path("history"))
        self.commit_row("2026-12-20T15:06:00Z", attempts=6)
        self.commit_row("2026-12-20T15:07:00Z", attempts=7)
        self.assertNotIn("_log_missing", store.rebuild(self.home))
        with open(self.path("state.json"), encoding="utf-8") as handle:
            self.assertNotIn("_log_missing", json.load(handle))     # a working key, never saved


class Activity(unittest.TestCase):
    def setUp(self):
        self.state = store.new_state(SETTINGS, {}, at(START))
        self.day = "2026-12-20"

    def seconds(self, day=None):
        return self.state["activity"]["seconds"].get(day or self.day, 0)

    def test_first_event_credits_nothing(self):
        store.touch_activity(self.state, "session", at("2026-12-20T15:00:00Z"))
        self.assertEqual(self.state["activity"]["seconds"], {})
        self.assertEqual(self.state["activity"]["last_event_at"], "2026-12-20T15:00:00Z")
        self.assertEqual(self.state["activity"]["last_event_kind"], "session")

    def test_short_gap_is_credited_in_full(self):
        store.touch_activity(self.state, "session", at("2026-12-20T15:00:00Z"))
        store.touch_activity(self.state, "lesson_start", at("2026-12-20T15:02:30Z"))
        self.assertEqual(self.seconds(), 150)

    def test_cap_depends_on_what_came_before_the_gap(self):
        cases = [("session", constants.GAP_CAP_DEFAULT_MIN),
                 ("lesson_start", constants.GAP_CAP_LESSON_MIN),
                 ("quiz_new", constants.GAP_CAP_QUIZ_MIN),
                 ("quiz_submit", constants.GAP_CAP_DEFAULT_MIN)]
        for kind, cap_minutes in cases:
            state = store.new_state(SETTINGS, {}, at(START))
            store.touch_activity(state, kind, at("2026-12-20T15:00:00Z"))
            store.touch_activity(state, "anything", at("2026-12-20T16:30:00Z"))
            self.assertEqual(state["activity"]["seconds"], {self.day: cap_minutes * 60}, kind)

    def test_gaps_add_up_within_a_day(self):
        for kind, when in [("lesson_start", "15:00:00"), ("lesson_done", "15:10:00"),
                           ("quiz_new", "15:11:00"), ("quiz_submit", "15:40:00")]:
            store.touch_activity(self.state, kind, at("2026-12-20T%sZ" % when))
        self.assertEqual(self.seconds(), 600 + 60 + constants.GAP_CAP_QUIZ_MIN * 60)

    def test_gap_across_local_midnight_is_never_credited(self):
        # 04:58Z and 05:03Z are 23:58 and 00:03 local: five minutes apart, different days.
        store.touch_activity(self.state, "lesson_start", at("2026-12-21T04:58:00Z"))
        store.touch_activity(self.state, "lesson_done", at("2026-12-21T05:03:00Z"))
        self.assertEqual(self.state["activity"]["seconds"], {})
        # The same UTC date but a new local day counts normally from there on.
        store.touch_activity(self.state, "session", at("2026-12-21T05:05:00Z"))
        self.assertEqual(self.state["activity"]["seconds"], {"2026-12-21": 120})

    def test_same_local_day_across_utc_midnight_is_credited(self):
        store.touch_activity(self.state, "session", at("2026-12-20T23:58:00Z"))
        store.touch_activity(self.state, "session", at("2026-12-21T00:01:00Z"))
        self.assertEqual(self.state["activity"]["seconds"], {"2026-12-20": 180})

    def test_negative_gap_is_never_credited(self):
        store.touch_activity(self.state, "session", at("2026-12-20T15:10:00Z"))
        store.touch_activity(self.state, "session", at("2026-12-20T15:04:00Z"))   # clock went back
        self.assertEqual(self.state["activity"]["seconds"], {})
        self.assertEqual(self.state["activity"]["last_event_at"], "2026-12-20T15:04:00Z")

    def test_only_the_newest_days_are_kept(self):
        first = at(START).date()
        self.state["activity"]["seconds"] = {
            (first - timedelta(days=n)).isoformat(): 60 for n in range(1, constants.ACTIVITY_DAYS_KEPT + 6)}
        store.touch_activity(self.state, "session", at("2026-12-20T15:00:00Z"))
        store.touch_activity(self.state, "session", at("2026-12-20T15:01:00Z"))
        days = sorted(self.state["activity"]["seconds"])
        self.assertEqual(len(days), constants.ACTIVITY_DAYS_KEPT)
        self.assertEqual(days[-1], self.day)

    def test_minutes_on_rounds_to_the_nearest_minute(self):
        for seconds, minutes in [(0, 0), (29, 0), (30, 1), (89, 1), (90, 2), (1620, 27), (3599, 60)]:
            self.state["activity"]["seconds"] = {self.day: seconds}
            self.assertEqual(store.minutes_on(self.state, self.day), minutes, seconds)
        self.assertEqual(store.minutes_on(self.state, at(START).date()), 60)   # a date works too
        self.assertEqual(store.minutes_on(self.state, "2026-12-19"), 0)


class PendingAndQuizRecords(StoreCase):
    KEY = [{"id": "q1", "type": "fill_in_blank", "prompt": "Solve 2x = 8", "blanks": ["the-answer-is-four"],
            "explanation": "Divide both sides by two \u2192 x = 4"}]

    def test_seal_round_trip_hides_the_answer(self):
        sealed = store.seal(self.KEY)
        self.assertIsInstance(sealed, str)
        self.assertEqual(store.unseal(sealed), self.KEY)
        for plain in ("the-answer-is-four", "blanks", "Divide"):
            self.assertNotIn(plain, sealed)

    def test_unseal_rejects_garbage(self):
        for bad in ("not sealed at all", "", None, store.seal(self.KEY)[:-9]):
            with self.assertRaises(EttaError) as caught:
                store.unseal(bad)
            self.assertEqual(caught.exception.code, "E_PENDING_CORRUPT")

    def test_pending_round_trip(self):
        self.init()
        self.assertIsNone(store.read_pending(self.home))
        pending = {"quiz_id": "q-20261220-153000-alg_026", "sealed": store.seal(self.KEY), "answers": None}
        self.assertEqual(store.write_pending(self.home, pending), "pending/quiz.json")
        with open(self.path("pending", "quiz.json"), encoding="utf-8") as handle:
            self.assertNotIn("the-answer-is-four", handle.read())
        loaded = store.read_pending(self.home)
        self.assertEqual(loaded, pending)
        self.assertEqual(store.unseal(loaded["sealed"]), self.KEY)
        store.clear_pending(self.home)
        self.assertIsNone(store.read_pending(self.home))
        store.clear_pending(self.home)            # clearing twice is harmless

    def test_quiz_record_round_trip(self):
        self.init()
        record = {"quiz_id": "q-20261220-153000-alg_026", "kind": "standard", "questions": self.KEY}
        self.assertEqual(store.save_quiz_record(self.home, record),
                         ["quizzes/2026-12/q-20261220-153000-alg_026.json"])
        self.assertEqual(store.load_quiz_record(self.home, "q-20261220-153000-alg_026"), record)

    def test_unknown_or_malformed_quiz_id(self):
        self.init()
        for quiz_id in ("q-20261220-153000-alg_099", "../../state", "q-20261220-153000-../x", "", None):
            with self.assertRaises(EttaError) as caught:
                store.load_quiz_record(self.home, quiz_id)
            self.assertEqual(caught.exception.code, "E_UNKNOWN_QUIZ")
        with self.assertRaises(EttaError):
            store.save_quiz_record(self.home, {"quiz_id": "../escape"})


class LearnerFiles(StoreCase):
    def test_write_text_inside_home(self):
        self.init()
        rel = store.write_text(self.home, "lessons/algebra/alg_026-slope.md", "# Slope \u2014 notes\n")
        self.assertEqual(rel, "lessons/algebra/alg_026-slope.md")
        with open(self.path("lessons", "algebra", "alg_026-slope.md"), encoding="utf-8") as handle:
            self.assertEqual(handle.read(), "# Slope \u2014 notes\n")
        self.assertEqual(store.write_text(self.home, "./PROGRESS.md", "v2"), "PROGRESS.md")
        self.assertFalse(os.path.exists(self.path("PROGRESS.md.tmp")))

    def test_write_text_refuses_escapes(self):
        self.init()
        outside = os.path.join(self.tmp, "x")
        for bad in ("../x", "charts/../../x", outside, "/etc/x", "..\\x", "C:\\x", "", "."):
            with self.assertRaises(EttaError) as caught:
                store.write_text(self.home, bad, "nope")
            self.assertEqual(caught.exception.code, "E_BAD_PATH", bad)
        self.assertFalse(os.path.exists(outside))

    def test_write_text_refuses_engine_files(self):
        self.init()
        with open(self.path("state.json"), "rb") as handle:
            before = handle.read()
        for bad in ("state.json", "State.json", "state.json.bak", "etta.json", "./etta.json",
                    "history/2026-12/2026-12-20.jsonl", "backups/state-2026-12-20.json", "pending/quiz.json"):
            with self.assertRaises(EttaError) as caught:
                store.write_text(self.home, bad, "nope")
            self.assertEqual(caught.exception.code, "E_BAD_PATH", bad)
        with open(self.path("state.json"), "rb") as handle:
            self.assertEqual(handle.read(), before)
        # The quiz report sits beside the engine's quiz record and is allowed.
        self.assertEqual(store.write_text(self.home, "quizzes/2026-12/q-1.md", "# Quiz\n"), "quizzes/2026-12/q-1.md")

    def test_write_text_refuses_a_symlink_that_leaves_home(self):
        self.init()
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        try:
            os.symlink(elsewhere, self.path("charts"))
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available here")
        with self.assertRaises(EttaError) as caught:
            store.write_text(self.home, "charts/plot.svg", "<svg/>")
        self.assertEqual(caught.exception.code, "E_BAD_PATH")
        self.assertEqual(os.listdir(elsewhere), [])

    def test_slug(self):
        self.assertEqual(store.slug("Slope-Intercept Form"), "slope-intercept-form")
        self.assertEqual(store.slug("  Schr\u00f6dinger's  Equation!! "), "schrodinger-s-equation")
        self.assertEqual(store.slug("../../etc/passwd"), "etc-passwd")
        self.assertEqual(store.slug(""), "untitled")
        self.assertEqual(store.slug(None), "untitled")
        long = store.slug("word " * 40)
        self.assertLessEqual(len(long), store.SLUG_MAX_CHARS)
        self.assertFalse(long.endswith("-"))


class DiscoverAndProbe(StoreCase):
    def test_discover_over_several_roots(self):
        root_a = os.path.join(self.tmp, "a")           # home at a/Etta
        root_b = os.path.join(self.tmp, "b")           # the root itself is a home
        root_c = os.path.join(self.tmp, "c")           # home one level down, plus a decoy
        root_d = os.path.join(self.tmp, "d")           # nothing
        home_a = os.path.join(root_a, "Etta")
        home_c = os.path.join(root_c, "Study")
        store.init_home(home_a, SETTINGS, {"name": "Ada"})
        store.init_home(root_b, SETTINGS, {"name": "Ben"})
        store.init_home(home_c, SETTINGS, {})
        os.makedirs(os.path.join(root_c, "Other", "Deep"))
        store.init_home(os.path.join(root_c, "Other", "Deep", "Etta"), SETTINGS, {})   # two levels: not found
        with open(os.path.join(root_c, "Other", "etta.json"), "w", encoding="utf-8") as handle:
            json.dump({"app": "SomethingElse"}, handle)
        os.makedirs(root_d)

        state = store.load(root_b)
        state["streak"]["last_active"] = "2026-12-20"
        store.commit(root_b, state, "test", {})

        found = store.discover([root_a, root_b, root_c, root_d, os.path.join(self.tmp, "missing")])
        self.assertEqual(found, [
            {"home": home_a, "learner": "Ada", "last_active": None, "schema_version": 1},
            {"home": root_b, "learner": "Ben", "last_active": "2026-12-20", "schema_version": 1},
            {"home": home_c, "learner": None, "last_active": None, "schema_version": 1},
        ])
        # The same home reached twice is listed once.
        self.assertEqual(len(store.discover([root_a, home_a])), 1)
        self.assertEqual(store.discover([]), [])

    def test_probe_on_a_writable_folder_leaves_no_trace(self):
        result = store.probe(self.home)
        self.assertEqual((result["writable"], result["atomic_rename"]), (True, True))
        self.assertFalse(os.path.exists(self.home))        # it did not exist before, so it is gone again
        os.makedirs(self.home)
        self.assertTrue(store.probe(self.home)["writable"])
        self.assertEqual(os.listdir(self.home), [])

    def test_probe_when_rename_is_refused(self):
        os.makedirs(self.home)
        with mock.patch("ettalib.store.os.replace", side_effect=OSError("no rename")):
            result = store.probe(self.home)
        self.assertEqual((result["writable"], result["atomic_rename"]), (True, False))
        self.assertIn("no rename", result["detail"])
        self.assertEqual(os.listdir(self.home), [])

    def test_probe_under_a_regular_file(self):
        blocker = os.path.join(self.tmp, "a-file")
        with open(blocker, "w", encoding="utf-8") as handle:
            handle.write("x")
        result = store.probe(os.path.join(blocker, "Etta"))
        self.assertEqual((result["writable"], result["atomic_rename"]), (False, False))
        self.assertTrue(result["detail"])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can write to a read-only folder")
    def test_probe_on_a_read_only_folder(self):
        locked = os.path.join(self.tmp, "locked")
        os.makedirs(locked)
        os.chmod(locked, 0o555)
        self.addCleanup(os.chmod, locked, 0o755)
        for target in (locked, os.path.join(locked, "Etta")):
            result = store.probe(target)
            self.assertFalse(result["writable"], target)
            self.assertTrue(result["detail"])


if __name__ == "__main__":
    unittest.main()
