"""Tests for ettalib.store: the learner's data folder, saving and recovery."""

import json
import os
import random
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants, quizflow, session, shape, store  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

# Local time is UTC-5, so the learner's midnight is 05:00Z.
SETTINGS = {"utc_offset_minutes": -300, "daily_goal_minutes": 45}
LEARNER = {"name": "Ada", "goal": "physics", "target": "astrophysics"}
START = "2026-12-20T15:00:00Z"
FILE_TIME = 1797786000          # a fixed file timestamp (2026-12-20), so no test reads the real clock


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
        self.assertNotIn("engine_profile", state["settings"])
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
        self.assertEqual(caught.exception.code, "E_ALREADY_INITIALIZED")

    def test_init_refuses_to_start_over_on_data_without_a_marker(self):
        self.init()
        os.remove(self.path("etta.json"))
        with self.assertRaises(EttaError) as caught:
            self.init()
        self.assertEqual(caught.exception.code, "E_ALREADY_INITIALIZED")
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


def in_format(home, version):
    """Rewrite every copy of the record in `home` to name data format `version`, as an engine
    that wrote that format left it: state.json and its copy (with their checksums), the
    marker, and the history lines that carry the number."""
    for name in ("state.json", "state.json.bak"):
        path = os.path.join(home, name)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as handle:
                snapshot = json.load(handle)
            snapshot["schema_version"] = version
            snapshot["checksum"] = store.checksum(snapshot)
            with open(path, "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, indent=1, sort_keys=True)
    marker_path = os.path.join(home, "etta.json")
    if os.path.exists(marker_path):
        with open(marker_path, encoding="utf-8") as handle:
            marker = json.load(handle)
        marker["schema_version"] = version
        with open(marker_path, "w", encoding="utf-8") as handle:
            json.dump(marker, handle, indent=1, sort_keys=True)
    for folder, _dirs, names in os.walk(os.path.join(home, "history")):
        for name in names:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                events = [json.loads(line) for line in handle if line.strip()]
            for event in events:
                if "schema_version" in event["patch"]:
                    event["patch"]["schema_version"] = version
            with open(os.path.join(folder, name), "w", encoding="utf-8") as handle:
                handle.write("".join(json.dumps(event, separators=(",", ":")) + "\n" for event in events))


def folder_files(home):
    """{relative path: (bytes, modification time)} of every file in `home`."""
    files = {}
    for folder, _dirs, names in os.walk(home):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as handle:
                files[os.path.relpath(path, home).replace(os.sep, "/")] = (handle.read(), os.stat(path).st_mtime_ns)
    return files


class DataFormat(StoreCase):
    """C375: the record's data format number. A format older than this engine reads is
    refused whole, a format it reads is brought up to its own by the steps of store.UPGRADES,
    and the number cannot be raised without a step."""

    OLDER = constants.SCHEMA_OLDEST_READ - 1

    def older_folder(self):
        self.init()
        self.commit_row("2026-12-20T15:10:00Z", attempts=1)
        in_format(self.home, self.OLDER)
        return folder_files(self.home)

    def assertOlderRefused(self, before):
        with self.assertRaises(EttaError) as caught:
            store.load(self.home)
        error = caught.exception.to_dict()
        self.assertEqual(list(error), ["ok", "code", "message", "fix", "say"])
        self.assertEqual(error["code"], "E_OLDER_SCHEMA")
        self.assertIn("data format %d" % self.OLDER, error["message"])
        self.assertIn("earlier version of Etta", error["say"])
        self.assertIn("keep it exactly as it is", error["say"])
        self.assertIn("new record in a new folder", error["say"])
        self.assertIn("init on a new, empty folder", error["fix"])
        self.assertEqual(folder_files(self.home), before, "the refusal changed the folder")

    def test_this_engine_writes_format_2_and_reads_nothing_older(self):
        self.assertEqual((constants.SCHEMA_VERSION, constants.SCHEMA_OLDEST_READ), (2, 2))
        self.assertEqual(self.init()["schema_version"], 2)

    def test_a_record_in_an_older_format_is_refused_and_left_as_it_is(self):
        self.assertOlderRefused(self.older_folder())

    def test_it_is_refused_from_whichever_copy_is_left(self):
        self.older_folder()
        os.remove(self.path("state.json"))
        self.assertOlderRefused(folder_files(self.home))        # from state.json.bak
        os.remove(self.path("state.json.bak"))
        shutil.rmtree(self.path("backups"), ignore_errors=True)
        self.assertOlderRefused(folder_files(self.home))        # from the history alone

    def test_it_is_refused_without_its_marker_and_no_marker_is_written(self):
        self.older_folder()
        os.remove(self.path("etta.json"))
        self.assertOlderRefused(folder_files(self.home))
        self.assertFalse(os.path.exists(self.path("etta.json")))

    def test_no_command_can_save_into_it(self):
        before = self.older_folder()
        with self.assertRaises(EttaError) as caught:
            store.init_home(self.home, SETTINGS, LEARNER)
        self.assertEqual(caught.exception.code, "E_ALREADY_INITIALIZED")
        self.assertEqual(folder_files(self.home), before)

    def test_there_is_a_step_for_every_format_this_engine_reads(self):
        self.assertEqual(sorted(store.UPGRADES), list(range(constants.SCHEMA_OLDEST_READ, constants.SCHEMA_VERSION)),
                         "raising constants.SCHEMA_VERSION takes a step in store.UPGRADES from the number "
                         "before (or SCHEMA_OLDEST_READ raised with it)")

    def test_raising_the_number_without_a_step_fails(self):
        self.init()
        self.commit_row("2026-12-20T15:10:00Z", attempts=1)
        before = folder_files(self.home)
        with mock.patch.object(constants, "SCHEMA_VERSION", constants.SCHEMA_VERSION + 1):
            with self.assertRaises(RuntimeError) as caught:
                store.load(self.home)
            self.assertIn("UPGRADES", str(caught.exception))
            with self.assertRaises(RuntimeError):
                store.rebuild(self.home)
        self.assertEqual(folder_files(self.home), before)

    def next_format(self):
        """The engine one data format on, with a step that moves a learner's notes."""
        def step(state):
            state["learner"]["remarks"] = state["learner"].pop("notes")
        current = constants.SCHEMA_VERSION
        for patcher in (mock.patch.object(constants, "SCHEMA_VERSION", current + 1),
                        mock.patch.dict(store.UPGRADES, {current: step})):
            patcher.start()
            self.addCleanup(patcher.stop)
        return current + 1

    def test_a_step_reaches_the_state_the_history_and_the_marker_with_the_next_save(self):
        self.init()
        self.commit_row("2026-12-20T15:10:00Z", attempts=1)
        before = folder_files(self.home)
        raised = self.next_format()

        state = store.load(self.home)
        self.assertEqual((state["schema_version"], state["learner"]["remarks"]), (raised, []))
        self.assertNotIn("notes", state["learner"])
        self.assertEqual(folder_files(self.home), before, "a load writes nothing")
        self.assertEqual(store.rebuild(self.home)["schema_version"], raised)

        saved = store.commit(self.home, state, "test", {}, now=at("2026-12-20T15:20:00Z"))
        self.assertEqual(saved["dirty"], ["history/2026-12/2026-12-20.jsonl", "state.json", "etta.json"])
        with open(self.path("state.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["schema_version"], raised)
        with open(self.path("etta.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["schema_version"], raised)
        patch = read_events(self.home)[-1]["patch"]
        self.assertEqual(patch["schema_version"], raised, "the history records the new number")
        self.assertEqual(patch["learner"]["remarks"], [], "and what the step changed")
        os.remove(self.path("state.json"))
        os.remove(self.path("state.json.bak"))
        shutil.rmtree(self.path("backups"))
        rebuilt = store.load(self.home)
        self.assertEqual(rebuilt["_recovered_from"], "history")
        self.assertEqual(saved_part(rebuilt), saved_part(state))

    def test_the_step_runs_once(self):
        self.init()
        self.next_format()
        state = store.load(self.home)
        store.commit(self.home, state, "test", {}, now=at("2026-12-20T15:20:00Z"))
        again = store.load(self.home)
        self.assertNotIn("_format_raised", again)
        saved = store.commit(self.home, again, "test", {}, now=at("2026-12-20T15:30:00Z"))
        self.assertEqual(saved["dirty"], ["history/2026-12/2026-12-20.jsonl", "state.json"])
        self.assertNotIn("schema_version", read_events(self.home)[-1]["patch"])

    def test_an_engine_of_the_format_before_refuses_what_the_step_wrote(self):
        self.init()
        raised = self.next_format()
        store.commit(self.home, store.load(self.home), "test", {}, now=at("2026-12-20T15:20:00Z"))
        with mock.patch.object(constants, "SCHEMA_VERSION", raised - 1):
            for copy_to_lose in (None, "etta.json"):
                if copy_to_lose:
                    os.remove(self.path(copy_to_lose))
                with self.assertRaises(EttaError) as caught:
                    store.load(self.home)
                self.assertEqual(caught.exception.code, "E_NEWER_SCHEMA")

    def test_a_restored_marker_names_the_format_the_state_is_in(self):
        self.init()
        stored = constants.SCHEMA_VERSION
        os.remove(self.path("etta.json"))
        self.next_format()
        store.load(self.home)
        with open(self.path("etta.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["schema_version"], stored,
                             "the marker says what the state on disk holds, not what this engine writes")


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

        self.assertEqual(result, {"seq": 1, "dirty": ["history/2026-12/2026-12-20.jsonl", "state.json"],
                                  "removed": []})
        event = read_events(self.home)[-1]
        # C376: every event names the engine that wrote it; this list had no "engine".
        # C007: and carries its origin, after the engine; this list had no "origin".
        self.assertEqual(list(event), ["seq", "at", "date", "engine", "origin", "type", "payload", "patch"])
        self.assertEqual(event["engine"], constants.SKILL_VERSION)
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
        # Through a temporary file beside it, whose name is new for every write (two commands
        # that overlap must never share one).
        sources = [call.args[0] for call in replace.call_args_list if call.args[1] == self.path("state.json")]
        self.assertEqual(len(sources), 1)
        self.assertRegex(sources[0][len(self.path("state.json")):], r"^\.\d+-[0-9a-f]+\.tmp$")

    def test_falls_back_to_overwrite_when_rename_is_refused(self):
        self.init()
        state = store.load(self.home)
        state["xp"]["total"] = 5
        with mock.patch("ettalib.store.os.replace", side_effect=OSError("rename not permitted")):
            result = store.commit(self.home, state, "test", {})
        self.assertEqual(result["seq"], 1)
        self.assertEqual(store.load(self.home)["xp"]["total"], 5)
        leftovers = [n for _f, _d, names in os.walk(self.home) for n in names if n.endswith(".tmp")]
        self.assertEqual(leftovers, [])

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

    def test_unsaveable_value_in_the_event_stops_before_anything_is_written(self):
        # C040: a number that is not finite never reaches the history through an event's
        # own fields either (Infinity and NaN are not JSON).
        self.init()
        for value in (float("inf"), float("-inf"), float("nan")):
            state = store.load(self.home)
            state["xp"]["total"] = 5
            with self.assertRaises(EttaError) as caught:
                store.commit(self.home, state, "test", {"changes": {"q1": {"score": value}}})
            self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
            self.assertEqual(len(read_events(self.home)), 1)
            self.assertEqual(store.load(self.home)["seq"], 0)
        state = store.load(self.home)
        state["xp"]["total"] = 5
        self.assertEqual(store.commit(self.home, state, "test", {"changes": {"q1": {"score": 0.5}}})["seq"], 1)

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
        _state, result = self.commit_row("2027-01-01T03:00:00Z")      # still December 31 at UTC-5
        self.assertEqual(result["dirty"][0], "history/2026-12/2026-12-31.jsonl")
        self.assertEqual(read_events(self.home)[-1]["date"], "2026-12-31")


class TheEngineOnEveryEvent(StoreCase):
    """C376: each event says which version of the engine wrote it, so a record that engines
    of several versions have saved to tells which rules produced each change."""

    def test_every_kind_of_event_names_the_engine_that_wrote_it(self):
        self.init()
        state = store.load(self.home)
        state["xp"]["total"] = 5
        store.commit(self.home, state, "note", {"n": 1}, now=at("2026-12-20T15:03:00Z"))
        # A record last saved under another course: the next save writes the line that says so.
        for name in ("state.json", "etta.json"):
            with open(self.path(name), encoding="utf-8") as handle:
                held = json.load(handle)
            held["curriculum"] = {"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION - 1}
            if name == "state.json":
                held["checksum"] = store.checksum(held)
            with open(self.path(name), "w", encoding="utf-8") as handle:
                json.dump(held, handle)
        state = store.load(self.home)
        state["xp"]["total"] = 10
        store.commit(self.home, state, "note", {"n": 2}, now=at("2026-12-20T15:04:00Z"))
        # A state with no known starting point is written whole.
        state = store.load(self.home)
        state.pop("_base")
        store.commit(self.home, state, "rebuild", {}, now=at("2026-12-20T15:05:00Z"))
        events = read_events(self.home)
        self.assertEqual([event["type"] for event in events], ["init", "note", "curriculum_upgrade", "note", "rebuild"])
        self.assertTrue(events[-1]["full"])
        for event in events:
            self.assertEqual(event["engine"], constants.SKILL_VERSION, event["type"])
            # C007: the origin comes between the engine and the type; this list went on with "type".
            self.assertEqual(list(event)[:6], ["seq", "at", "date", "engine", "origin", "type"], event["type"])

    def test_the_version_is_the_writing_engine_s_and_the_record_keeps_who_created_it(self):
        self.init()
        created_by = constants.SKILL_VERSION
        with mock.patch.object(constants, "SKILL_VERSION", "9.9.9"):
            state = store.load(self.home)
            state["xp"]["total"] = 5
            store.commit(self.home, state, "note", {}, now=at("2026-12-20T15:03:00Z"))
        events = read_events(self.home)
        self.assertEqual([event["engine"] for event in events], [created_by, "9.9.9"])
        state = store.load(self.home)
        self.assertEqual(state["skill_version"], created_by, "the state still names the engine that created it")
        self.assertNotIn("engine", state, "the event's field is the event's alone")
        self.assertEqual(store.rebuild(self.home)["xp"]["total"], 5, "the history replays as before")


class TheOriginOfEveryEvent(StoreCase):
    """C007: each event carries an id for the action it records, made from where it was
    written, its seq and its time, so the same commands at the same times write the same ids
    and two devices that go on from one record never write the same id."""

    def link(self, device):
        """A link to the shared record, as a linked folder holds one."""
        os.makedirs(self.path(store.SYNC_DIR), exist_ok=True)
        with open(self.path(store.SYNC_DIR, store.SYNC_LINK_FILE), "w", encoding="utf-8") as handle:
            json.dump({"app": "Etta", "kind": "sync-link", "device": device}, handle)

    def note(self, when):
        state = store.load(self.home)
        state["xp"]["total"] += 5
        store.commit(self.home, state, "note", {}, now=at(when))
        return read_events(self.home)[-1]

    def test_a_folder_on_its_own_names_itself_in_the_origin_with_the_seq_and_the_time(self):
        state = self.init()
        self.assertEqual(state["folder"], "f20261220T150000Z", "made from the time the record was started here")
        self.assertEqual(read_events(self.home)[0]["origin"], "f20261220T150000Z-0-20261220T150000Z")
        self.assertEqual(self.note("2026-12-20T15:03:07Z")["origin"], "f20261220T150000Z-1-20261220T150307Z")
        self.assertEqual(store.load(self.home)["folder"], "f20261220T150000Z")
        self.assertEqual(store.rebuild(self.home)["folder"], "f20261220T150000Z", "the history holds it too")

    def test_a_linked_folder_names_its_device(self):
        self.init()
        self.link("d4k9x2m7pq")
        self.assertEqual(self.note("2026-12-20T15:03:00Z")["origin"], "d4k9x2m7pq-1-20261220T150300Z")
        # A link that cannot be read, or names no device, leaves the folder's own value.
        for damaged in ("{not json", json.dumps({"device": None}), json.dumps(["d4k9x2m7pq"])):
            with open(self.path(store.SYNC_DIR, store.SYNC_LINK_FILE), "w", encoding="utf-8") as handle:
                handle.write(damaged)
            self.assertTrue(self.note("2026-12-20T15:04:00Z")["origin"].startswith("f20261220T150000Z-"), damaged)

    def test_two_devices_going_on_from_one_record_write_different_origins_in_the_same_second(self):
        self.init()
        other = os.path.join(self.tmp, "other", "Etta")
        shutil.copytree(self.home, other)
        self.link("dthisdevic")
        mine = self.note("2026-12-20T15:03:00Z")
        self.home = other
        self.link("dotherdevi")
        theirs = self.note("2026-12-20T15:03:00Z")
        self.assertEqual((mine["seq"], mine["at"], mine["type"]), (theirs["seq"], theirs["at"], theirs["type"]))
        self.assertNotEqual(mine["origin"], theirs["origin"])

    def test_the_line_that_records_a_change_of_course_has_an_origin_of_its_own(self):
        self.init()
        for name in ("state.json", "etta.json"):
            with open(self.path(name), encoding="utf-8") as handle:
                held = json.load(handle)
            held["curriculum"] = {"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION - 1}
            if name == "state.json":
                held["checksum"] = store.checksum(held)
            with open(self.path(name), "w", encoding="utf-8") as handle:
                json.dump(held, handle)
        self.note("2026-12-20T15:04:00Z")
        events = read_events(self.home)
        self.assertEqual([event["type"] for event in events], ["init", "curriculum_upgrade", "note"])
        self.assertEqual([event["origin"] for event in events[1:]],
                         ["f20261220T150000Z-1-20261220T150400Z", "f20261220T150000Z-2-20261220T150400Z"])

    def test_the_link_s_name_written_out_here_is_the_sync_modules_own(self):
        from ettalib import syncids
        self.assertEqual(store.SYNC_LINK_FILE, syncids.LINK_FILE)


class DeclaredShape(StoreCase):
    """C346: one table (ettalib/shape.py) says what the record holds. A save refuses a wrong
    kind of value that the change brought in; one that was already in the record when it was
    loaded is left as it is, and the row tables of the other modules are read from the table."""

    def bad_state(self, change):
        """state.json and its copy rewritten by hand, as a damaged file or another program might."""
        for name in ("state.json", "state.json.bak"):
            if not os.path.exists(self.path(name)):
                continue
            with open(self.path(name), encoding="utf-8") as handle:
                state = json.load(handle)
            change(state)
            state["checksum"] = store.checksum(state)
            with open(self.path(name), "w", encoding="utf-8") as handle:
                json.dump(state, handle)

    def assert_refused(self, change, *names):
        """A save of a state that `change` gave a wrong value is refused, with nothing written."""
        state = store.load(self.home)
        change(state)
        before = folder_files(self.home)
        with self.assertRaises(EttaError) as caught:
            store.commit(self.home, state, "note", {}, now=at("2026-12-20T15:03:00Z"))
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        for name in names:
            self.assertIn(name, caught.exception.message)
        self.assertIn("bug", caught.exception.fix)
        self.assertIn("Nothing was written", caught.exception.fix)
        self.assertEqual(folder_files(self.home), before, "a refused save wrote something")

    def test_a_new_record_and_a_default_row_fit_the_table(self):
        state = self.init()
        self.assertEqual(shape.problems(store._without_transient(state)), [])
        self.assertEqual(shape.undeclared(store._without_transient(state)), [])
        with open(self.path("state.json"), encoding="utf-8") as handle:
            saved = json.load(handle)
        self.assertEqual((shape.problems(saved), shape.undeclared(saved)), ([], []))
        self.assertEqual(shape.problems({"concepts": {"alg_001": store.row(state, "alg_001")}}), [])
        for event in read_events(self.home):
            self.assertEqual((shape.problems(event, shape.EVENT), shape.undeclared(event, shape.EVENT)), ([], []))

    def test_the_row_tables_are_read_from_the_one_table_and_hold_what_they_held(self):
        # What each hand-kept table held, in its order, before it was read from shape.ROW.
        sparse = [("mastery", 0.0), ("ease", constants.EASE_DEFAULT), ("interval", constants.INTERVAL_MIN),
                  ("due", None), ("last_correct", None), ("last_attempt", None), ("attempts", 0), ("streak", 0),
                  ("seeded", False), ("window", []), ("mistakes", []), ("awards", "")]
        plan = [("mastery", 0.0), ("ease", constants.EASE_DEFAULT), ("interval", 1), ("due", None),
                ("last_correct", None), ("last_attempt", None), ("attempts", 0), ("streak", 0), ("seeded", False),
                ("window", []), ("lesson_started", None), ("lesson_done", None), ("recent", [])]
        self.assertEqual(list(store.ROW_DEFAULTS.items()), sparse)
        self.assertEqual(list(session.ROW_DEFAULTS.items()), plan)
        self.assertEqual(sorted(quizflow.SCHEDULE_FIELDS),
                         sorted(("mastery", "window", "ease", "interval", "due", "streak", "attempts",
                                 "last_attempt", "last_correct")))
        self.assertEqual(quizflow.TRACKING_FIELDS,
                         ("recent", "completed_on", "retries", "recent_at_day_start", "quiz_ids", "checked_on"))
        self.assertEqual(store.ROW_DEFAULTS, shape.row_defaults(shape.SPARSE))
        self.assertEqual(session.ROW_DEFAULTS, shape.row_defaults(shape.PLAN))
        self.assertEqual(quizflow.SCHEDULE_FIELDS, shape.row_fields(shape.SCHEDULE))
        self.assertEqual(quizflow.TRACKING_FIELDS, shape.row_fields(shape.TRACKING))
        # Every table gets lists of its own: a row filled in from one never changes another.
        self.assertIsNot(store.ROW_DEFAULTS["window"], session.ROW_DEFAULTS["window"])
        self.assertIsNot(shape.row_defaults(shape.SPARSE)["mistakes"], store.ROW_DEFAULTS["mistakes"])
        # A field with a default is one of the two tables that fill defaults in, and what a
        # default is must itself fit the field.
        for field in shape.ROW:
            if field.default is not None:
                self.assertTrue(field.marks & {shape.SPARSE, shape.PLAN}, field.name)
            self.assertEqual(shape.problems({field.name: field.default}, shape.ROW), [], field.name)

    def test_a_table_names_each_field_once(self):
        tables = [value for value in vars(shape).values()
                  if isinstance(value, tuple) and value and all(isinstance(item, shape.Field) for item in value)]
        self.assertGreater(len(tables), 15)
        for table in tables:
            names = [field.name for field in table]
            self.assertEqual(len(names), len(set(names)), names)

    def test_the_fields_a_mark_asks_for_and_a_value_lacks_are_named(self):
        # C360: for the tables of files whose marked fields are always written.
        inner = (shape.Field("why", shape.TEXT, "always"), shape.Field("note", shape.TEXT))
        table = (shape.Field("plan", shape.TEXT, "always"), shape.Field("later", shape.TEXT),
                 shape.Field("awaiting", inner, "always"), shape.Field("calls", shape.Many(inner), "always"),
                 shape.Field("keyed", shape.Keyed(inner)))
        whole = {"plan": "p1", "awaiting": None, "calls": [{"why": "a"}], "keyed": {"x": {"why": "b"}}}
        self.assertEqual(shape.lacking(whole, table, "always"), [])
        self.assertEqual(shape.lacking({"awaiting": {}, "calls": [{"why": "a"}, {}], "keyed": {"x": {"note": "n"}}},
                                       table, "always"),
                         ["plan", "awaiting.why", "calls[1].why", "keyed.x.why"])
        self.assertEqual(shape.lacking(whole, table, "another mark"), [])
        # A value of the wrong kind has no fields to look for: problems() is the one that says so.
        self.assertEqual(shape.lacking({"plan": "p1", "awaiting": 3, "calls": "none"}, table, "always"), [])
        self.assertEqual(shape.lacking("not a table", table, "always"), [])

    def test_the_learners_stated_preferences_are_a_declared_field(self):
        # C439: `note --preference` keeps learner.preferences, and no line of the table named
        # it. So nothing looked at what it held: a wrong value there was saved, checksummed
        # and called healthy, and the status left the preferences out without a word. The
        # record a published 1.15.0 wrote (tests/test_stored_records.py) showed the gap.
        self.init()
        self.assertIn("preferences", [field.name for field in shape.LEARNER])

        def wrong(state):
            state["learner"]["preferences"] = "plain text on the phone"
        self.assert_refused(wrong, "preferences")
        state = store.load(self.home)
        state["learner"]["preferences"] = [{"date": "2026-12-20", "text": "plain text on the phone"}]
        store.commit(self.home, state, "note", {}, now=at("2026-12-20T15:04:00Z"))
        after = store._without_transient(store.load(self.home))
        self.assertEqual((shape.problems(after), shape.undeclared(after)), ([], []))

        # One that was already in the record when it was loaded is reported, not repaired.
        def damage(state):
            state["learner"]["preferences"] = 7
        self.bad_state(damage)
        known = shape.problems(store._without_transient(store.load(self.home)), breaking=True)
        self.assertEqual(len(known), 1, known)
        self.assertIn("preferences", known[0])

    def test_a_wrong_kind_of_value_is_refused_before_anything_is_written(self):
        # As reproduced: these three were saved, checksummed and called healthy.
        self.init()

        def row(cid, **fields):
            def change(state):
                state["concepts"][cid] = dict(store.row(state, cid), **fields)
            return change
        self.assert_refused(row("alg_001", window="oops"), "concepts.alg_001.window", "'oops'", "a list")
        self.assert_refused(row("alg_002", due="soon"), "concepts.alg_002.due", "'soon'", "a date")
        self.assert_refused(row("alg_002", streak=[]), "concepts.alg_002.streak", "a whole number")
        self.assert_refused(lambda state: state["settings"].update(daily_goal_minutes="twenty"),
                            "settings.daily_goal_minutes", "'twenty'", "a whole number")
        self.assert_refused(lambda state: state["xp"].update(total="130"), "xp.total")
        self.assert_refused(lambda state: state["xp"].update(total=None), "xp.total", "nothing")
        self.assert_refused(lambda state: state["settings"].update(utc_offset_minutes=999999),
                            "settings.utc_offset_minutes", "999999", "-720 to 840")
        self.assert_refused(lambda state: state["settings"].update(days_per_week=True), "settings.days_per_week")
        self.assert_refused(row("alg_003", mistakes=[{"date": "2026-12-20", "q": 7}]),
                            "concepts.alg_003.mistakes[0].q")
        self.assert_refused(row("alg_003", mastery=float("nan")), "concepts.alg_003.mastery")
        self.assert_refused(lambda state: state.update(concepts=[]), "concepts", "a table")
        # The record is as it was, and the next save goes through.
        self.assertEqual(self.commit_row("2026-12-20T15:04:00Z", attempts=1)[1]["seq"], 1)
        self.assertEqual(shape.problems(store._without_transient(store.load(self.home))), [])

    def test_the_first_save_of_a_new_record_is_checked_too(self):
        with self.assertRaises(EttaError) as caught:
            store.init_home(self.home, dict(SETTINGS, daily_goal_minutes="twenty"), LEARNER)
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        self.assertFalse(os.path.exists(self.path("etta.json")))
        self.assertFalse(os.path.exists(self.path("state.json")))
        self.assertFalse(os.path.exists(self.path("history")))

    def test_a_wrong_value_is_refused_before_the_line_that_records_a_change_of_course(self):
        self.init()
        self.bad_state(lambda state: state.update(
            curriculum={"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION - 1}))
        state = store.load(self.home)
        self.assertTrue(state["_curriculum_changed"])
        state["xp"]["total"] = "many"
        before = folder_files(self.home)
        with self.assertRaises(EttaError) as caught:
            store.commit(self.home, state, "note", {}, now=at("2026-12-20T15:03:00Z"))
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        self.assertEqual(folder_files(self.home), before, "the history got a line of a save that was refused")

    def test_a_wrong_value_already_in_the_record_is_left_as_it_is_and_does_not_stop_a_save(self):
        self.init()
        self.bad_state(lambda state: state["settings"].update(daily_goal_minutes="twenty"))
        state = store.load(self.home)
        self.assertEqual(state["settings"]["daily_goal_minutes"], "twenty", "a load repairs nothing")
        self.assertEqual(shape.problems(store._without_transient(state)),
                         ["settings.daily_goal_minutes holds 'twenty', where a whole number belongs"])
        # Another change is saved, and the wrong value with it, as it was.
        self.assertEqual(self.commit_row("2026-12-20T15:03:00Z", attempts=1)[1]["seq"], 1)
        self.assertEqual(store.load(self.home)["settings"]["daily_goal_minutes"], "twenty")
        # A second wrong value on top of it is a bug of this save, and is refused by name.
        state = store.load(self.home)
        state["xp"]["total"] = "many"
        with self.assertRaises(EttaError) as caught:
            store.commit(self.home, state, "note", {}, now=at("2026-12-20T15:04:00Z"))
        self.assertIn("xp.total", caught.exception.message)
        self.assertNotIn("daily_goal_minutes", caught.exception.message)
        # Setting the value again repairs it, as `set` does.
        state = store.load(self.home)
        state["settings"]["daily_goal_minutes"] = 30
        store.commit(self.home, state, "setting", {}, now=at("2026-12-20T15:05:00Z"))
        self.assertEqual(shape.problems(store._without_transient(store.load(self.home))), [])

    def test_a_wrong_value_already_in_a_list_does_not_stop_a_save_that_moves_it_along_the_list(self):
        # Review of C346: the newest quiz goes first in a row's "recent", so the entry that
        # was first becomes the second. A wrong value in that entry was already in the record,
        # yet the save was refused as this change's doing, because its place in the list had
        # changed: no quiz on that concept could be recorded again.
        self.init()
        quiz = {"date": "2026-12-20", "kind": "standard", "passed": True, "percent": 90, "quiz_id": "q-1"}
        self.commit_row("2026-12-20T15:03:00Z", attempts=1, recent=[dict(quiz)],
                        mistakes=[{"date": "2026-12-20", "q": "2 + 2", "a": "5", "correct": "4", "count": 1}])

        def damage(state):
            row = state["concepts"].get("alg_001")
            if row:                                   # the copy from before the quiz holds no row yet
                row["recent"][0]["date"] = "soon"
                row["mistakes"][0]["count"] = "once"
                state["learner"]["notes"] = [{"date": "today", "text": "likes graphs"}]
        self.bad_state(damage)
        state = store.load(self.home)
        known = shape.problems(store._without_transient(state))
        self.assertEqual(len(known), 3, known)
        row = store.row(state, "alg_001")
        row["recent"].insert(0, dict(quiz, date="2026-12-21", quiz_id="q-2"))
        row["mistakes"].insert(0, {"date": "2026-12-21", "q": "3 + 3", "a": "7", "correct": "6", "count": 1})
        store.set_row(state, "alg_001", row)
        state["learner"]["notes"].insert(0, {"date": "2026-12-21", "text": "prefers short sheets"})
        saved = store.commit(self.home, state, "quiz_record", {}, now=at("2026-12-21T15:03:00Z"))
        self.assertEqual(saved["seq"], 2)
        after = store._without_transient(store.load(self.home))
        self.assertEqual(after["concepts"]["alg_001"]["recent"][1]["date"], "soon", "left as it was")
        self.assertEqual(len(shape.problems(after)), 3)
        # A wrong value the change itself puts in a list is still refused, by name, and one
        # that differs from the wrong value already there is this change's too.
        self.assert_refused(lambda state: state["concepts"]["alg_001"]["recent"].insert(0, dict(quiz, date="then")),
                            "concepts.alg_001.recent[0].date", "'then'")
        self.assert_refused(lambda state: state["concepts"]["alg_001"]["recent"][1].update(date="later"),
                            "concepts.alg_001.recent[1].date", "'later'")

    def test_a_wrong_value_already_in_a_row_does_not_stop_a_save_that_copies_it_within_the_row(self):
        # Review of C346: when a quiz pushes an earlier day's quiz out of a full "recent", the
        # row keeps the list as it stood in "recent_at_day_start" (session.push_recent). A
        # wrong value already in that list then stands in a second field of the same row,
        # and the save was refused as if the change had brought it in.
        self.init()
        quiz = {"date": "2026-12-20", "kind": "standard", "passed": True, "percent": 90, "quiz_id": "q-1"}
        full = [dict(quiz, quiz_id="q-%d" % n) for n in range(constants.RECENT_QUIZZES_KEPT)]
        self.commit_row("2026-12-20T15:03:00Z", attempts=1, recent=full)

        def damage(state):
            row = state["concepts"].get("alg_001")
            if row:
                row["recent"][0]["kind"] = 7
        self.bad_state(damage)
        state = store.load(self.home)
        row = store.row(state, "alg_001")
        session.push_recent(row, dict(quiz, date="2026-12-21", quiz_id="q-next"))
        self.assertEqual(row["recent_at_day_start"]["recent"][0]["kind"], 7, "the list as it stood is kept")
        store.set_row(state, "alg_001", row)
        saved = store.commit(self.home, state, "quiz_record", {}, now=at("2026-12-21T15:03:00Z"))
        self.assertEqual(saved["seq"], 2)
        self.assertEqual(len(shape.problems(store._without_transient(store.load(self.home)))), 2)
        # The same wrong value in another concept's row, or in a field of another name, was
        # not in the record: that is the change's own, and is refused.
        self.assert_refused(lambda state: state["concepts"].update(
            alg_002={"attempts": 1, "recent": [dict(quiz, kind=7)]}), "concepts.alg_002.recent[0].kind")
        self.assert_refused(lambda state: state["concepts"]["alg_001"]["recent"][0].update(quiz_id=7),
                            "concepts.alg_001.recent[0].quiz_id")

    def test_a_wrong_value_changed_to_another_that_is_named_in_the_same_words_is_refused(self):
        # C438: the save told a wrong value that was already there from one the change put
        # there by the sentence that names it, and a sentence names every table as "a table",
        # every list as "a list", and a long text by its first characters. So a change from
        # one wrong value to another of the same kind passed as no change at all.
        self.init()
        long_text = "a date that runs on well past what a sentence shows of it, "
        quiz = {"date": "2026-12-20", "kind": "standard", "passed": True, "percent": 90, "quiz_id": "q-1"}
        self.commit_row("2026-12-20T15:03:00Z", attempts=1, recent=[dict(quiz)])

        def damage(state):
            state["learner"]["name"] = {"first": "Ada"}
            state["settings"]["daily_goal_minutes"] = [20]
            if state["concepts"].get("alg_001"):      # the copy from before the quiz holds no row yet
                state["concepts"]["alg_001"]["recent"][0]["date"] = long_text + "first"
        self.bad_state(damage)
        state = store.load(self.home)
        self.assertEqual(sorted(shape.problems(store._without_transient(state)))[1:],
                         ["learner.name holds a table, where text belongs",
                          "settings.daily_goal_minutes holds a list, where a whole number belongs"])
        self.assert_refused(lambda state: state["learner"].update(name={"first": "Grace"}),
                            "learner.name holds a table")
        self.assert_refused(lambda state: state["settings"].update(daily_goal_minutes=[45]),
                            "settings.daily_goal_minutes holds a list")
        self.assert_refused(lambda state: state["concepts"]["alg_001"]["recent"][0].update(date=long_text + "second"),
                            "concepts.alg_001.recent[0].date")
        # The values as they were still stop no save, wherever a change moves them in their
        # row, and a wrong value may always be set right.
        state = store.load(self.home)
        row = store.row(state, "alg_001")
        row["recent"].insert(0, dict(quiz, date="2026-12-21", quiz_id="q-2"))
        store.set_row(state, "alg_001", row)
        self.assertEqual(store.commit(self.home, state, "quiz_record", {}, now=at("2026-12-21T15:03:00Z"))["seq"], 2)
        state = store.load(self.home)
        state["learner"]["name"] = "Ada"
        self.assertEqual(store.commit(self.home, state, "setting", {}, now=at("2026-12-21T15:04:00Z"))["seq"], 3)

    def test_a_field_the_table_does_not_name_is_saved_and_never_a_problem(self):
        # A newer engine's field, or one of a concept this course no longer teaches.
        self.init()
        state = store.load(self.home)
        state["concepts"]["zzz_999"] = dict(store.row(state, "zzz_999"), attempts=2, shade="blue")
        state["settings"]["theme"] = {"dark": True}
        state["garden"] = [1, 2]
        store.commit(self.home, state, "note", {}, now=at("2026-12-20T15:03:00Z"))
        saved = store._without_transient(store.load(self.home))
        self.assertEqual((saved["concepts"]["zzz_999"]["shade"], saved["settings"]["theme"], saved["garden"]),
                         ("blue", {"dark": True}, [1, 2]))
        self.assertEqual(shape.problems(saved), [])
        self.assertEqual(sorted(shape.undeclared(saved)), ["concepts.zzz_999.shade", "garden", "settings.theme"])

    def test_every_declared_field_is_checked_and_an_undeclared_one_is_found_at_every_depth(self):
        wrong = {shape.TEXT: 5, shape.WHOLE: "5", shape.NUMBER: "0.5", shape.FLAG: 1, shape.DATE: "soon",
                 shape.TIME: "noon"}

        def sample(kind, bad=False):
            """A value of `kind`; with `bad`, one of the wrong kind."""
            if isinstance(kind, tuple):
                return "x" if bad else {field.name: sample(field.kind) for field in kind}
            if isinstance(kind, shape.Many):
                return "x" if bad else [sample(kind.kind)]
            if isinstance(kind, shape.Keyed):
                return "x" if bad else {"key": sample(kind.kind)}
            if bad:
                return wrong[kind]
            return {shape.TEXT: "x", shape.WHOLE: 5, shape.NUMBER: 0.5, shape.FLAG: True, shape.DATE: "2026-12-20",
                    shape.TIME: "2026-12-20T15:00:00Z", shape.ANYTHING: [None]}[kind]

        def walk(kind, value, path, found):
            """(path, field, the table holding it, the value holding it) for every declared field."""
            if isinstance(kind, tuple):
                for field in kind:
                    here = path + "." + field.name if path else field.name
                    found.append((here, field, value))
                    walk(field.kind, value[field.name], here, found)
            elif isinstance(kind, shape.Many):
                walk(kind.kind, value[0], path + "[0]", found)
            elif isinstance(kind, shape.Keyed):
                walk(kind.kind, value["key"], path + ".key", found)

        for table in (shape.STATE, shape.EVENT):
            whole = sample(table)
            self.assertEqual((shape.problems(whole, table), shape.undeclared(whole, table)), ([], []))
            fields = []
            walk(table, whole, "", fields)
            self.assertGreater(len(fields), 7)
            for path, field, holder in fields:
                kept = holder[field.name]
                if field.kind != shape.ANYTHING:
                    holder[field.name] = sample(field.kind, bad=True)
                    found = shape.problems(whole, table)
                    self.assertEqual(len(found), 1, (path, found))
                    self.assertTrue(found[0].startswith(path + " holds "), (path, found))
                    # Review of C346: it stops commands, and so an import, in a field marked
                    # VALUE (or with a default) and in one marked STOPS, which may hold nothing.
                    self.assertEqual(shape.problems(whole, table, breaking=True), found if field.stops else [], path)
                    self.assertEqual(field.stops, field.needs_value or shape.STOPS in field.marks, path)
                holder[field.name] = None
                self.assertEqual(len(shape.problems(whole, table)), 1 if field.needs_value else 0, path)
                del holder[field.name]
                self.assertEqual(shape.problems(whole, table), [], "a missing field is not a wrong one: " + path)
                holder[field.name] = kept
                holder["something_new"] = 1
                self.assertEqual(shape.undeclared(whole, table), [path.rsplit(".", 1)[0] + ".something_new"
                                                                   if "." in path else "something_new"], path)
                self.assertEqual(shape.problems(whole, table), [])
                del holder["something_new"]
        self.assertEqual(shape.problems("x"), ["the whole of it holds 'x', where a table of fields belongs"])
        self.assertIn("'" + "y" * shape.SHOWN_CHARS + "...'", shape.problems({"seq": "y" * 500})[0])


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

    def block_backups(self):
        """A plain file where the backups folder should be: no daily backup can be written."""
        shutil.rmtree(self.path("backups"))
        with open(self.path("backups"), "w") as handle:
            handle.write("in the way\n")

    def test_a_backup_that_cannot_be_written_still_leaves_the_previous_snapshot(self):
        # C402: both copies shared one error handler, so a failed daily backup also skipped
        # state.json.bak on every save.
        self.init()
        self.block_backups()
        state, _ = self.commit_row("2026-12-21T09:00:00Z", attempts=1)
        self.assertEqual(store.load(self.home)["concepts"]["alg_001"]["attempts"], 1, "the save itself went through")
        with open(self.path("state.json.bak"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["seq"], 0, "the snapshot before this save")

    def test_a_safety_copy_that_cannot_be_written_is_said_in_a_warning(self):
        # C402: the save succeeded and nothing told the tutor that there was no safety copy.
        self.init()
        self.block_backups()
        state, _ = self.commit_row("2026-12-21T09:00:00Z", attempts=1)
        (warning,) = state["_warnings"]
        self.assertIn("backups/state-2026-12-21.json", warning)
        self.assertNotIn("state.json.bak", warning, "that copy was written")
        self.assertIn("was saved", warning)
        with mock.patch.object(store, "_write_file_at", side_effect=self.refuse(store._write_file_at, ".bak")):
            state, _ = self.commit_row("2026-12-21T09:05:00Z", attempts=2)
        (warning,) = state["_warnings"]
        self.assertIn("backups/state-2026-12-21.json", warning)
        self.assertIn("state.json.bak", warning)

    def test_a_save_whose_safety_copies_were_written_carries_no_warning(self):
        self.init()
        state, _ = self.commit_row("2026-12-21T09:00:00Z", attempts=1)
        self.assertNotIn("_warnings", state)

    @staticmethod
    def refuse(real, ending):
        def write(path, data, mtime_ns):
            if path.endswith(ending):
                raise OSError(28, "No space left on device", path)
            return real(path, data, mtime_ns)
        return write

    def test_safety_copies_says_what_the_folder_holds_of_them(self):
        self.init()
        self.assertEqual(store.safety_copies(self.home),
                         {"previous_snapshot": "missing", "backups": 1, "newest_backup": "2026-12-20",
                          "newest_backup_ok": True, "usable": True})
        self.commit_row("2026-12-21T09:00:00Z", attempts=1)
        self.assertEqual(store.safety_copies(self.home),
                         {"previous_snapshot": "ok", "backups": 2, "newest_backup": "2026-12-21",
                          "newest_backup_ok": True, "usable": True})
        for name in ("state.json.bak", "backups/state-2026-12-21.json"):
            with open(self.path(*name.split("/")), "w") as handle:
                handle.write("{ cut sho")
        self.assertEqual(store.safety_copies(self.home),
                         {"previous_snapshot": "damaged", "backups": 2, "newest_backup": "2026-12-21",
                          "newest_backup_ok": False, "usable": True})
        with open(self.path("backups", "state-2026-12-20.json"), "w") as handle:
            handle.write("{ cut sho")
        self.assertIs(store.safety_copies(self.home)["usable"], False)
        shutil.rmtree(self.path("backups"))
        os.remove(self.path("state.json.bak"))
        self.assertEqual(store.safety_copies(self.home),
                         {"previous_snapshot": "missing", "backups": 0, "newest_backup": None,
                          "newest_backup_ok": None, "usable": False})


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

    def test_load_reads_only_the_newest_day_files(self):
        self.init()
        for day in range(1, 6):
            self.commit_row((at(START) + timedelta(days=day)).isoformat(), attempts=day)
        self.assertEqual(len(store._history_files(self.home)), 6)
        with mock.patch("ettalib.store._events_in", wraps=store._events_in) as read:
            store.load(self.home)
        self.assertEqual(read.call_count, store.TAIL_SCAN_DAY_FILES)

    def test_a_local_date_that_moves_back_never_writes_into_an_older_day_file(self):
        # 03:00Z on December 22 is still the 21st at UTC-5. The learner then turns out to be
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


class TheDaysQuizzesInTheOrderTheyWereOpened(StoreCase):
    """C419, after its review: a second quiz opened in the same second as a recorded one gets
    its id with "-2" (quizflow._new_quiz_id). `quiz_ids_on` put the day's quizzes in the order
    of their file names, where "...-trig_001-2.json" comes before "...-trig_001.json", so
    the second quiz was listed first. Since a replayed sitting may stamp all its events in one
    second, a review and its retry came out in the wrong order, and `status` showed the
    mastery from before the retry as the start of the day."""

    FIRST = "q-20261222-235930-trig_001"

    def record(self, quiz_id, recorded_on="2026-12-22"):
        store.save_quiz_record(self.home, {"quiz_id": quiz_id, "kind": "review", "concept": "trig_001",
                                           "date": recorded_on})
        return quiz_id

    def test_a_second_quiz_with_the_same_id_comes_after_the_first(self):
        second = self.record(self.FIRST + "-2")
        first = self.record(self.FIRST)
        self.assertEqual(sorted(name for name in os.listdir(os.path.join(self.home, "quizzes", "2026-12"))),
                         [second + ".json", first + ".json"], "the order of the file names is the wrong one")
        self.assertEqual(store.quiz_ids_on(self.home, date(2026, 12, 22)), [first, second])

    def test_the_tenth_comes_after_the_ninth_and_other_quizzes_keep_their_places(self):
        earlier = self.record("q-20261222-090000-alg_001")
        other_topic = self.record("q-20261222-235930-alg_002")
        later = self.record("q-20261222-235931-alg_001")
        same = [self.record(self.FIRST)] + [self.record("%s-%d" % (self.FIRST, number)) for number in range(2, 12)]
        self.assertEqual(store.quiz_ids_on(self.home, date(2026, 12, 22)), [earlier, other_topic] + same + [later])

    def test_the_order_is_the_same_for_quizzes_found_through_the_history(self):
        # A quiz opened before the days whose files are read is found by its recording
        # event, and those ids are put in order by the same key.
        ids = [self.FIRST + "-10", self.FIRST + "-2", self.FIRST, "q-20261222-235929-trig_001-3",
               self.FIRST + "-9"]
        self.assertEqual(sorted(ids, key=store.quiz_id_order),
                         ["q-20261222-235929-trig_001-3", self.FIRST, self.FIRST + "-2", self.FIRST + "-9",
                          self.FIRST + "-10"])
        self.assertEqual(sorted(["q-20261222-235930-placement-2", "q-20261222-235930-placement"],
                                key=store.quiz_id_order),
                         ["q-20261222-235930-placement", "q-20261222-235930-placement-2"])


class PendingAndQuizRecords(StoreCase):
    KEY = [{"id": "q1", "type": "fill_in_blank", "prompt": "Solve 2x = 8", "blanks": ["the-answer-is-four"],
            "explanation": "Divide both sides by two \u2192 x = 4"}]

    def test_seal_round_trip_hides_the_answer(self):
        sealed = store.seal(self.KEY)
        self.assertIsInstance(sealed, str)
        self.assertEqual(store.unseal(sealed), self.KEY)
        for plain in ("the-answer-is-four", "blanks", "Divide"):
            self.assertNotIn(plain, sealed)

    def test_unseal_stops_at_a_size_no_quiz_reaches(self):
        # C167: nothing limited what a sealed text unpacks to, so a small crafted one in an
        # imported pending/quiz.json could fill the memory.
        import base64
        import zlib
        bomb = base64.b64encode(zlib.compress(b'"' + b"a" * (store.SEALED_MAX_BYTES + 10) + b'"')).decode("ascii")
        self.assertLess(len(bomb), 100000)
        with mock.patch.object(zlib, "decompress", side_effect=AssertionError("unpacked without a limit")):
            with self.assertRaises(EttaError) as caught:
                store.unseal(bomb)
        self.assertEqual(caught.exception.code, "E_PENDING_CORRUPT")
        with mock.patch.object(store, "SEALED_MAX_BYTES", 20):
            with self.assertRaises(EttaError) as caught:
                store.unseal(store.seal(self.KEY))
        self.assertEqual(caught.exception.code, "E_PENDING_CORRUPT")

    def test_unseal_rejects_a_sealed_text_that_stops_early(self):
        # The limit reads the stream in a way that does not complain by itself when it ends early.
        import base64
        import zlib
        whole = zlib.compress(json.dumps(self.KEY).encode("utf-8"))
        for cut in (1, 4, len(whole) // 2):
            with self.assertRaises(EttaError) as caught:
                store.unseal(base64.b64encode(whole[:-cut]).decode("ascii"))
            self.assertEqual(caught.exception.code, "E_PENDING_CORRUPT")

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
        # C418: this test once stored a record of three fields ("quiz_id", "kind" and
        # "questions") and read it back. A file that lacks what a record's readers use is
        # damage now, so the record stored here is a whole one, with the same questions.
        record = self.whole_record(questions=self.KEY, results=[], review=[],
                                   score={"correct": 0, "total": 0, "percent": 0})
        self.assertEqual(store.save_quiz_record(self.home, record),
                         ["quizzes/2026-12/q-20261220-153000-alg_026.json"])
        self.assertEqual(store.load_quiz_record(self.home, "q-20261220-153000-alg_026"), record)

    def test_a_quiz_record_that_is_there_but_cannot_be_read_is_told_from_one_that_is_missing(self):
        # C057: a file cut short, or one that is some other quiz's, is damage; no file is a
        # record this folder does not hold. The two were not told apart.
        self.init()
        quiz_id = "q-20261220-153000-alg_026"
        self.assertEqual(store.quiz_record_problem(self.home, quiz_id), "missing")
        self.assertEqual(store.quiz_ids_held(self.home), [])
        # C418: once a record of three fields, which no longer reads (see the round trip above).
        store.save_quiz_record(self.home, self.whole_record(questions=self.KEY, results=[], review=[],
                                                            score={"correct": 0, "total": 0, "percent": 0}))
        self.assertIsNone(store.quiz_record_problem(self.home, quiz_id))
        path = self.path("quizzes", "2026-12", quiz_id + ".json")
        with open(path, "rb") as handle:
            whole = handle.read()
        for damaged in (whole[:20], b"", b"[1, 2]", b'"text"', whole.replace(b"153000", b"153001"),
                        b"[" * 100000, b"\xff\xfe not text"):
            with open(path, "wb") as handle:
                handle.write(damaged)
            self.assertEqual(store.quiz_record_problem(self.home, quiz_id), "unreadable", damaged[:30])
        # What counts as a record file here: a quiz id's own name, in the month its id names.
        for stray in ("quizzes/2026-12/%s.md" % quiz_id, "quizzes/2026-11/%s.json" % quiz_id,
                      "quizzes/2026-12/q-notes.json", "quizzes/%s.json" % quiz_id):
            store.write_raw(self.home, stray, b"x", None)
        self.assertEqual(store.quiz_ids_held(self.home), [quiz_id])
        self.assertEqual(store.quiz_record_problem(self.home, "not an id"), "missing")

    # C418: a quiz record was read back as soon as its file held a JSON object, and counted as
    # this quiz's record as soon as its id matched. A reader then met a field that was gone
    # (an internal error), handed on a value of the wrong kind, or answered for another quiz.

    QUIZ = "q-20261220-153000-alg_026"

    def whole_record(self, **changed):
        """A record that holds what every reader of one uses, and nothing else."""
        record = {"quiz_id": self.QUIZ, "kind": "standard", "title": "Limit Laws", "date": "2026-12-20",
                  "questions": [{"id": "q1", "prompt": "Solve 2x = 8"}, {"id": "q2", "prompt": "Solve 3x = 9"}],
                  "results": [{"id": "q1", "verdict": "correct", "score": 1.0},
                              {"id": "q2", "verdict": "incorrect", "score": 0.0}],
                  "score": {"correct": 1, "total": 2, "percent": 50}, "passed": False,
                  "review": [{"id": "q1", "verdict": "correct"}, {"id": "q2", "verdict": "incorrect"}]}
        record.update(changed)
        return record

    def put_record(self, record):
        store.write_raw(self.home, store.quiz_record_path(self.QUIZ), json.dumps(record).encode("utf-8"), None)

    def assert_damaged(self, record, words):
        self.put_record(record)
        self.assertEqual(store.quiz_record_problem(self.home, self.QUIZ), "unreadable", words)
        self.assertIsNotNone(store.quiz_record_fault(record, self.QUIZ), words)
        with self.assertRaises(EttaError) as caught:
            store.load_quiz_record(self.home, self.QUIZ)
        error = caught.exception
        self.assertEqual(error.code, "E_UNKNOWN_QUIZ")
        self.assertIn("is damaged", error.message)
        self.assertIn(words, error.message)
        self.assertIn(store.quiz_record_path(self.QUIZ), error.message, "the file is named")
        self.assertIn("earlier complete export", error.fix)
        self.assertIn("another device", error.fix)
        self.assertIn("Nothing was changed.", error.fix)

    def test_a_record_that_holds_what_its_readers_use_reads(self):
        self.init()
        record = self.whole_record()
        self.put_record(record)
        self.assertIsNone(store.quiz_record_fault(record, self.QUIZ))
        self.assertIsNone(store.quiz_record_problem(self.home, self.QUIZ))
        self.assertEqual(store.load_quiz_record(self.home, self.QUIZ), record)

    def test_a_record_without_a_field_its_readers_use_is_damaged(self):
        self.init()
        for field in ("kind", "title", "date", "questions", "results", "score", "passed", "review"):
            record = self.whole_record()
            del record[field]
            self.assert_damaged(record, '"%s"' % field)

    def test_a_record_that_holds_another_quizzes_id_or_none_is_damaged(self):
        self.init()
        self.assert_damaged(self.whole_record(quiz_id=self.QUIZ + "-2"), "another quiz")
        record = self.whole_record()
        del record["quiz_id"]
        self.assert_damaged(record, "another quiz")

    def test_a_field_of_the_wrong_kind_is_damage(self):
        self.init()
        for field, value in (("kind", 7), ("title", None), ("date", 20261220), ("questions", {}),
                             ("results", "none"), ("score", [1, 2, 50]), ("passed", "yes"), ("passed", 1),
                             ("review", {"q1": "correct"})):
            self.assert_damaged(self.whole_record(**{field: value}), '"%s"' % field)

    def test_a_score_that_does_not_hold_its_three_whole_numbers_is_damage(self):
        self.init()
        for score in ({"correct": 1, "total": "2", "percent": 50}, {"correct": 1, "total": 2},
                      {"correct": True, "total": 2, "percent": 50}, {"correct": 1.0, "total": 2, "percent": 50},
                      {"correct": 1, "total": 2, "percent": None}):
            self.assert_damaged(self.whole_record(score=score), "three whole numbers")

    def test_a_score_whose_numbers_contradict_one_another_is_damage(self):
        # Only the three numbers are set against one another. Whether they are the numbers
        # the results give is not worked out here: that is the grading's own rule.
        self.init()
        for score in ({"correct": 0, "total": 2, "percent": 100}, {"correct": 3, "total": 2, "percent": 100},
                      {"correct": -1, "total": 2, "percent": 0}, {"correct": 1, "total": 2, "percent": 150},
                      {"correct": 1, "total": 0, "percent": 0}, {"correct": 2, "total": 2, "percent": 50}):
            self.assert_damaged(self.whole_record(score=score), "contradict")
        for score in ({"correct": 2, "total": 3, "percent": 67}, {"correct": 2, "total": 3, "percent": 66},
                      {"correct": 0, "total": 0, "percent": 0}, {"correct": 7, "total": 8, "percent": 88},
                      {"correct": 1, "total": 2, "percent": 50, "partial_credit": [{"question": 2, "score": 0.5}]}):
            self.put_record(self.whole_record(score=score))
            self.assertIsNone(store.quiz_record_problem(self.home, self.QUIZ), score)

    def test_questions_results_and_review_entries_the_readers_cannot_pair_are_damage(self):
        self.init()
        whole = self.whole_record()
        self.assert_damaged(self.whole_record(questions=whole["questions"][:1] + ["q2"]), '"questions"')
        self.assert_damaged(self.whole_record(questions=[{"prompt": "no id"}] + whole["questions"]), '"questions"')
        self.assert_damaged(self.whole_record(results=whole["results"] + [{"id": "q9", "verdict": "correct",
                                                                          "score": 1.0}]), '"results"')
        self.assert_damaged(self.whole_record(results=[{"id": "q1", "score": 1.0}]), '"results"')
        self.assert_damaged(self.whole_record(results=[{"id": "q1", "verdict": "correct"}]), '"results"')
        self.assert_damaged(self.whole_record(review=["q1 was right"]), '"review"')
        # Fewer results than questions is a shape the readers take (a pairing goes by the results).
        self.put_record(self.whole_record(results=whole["results"][:1]))
        self.assertIsNone(store.quiz_record_problem(self.home, self.QUIZ))

    def test_fields_the_check_does_not_name_never_matter(self):
        # A field a newer engine adds, the fields only some quizzes hold, and the log, which
        # quizlog alone reads and answers for (C165: a record without its log still reads).
        self.init()
        record = self.whole_record(concept="alg_026", concepts=["alg_026"], seeded=[], xp=[], badges=[],
                                   amended={}, from_a_newer_engine={"anything": [1, 2, 3]}, log="gone")
        self.put_record(record)
        self.assertIsNone(store.quiz_record_problem(self.home, self.QUIZ))
        self.assertEqual(store.load_quiz_record(self.home, self.QUIZ), record)

    def test_a_record_that_is_not_there_keeps_its_own_words(self):
        self.init()
        with self.assertRaises(EttaError) as caught:
            store.load_quiz_record(self.home, self.QUIZ)
        self.assertEqual(caught.exception.code, "E_UNKNOWN_QUIZ")
        self.assertIn("No recorded quiz with the id", caught.exception.message)
        self.assertNotIn("damaged", caught.exception.message)

    def test_a_file_cut_short_is_said_to_be_damaged_not_to_be_missing(self):
        # Before, a file that was there and did not parse was answered as "No recorded quiz".
        self.init()
        store.write_raw(self.home, store.quiz_record_path(self.QUIZ), b'{"quiz_id": "q-2026', None)
        with self.assertRaises(EttaError) as caught:
            store.load_quiz_record(self.home, self.QUIZ)
        self.assertEqual(caught.exception.code, "E_UNKNOWN_QUIZ")
        self.assertIn("is damaged", caught.exception.message)
        self.assertIn("cut short", caught.exception.message)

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
            # C375: these three said 1 while that was the data format's number.
            {"home": home_a, "learner": "Ada", "last_active": None, "schema_version": constants.SCHEMA_VERSION},
            {"home": root_b, "learner": "Ben", "last_active": "2026-12-20", "schema_version": constants.SCHEMA_VERSION},
            {"home": home_c, "learner": None, "last_active": None, "schema_version": constants.SCHEMA_VERSION},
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


class DefaultSearch(StoreCase):
    """open with no folder named: $ETTA_HOME, then the current folder, then ~/Etta."""

    def setUp(self):
        super().setUp()
        self.user_home = os.path.join(self.tmp, "user")
        self.cwd = os.path.join(self.tmp, "work")
        os.makedirs(self.user_home)
        os.makedirs(self.cwd)

    def find(self, env=None):
        return store.find_homes(environ=env or {}, cwd=self.cwd, user_home=self.user_home)

    def test_nothing_found_suggests_the_home_folder(self):
        found = self.find()
        default = os.path.join(self.user_home, "Etta")
        self.assertEqual(found, {"homes": [], "looked_in": [self.cwd, default], "suggest_home": default})
        self.assertFalse(os.path.exists(default), "looking creates nothing")

    def test_the_current_folder_itself_its_etta_folder_and_one_level_down(self):
        for n, inside in enumerate(("", "Etta", "Study")):
            self.cwd = os.path.join(self.tmp, "work%d" % n)
            home = os.path.join(self.cwd, inside) if inside else self.cwd
            store.init_home(home, SETTINGS, {"name": "Ada"})
            found = self.find()
            self.assertEqual([entry["home"] for entry in found["homes"]], [home], inside)
            self.assertEqual(found["homes"][0]["learner"], "Ada")
            self.assertEqual(found["looked_in"], [self.cwd], "stops where it found one")

    def test_two_levels_down_is_too_deep(self):
        store.init_home(os.path.join(self.cwd, "a", "b", "Etta"), SETTINGS, {})
        self.assertEqual(self.find()["homes"], [])

    def test_the_home_folder_comes_last(self):
        default = os.path.join(self.user_home, "Etta")
        store.init_home(default, SETTINGS, {"name": "Ben"})
        found = self.find()
        self.assertEqual([entry["home"] for entry in found["homes"]], [default])
        self.assertEqual(found["looked_in"], [self.cwd, default])
        store.init_home(os.path.join(self.cwd, "Etta"), SETTINGS, {"name": "Ada"})
        self.assertEqual(self.find()["homes"][0]["learner"], "Ada", "the current folder wins")

    def test_etta_home_comes_first_and_is_the_suggestion(self):
        named = os.path.join(self.tmp, "Synced", "MyEtta")
        store.init_home(os.path.join(self.cwd, "Etta"), SETTINGS, {"name": "Ada"})
        empty = self.find({constants.DEFAULT_HOME_ENV: named})
        self.assertEqual(empty["looked_in"][0], named)
        self.assertEqual(empty["suggest_home"], named)
        self.assertEqual(empty["homes"][0]["learner"], "Ada", "an empty $ETTA_HOME falls through")
        store.init_home(named, SETTINGS, {"name": "Cy"})
        found = self.find({constants.DEFAULT_HOME_ENV: named})
        self.assertEqual(([entry["home"] for entry in found["homes"]], found["looked_in"]), ([named], [named]))

    def test_etta_home_may_name_the_folder_that_holds_etta(self):
        parent = os.path.join(self.tmp, "Synced")
        store.init_home(os.path.join(parent, "Etta"), SETTINGS, {})
        found = self.find({constants.DEFAULT_HOME_ENV: parent})
        self.assertEqual([entry["home"] for entry in found["homes"]], [os.path.join(parent, "Etta")])

    def test_the_same_folder_reached_twice_is_listed_once(self):
        self.cwd = self.user_home                   # working in the home folder itself
        store.init_home(os.path.join(self.user_home, "Etta"), SETTINGS, {})
        found = self.find()
        self.assertEqual(len(found["homes"]), 1)
        self.assertEqual(found["looked_in"], [self.user_home])

    def test_several_homes_in_the_current_folder_are_all_listed(self):
        store.init_home(os.path.join(self.cwd, "Ada"), SETTINGS, {"name": "Ada"})
        store.init_home(os.path.join(self.cwd, "Ben"), SETTINGS, {"name": "Ben"})
        self.assertEqual([entry["learner"] for entry in self.find()["homes"]], ["Ada", "Ben"])


class CurriculumChange(StoreCase):
    """A state last saved with another curriculum loads whole and records the change once."""

    OLD = {"id": "astrolabe-421", "version": 3}

    def setUp(self):
        super().setUp()
        self.init()
        self.commit_row("2026-12-20T15:01:00Z", "alg_001", attempts=2, mastery=0.9)
        self.commit_row("2026-12-20T15:02:00Z", "zzz_999", attempts=1, mastery=0.4)   # an id no curriculum has
        self.make_old()

    def make_old(self, curriculum=OLD):
        """Rewrite the snapshot and the marker as an older skill would have left them."""
        with open(self.path("etta.json"), encoding="utf-8") as handle:
            marker = json.load(handle)
        marker["curriculum"] = dict(curriculum or self.OLD)
        with open(self.path("etta.json"), "w", encoding="utf-8") as handle:
            json.dump(marker, handle)
        with open(self.path("state.json"), encoding="utf-8") as handle:
            snapshot = json.load(handle)
        if curriculum is None:
            snapshot.pop("curriculum")
        else:
            snapshot["curriculum"] = dict(curriculum)
        snapshot["checksum"] = store.checksum(snapshot)
        with open(self.path("state.json"), "w", encoding="utf-8") as handle:
            json.dump(snapshot, handle)

    def test_load_keeps_every_row_and_notes_the_change(self):
        state = store.load(self.home)
        self.assertEqual(state["_curriculum_changed"], {
            "from": self.OLD, "to": {"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION}})
        self.assertEqual(sorted(state["concepts"]), ["alg_001", "zzz_999"])
        self.assertNotIn("_recovered_from", state)
        with open(self.path("state.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["curriculum"], self.OLD, "loading writes nothing")

    def test_the_next_commit_records_the_upgrade_first(self):
        state = store.load(self.home)
        row = store.row(state, "alg_002")
        row["attempts"] = 1
        store.set_row(state, "alg_002", row)
        result = store.commit(self.home, state, "quiz_record", {"quiz_id": "q"}, now=at("2026-12-20T15:05:00Z"))
        self.assertEqual(result["seq"], 4)
        self.assertIn("etta.json", result["dirty"])
        events = read_events(self.home)
        self.assertEqual([(e["seq"], e["type"]) for e in events[-2:]], [(3, "curriculum_upgrade"), (4, "quiz_record")])
        upgrade = events[-2]
        current = {"id": constants.CURRICULUM_ID, "version": constants.CURRICULUM_VERSION}
        self.assertEqual(upgrade["payload"], {"from": self.OLD, "to": current, "concepts_kept": 3})
        self.assertEqual(upgrade["patch"], {"concepts": {}, "curriculum": current})
        self.assertNotIn("curriculum", events[-1]["patch"], "the change is recorded once")
        self.assertEqual(sorted(events[-1]["patch"]["concepts"]), ["alg_002"])

        again = store.load(self.home)
        self.assertNotIn("_curriculum_changed", again)
        self.assertEqual(again["curriculum"], current)
        self.assertEqual(sorted(again["concepts"]), ["alg_001", "alg_002", "zzz_999"], "no row dropped")
        with open(self.path("etta.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["curriculum"], current)
        self.assertEqual(saved_part(store.rebuild(self.home)), saved_part(again))
        store.commit(self.home, again, "test", {}, now=at("2026-12-20T15:06:00Z"))
        self.assertEqual([e["type"] for e in read_events(self.home)].count("curriculum_upgrade"), 1)

    def test_open_can_record_it_on_its_own(self):
        state = store.load(self.home)
        out = store.record_curriculum_upgrade(self.home, state, now=at("2026-12-20T15:05:00Z"))
        self.assertEqual((out["seq"], out["from"], out["concepts_kept"]), (3, self.OLD, 2))
        self.assertEqual(out["dirty"], ["history/2026-12/2026-12-20.jsonl", "state.json", "etta.json"])
        self.assertEqual(read_events(self.home)[-1]["type"], "curriculum_upgrade")
        before = state["activity"]
        self.assertEqual(before["last_event_kind"], "test", "not counted as study")
        self.assertIsNone(store.record_curriculum_upgrade(self.home, state))
        self.assertIsNone(store.record_curriculum_upgrade(self.home, store.load(self.home)))

    def test_no_save_is_made_while_a_load_of_the_shared_record_is_half_moved_in(self):
        # C015: the backstop under every save. While .etta-sync/apply.json is there the folder
        # holds part of two records, and a history line written now is written over or stops the
        # move from finishing. Neither the upgrade's own line nor the commit's is written.
        os.makedirs(self.path(".etta-sync"))
        with open(self.path(".etta-sync", "apply.json"), "w", encoding="utf-8") as handle:
            handle.write("{}")
        self.assertEqual(os.path.join(store.SYNC_DIR, store.SYNC_APPLY_FILE), os.path.join(".etta-sync", "apply.json"))

        def tree():
            found = {}
            for base, _, names in os.walk(self.home):
                for name in names:
                    with open(os.path.join(base, name), "rb") as handle:
                        found[os.path.relpath(os.path.join(base, name), self.home)] = handle.read()
            return found
        before = tree()
        for save in (lambda state: store.commit(self.home, state, "note", {}, now=at("2026-12-20T15:05:00Z")),
                     lambda state: store.record_curriculum_upgrade(self.home, state, now=at("2026-12-20T15:05:00Z"))):
            with self.assertRaises(EttaError) as caught:
                save(store.load(self.home))
            self.assertEqual(caught.exception.code, "E_SYNC_LOAD_UNFINISHED")
            self.assertIn("sync next", caught.exception.fix)
            self.assertEqual(tree(), before, "nothing was written")
        os.remove(self.path(".etta-sync", "apply.json"))
        state = store.load(self.home)
        self.assertIn("_curriculum_changed", state, "the change is still waiting to be recorded")
        self.assertEqual(store.record_curriculum_upgrade(self.home, state, now=at("2026-12-20T15:06:00Z"))["seq"], 3)

    def test_a_state_with_no_curriculum_note_is_upgraded_too(self):
        self.make_old(None)
        state = store.load(self.home)
        self.assertIsNone(state["_curriculum_changed"]["from"])
        store.commit(self.home, state, "test", {}, now=at("2026-12-20T15:05:00Z"))
        self.assertEqual(store.load(self.home)["curriculum"]["id"], constants.CURRICULUM_ID)

    def test_a_save_cut_short_after_the_upgrade_line_is_healed(self):
        state = store.load(self.home)
        state["xp"]["total"] = 30
        real_write = store._write_file

        def refuse_state(path, data):
            if path.endswith("state.json"):
                raise OSError("disk went away")
            real_write(path, data)

        with mock.patch("ettalib.store._write_file", side_effect=refuse_state):
            with self.assertRaises(EttaError):
                store.commit(self.home, state, "test", {}, now=at("2026-12-20T15:05:00Z"))
        healed = store.load(self.home)
        self.assertEqual((healed["seq"], healed["xp"]["total"]), (4, 30))
        self.assertEqual(healed["curriculum"]["id"], constants.CURRICULUM_ID)
        self.assertNotIn("_curriculum_changed", healed)


class HistoryCheck(StoreCase):
    """check_history: what the log holds, compared with the record's last change (C016, C063)."""

    def setUp(self):
        super().setUp()
        self.init()
        for day in range(1, 6):
            self.commit_row((at(START) + timedelta(days=day)).isoformat(), attempts=day)
        self.files = store.history_paths(self.home)

    def lines(self, path):
        with open(path, "rb") as handle:
            return handle.read().splitlines(True)

    def check(self):
        return store.check_history(self.home, store.load(self.home)["seq"])

    def test_a_whole_history_lacks_nothing(self):
        self.assertEqual(self.check(), {"events": 6, "unreadable_lines": 0, "missing": 0, "holes": 0})

    def test_a_line_gone_from_the_middle_is_a_hole(self):
        os.remove(self.files[2])
        self.assertEqual(self.check(), {"events": 5, "unreadable_lines": 0, "missing": 1, "holes": 1})

    def test_a_line_cut_short_in_the_middle_is_a_hole_and_an_unreadable_line(self):
        (line,) = self.lines(self.files[2])
        with open(self.files[2], "wb") as handle:
            handle.write(line[:len(line) // 2] + b"\n")
        self.assertEqual(self.check(), {"events": 5, "unreadable_lines": 1, "missing": 1, "holes": 1})

    def test_a_save_cut_off_while_writing_its_line_leaves_a_line_that_means_nothing_is_missing(self):
        # The next save starts a new line after the torn one and uses the number again.
        (line,) = self.lines(self.files[-1])
        with open(self.files[-1], "ab") as handle:
            handle.write(line[:len(line) // 2].replace(b'"seq":5', b'"seq":6'))
        self.commit_row((at(START) + timedelta(days=5, minutes=5)).isoformat(), attempts=6)
        self.assertEqual(self.check(), {"events": 7, "unreadable_lines": 1, "missing": 0, "holes": 0})

    def test_a_history_that_starts_late_misses_changes_but_has_no_hole(self):
        for path in self.files[:-2]:            # a working copy: the newest day files only
            os.remove(path)
        self.assertEqual(self.check(), {"events": 2, "unreadable_lines": 0, "missing": 4, "holes": 0})

    def test_a_history_that_stops_before_the_snapshot_misses_changes_but_has_no_hole(self):
        os.remove(self.files[-1])
        self.assertEqual(store.check_history(self.home, 5),
                         {"events": 5, "unreadable_lines": 0, "missing": 1, "holes": 0})

    def test_a_hole_before_a_whole_state_event_is_missing_but_no_longer_a_hole(self):
        os.remove(self.files[2])
        state = store.load(self.home)
        state["_history_behind"] = True         # as a save after a recovery records the whole state
        store.commit(self.home, state, "test", {}, now=at(START) + timedelta(days=6))
        self.assertEqual(self.check(), {"events": 6, "unreadable_lines": 0, "missing": 1, "holes": 0})

    def test_a_long_history_is_counted_a_line_at_a_time_and_not_held_whole(self):
        # The export and doctor both run this check, the export after every quiz of a trial
        # sitting: it keeps each event's number and no more, however long the history is.
        import tracemalloc
        (line,) = self.lines(self.files[-1])
        event = json.loads(line.decode("utf-8"))
        event["payload"] = {"text": "x" * 4000}
        with open(self.files[-1], "ab") as handle:
            for seq in range(6, 506):
                handle.write(json.dumps(dict(event, seq=seq), separators=(",", ":")).encode("utf-8") + b"\n")
        on_disk = os.path.getsize(self.files[-1])
        tracemalloc.start()
        try:
            found = store.check_history(self.home, 505)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertEqual(found, {"events": 506, "unreadable_lines": 0, "missing": 0, "holes": 0})
        self.assertLess(peak, on_disk // 2, "the events themselves are not kept")

    def test_the_rebuild_still_counts_as_it_did(self):
        os.remove(self.files[2])
        self.assertEqual(store.rebuild(self.home)["_log_missing"], 1)
        os.remove(self.files[0])
        rebuilt = store.rebuild(self.home)
        self.assertEqual((rebuilt["_log_missing"], rebuilt.get("_log_headless")), (2, True))

    # C416: a line that still reads as JSON and still carries its number, and has lost its
    # patch, was taken for an event that changed nothing. The history then looked whole, and a
    # rebuild from it left that change out without a word.

    def drop_patch(self, path):
        """Rewrite the one event of a day file without its patch. Returns the event's number."""
        (line,) = self.lines(path)
        event = json.loads(line.decode("utf-8"))
        del event["patch"]
        with open(path, "wb") as handle:
            handle.write(json.dumps(event, separators=(",", ":")).encode("utf-8") + b"\n")
        return event["seq"]

    def test_an_event_without_its_patch_in_the_middle_is_a_hole(self):
        lost = self.drop_patch(self.files[2])
        self.assertEqual(self.check(), {"events": 5, "unreadable_lines": 0, "missing": 1, "holes": 1})
        self.assertEqual(store.history_holes(self.home), [[lost, lost]])

    def test_the_newest_event_without_its_patch_is_a_hole_although_no_event_follows_it(self):
        lost = self.drop_patch(self.files[-1])
        self.assertEqual(self.check(), {"events": 5, "unreadable_lines": 0, "missing": 1, "holes": 1})
        self.assertEqual(store.history_holes(self.home), [[lost, lost]])

    def test_a_patch_that_is_not_a_table_is_no_patch(self):
        (line,) = self.lines(self.files[3])
        event = dict(json.loads(line.decode("utf-8")), patch="lost")
        with open(self.files[3], "wb") as handle:
            handle.write(json.dumps(event).encode("utf-8") + b"\n")
        self.assertEqual(self.check(), {"events": 5, "unreadable_lines": 0, "missing": 1, "holes": 1})

    def test_an_event_that_changed_nothing_carries_a_patch_and_is_no_hole(self):
        # Every event the engine writes has a patch, the ones that change no section too.
        state = store.load(self.home)
        store.commit(self.home, state, "test", {}, now=at(START) + timedelta(days=5, minutes=5))
        with open(store.history_paths(self.home)[-1], "rb") as handle:
            newest = json.loads(handle.read().splitlines()[-1].decode("utf-8"))
        self.assertIsInstance(newest["patch"], dict)
        self.assertEqual(self.check(), {"events": 7, "unreadable_lines": 0, "missing": 0, "holes": 0})

    def test_an_event_without_its_patch_before_a_whole_state_event_is_missing_but_no_longer_a_hole(self):
        self.drop_patch(self.files[2])
        state = store.load(self.home)
        state["_history_behind"] = True         # as a save after a recovery records the whole state
        store.commit(self.home, state, "test", {}, now=at(START) + timedelta(days=6))
        self.assertEqual(self.check(), {"events": 6, "unreadable_lines": 0, "missing": 1, "holes": 0})
        self.assertEqual(store.history_holes(self.home), [])

    def test_the_number_of_an_event_without_its_patch_stays_taken(self):
        lost = self.drop_patch(self.files[-1])
        _state, saved = self.commit_row((at(START) + timedelta(days=5, minutes=5)).isoformat(), attempts=6)
        self.assertEqual(saved["seq"], lost + 1)
        self.assertEqual(store.repeated_seqs(self.home), [])

    def test_the_rebuild_counts_an_event_without_its_patch_as_missing_and_folds_nothing_for_it(self):
        lost = self.drop_patch(self.files[-1])
        rebuilt = store.rebuild(self.home)
        self.assertEqual(rebuilt["_log_missing"], 1)
        self.assertEqual(rebuilt["concepts"]["alg_001"]["attempts"], 4, "the change before it")
        self.assertEqual(rebuilt["seq"], lost, "its number is taken: the next save goes after it")
        self.drop_patch(self.files[2])
        self.assertEqual(store.rebuild(self.home)["_log_missing"], 2)

    def test_a_whole_state_event_without_its_patch_is_no_starting_point(self):
        # Before, the event emptied the state being rebuilt and put nothing in its place.
        self.drop_patch(self.files[0])          # "init", the home's only whole-state event
        rebuilt = store.rebuild(self.home)
        self.assertEqual((rebuilt["_log_missing"], rebuilt.get("_log_headless")), (1, True))
        self.assertEqual(self.check(), {"events": 5, "unreadable_lines": 0, "missing": 1, "holes": 1})

    def test_a_record_whose_only_copy_is_such_a_history_opens_and_says_what_is_lost(self):
        lost = self.drop_patch(self.files[-1])
        for name in ("state.json", "state.json.bak"):
            os.remove(self.path(name))
        shutil.rmtree(self.path("backups"))
        loaded = store.load(self.home)
        self.assertEqual((loaded["_recovered_from"], loaded["_log_missing"], loaded["seq"]), ("history", 1, lost))
        self.assertIs(loaded["_history_behind"], True, "the next save records the whole state")
        self.assertEqual(loaded["concepts"]["alg_001"]["attempts"], 4)
        store.commit(self.home, loaded, "test", {}, now=at(START) + timedelta(days=6))
        self.assertEqual(store.history_holes(self.home), [])


class FilesThatUsedToStopEveryLoad(StoreCase):
    """C406: one odd entry in the folder made every command fail with an internal error."""

    def setUp(self):
        super().setUp()
        self.init()
        self.commit_row("2026-12-21T15:00:00Z", attempts=1)
        self.commit_row("2026-12-22T15:00:00Z", attempts=2)

    @unittest.skipUnless(hasattr(os, "symlink"), "needs symbolic links")
    def test_a_link_to_nowhere_in_the_history_folder(self):
        # What an editor leaves beside a file with unsaved changes: its time cannot be read.
        for name in (".#2026-12-22.jsonl", "2026-12-21.jsonl.jsonl"):
            try:
                os.symlink("someone@somewhere.1234", self.path("history", "2026-12", name))
            except OSError:
                self.skipTest("this folder does not take symbolic links")
        state = store.load(self.home)
        self.assertEqual((state["seq"], state["concepts"]["alg_001"]["attempts"]), (2, 2))
        self.assertNotIn("_recovered_from", state)
        self.assertEqual(store.check_history(self.home, 2)["events"], 3)

    def test_a_state_file_nested_too_deeply_to_read_is_a_damaged_file(self):
        with open(self.path("state.json"), "wb") as handle:
            handle.write(b"[" * 100000)
        state = store.load(self.home)
        self.assertEqual((state["_recovered_from"], state["seq"]), ("state.json.bak", 2))

    def test_a_history_line_nested_too_deeply_to_read_is_a_damaged_line(self):
        with open(store.history_paths(self.home)[-1], "ab") as handle:
            handle.write(b"[" * 100000 + b"\n")
        self.assertEqual(store.load(self.home)["seq"], 2)
        self.assertEqual(store.check_history(self.home, 2),
                         {"events": 3, "unreadable_lines": 1, "missing": 0, "holes": 0})


class TailScan(StoreCase):
    """load() must not miss events written to an older day's file."""

    def setUp(self):
        super().setUp()
        self.init()
        for day in range(1, 6):
            self.commit_row((at(START) + timedelta(days=day)).isoformat(), attempts=day)
        self.files = store._history_files(self.home)

    def crash_into(self, target):
        """One more save whose history line ends up in `target` and whose snapshot write was lost."""
        with open(self.path("state.json"), "rb") as handle:
            before = handle.read()
        after, _ = self.commit_row((at(START) + timedelta(days=5, minutes=5)).isoformat(), "alg_009", attempts=1)
        newest = self.files[-1]
        with open(newest, "rb") as handle:
            lines = handle.read().splitlines(True)
        with open(newest, "wb") as handle:
            handle.writelines(lines[:-1])
        with open(target, "ab") as handle:
            handle.write(lines[-1])
        with open(self.path("state.json"), "wb") as handle:
            handle.write(before)
        return after

    def stamp(self, paths, offset=0):
        """Give files a fixed modification time (no real clock), `offset` seconds after FILE_TIME."""
        for path in paths:
            os.utime(path, (FILE_TIME + offset, FILE_TIME + offset))

    def test_an_event_in_an_older_file_changed_after_the_snapshot_is_replayed(self):
        after = self.crash_into(self.files[0])          # the init day's file, five files back
        self.stamp(self.files + [self.path("state.json")])
        self.stamp([self.files[0]], 60)
        healed = store.load(self.home)
        self.assertEqual(healed["_recovered_from"], "history-tail")
        self.assertEqual(saved_part(healed), saved_part(after))

    def test_an_event_in_one_of_the_newest_files_is_replayed_whatever_the_times(self):
        after = self.crash_into(self.files[-3])
        self.stamp(self.files + [self.path("state.json")])
        healed = store.load(self.home)
        self.assertEqual(saved_part(healed), saved_part(after))

    def test_old_files_untouched_since_the_snapshot_are_not_read(self):
        self.stamp(self.files)
        self.stamp([self.path("state.json")], 60)
        with mock.patch("ettalib.store._events_in", wraps=store._events_in) as read:
            store.load(self.home)
        self.assertEqual(sorted(call[0][0] for call in read.call_args_list),
                         sorted(self.files[-store.TAIL_SCAN_DAY_FILES:]))


class Removed(StoreCase):
    def test_clearing_the_pending_quiz_is_reported(self):
        self.init()
        state = store.load(self.home)
        store.write_pending(self.home, {"quiz_id": "q-1"})
        self.assertEqual(store.clear_pending(self.home, state), ["pending/quiz.json"])
        self.assertEqual(store.clear_pending(self.home, state), [], "nothing left to delete")
        self.assertFalse(os.path.exists(self.path("pending", "quiz.json")))
        result = store.commit(self.home, state, "quiz_discard", {}, now=at("2026-12-20T15:01:00Z"))
        self.assertEqual(result["removed"], ["pending/quiz.json"])
        self.assertNotIn("_removed", state)
        again = store.commit(self.home, state, "test", {}, now=at("2026-12-20T15:02:00Z"))
        self.assertEqual(again["removed"], [], "reported once")
        self.assertEqual(store.clear_pending(self.home), [], "works without a state too")

    def test_a_file_written_again_after_it_was_removed_is_only_dirty(self):
        self.init()
        state = store.load(self.home)
        store.write_text(self.home, "charts/plot.svg", "<svg/>")
        self.assertEqual(store.remove_file(self.home, "charts/plot.svg", state), ["charts/plot.svg"])
        self.assertEqual(store.remove_file(self.home, "./charts/plot.svg"), [])
        state["_removed"].append("state.json")      # as if a caller noted a file the commit then wrote
        result = store.commit(self.home, state, "test", {}, now=at("2026-12-20T15:01:00Z"))
        self.assertEqual(result["removed"], ["charts/plot.svg"])

    def test_remove_file_keeps_to_learner_files(self):
        self.init()
        for bad in ("state.json", "etta.json", "history/2026-12/2026-12-20.jsonl", "pending/quiz.json",
                    "archive/history.jsonl", "../x", "/etc/hosts"):
            with self.assertRaises(EttaError) as caught:
                store.remove_file(self.home, bad)
            self.assertEqual(caught.exception.code, "E_BAD_PATH", bad)
        self.assertTrue(os.path.exists(self.path("state.json")))

    def test_a_deletion_that_fails_is_an_error(self):
        self.init()
        store.write_text(self.home, "charts/plot.svg", "<svg/>")
        with mock.patch("ettalib.store.os.remove", side_effect=PermissionError("read-only")):
            with self.assertRaises(EttaError) as caught:
                store.remove_file(self.home, "charts/plot.svg")
        self.assertEqual(caught.exception.code, "E_WRITE_FAILED")
        self.assertTrue(caught.exception.fix)


class IterEvents(StoreCase):
    def setUp(self):
        super().setUp()
        self.init()
        stamps = ["2026-12-20T15:01:00Z", "2026-12-31T15:00:00Z", "2027-01-02T15:00:00Z", "2027-02-01T15:00:00Z"]
        for n, stamp in enumerate(stamps, 1):
            self.commit_row(stamp, "alg_%03d" % n, attempts=1, mastery=0.5 + n / 10.0)

    def test_every_event_oldest_first(self):
        events = list(store.iter_events(self.home))
        self.assertEqual([e["seq"] for e in events], [0, 1, 2, 3, 4])
        self.assertEqual([e["type"] for e in events], ["init"] + ["test"] * 4)
        self.assertEqual(events[3]["patch"]["concepts"]["alg_003"]["mastery"], 0.8)
        self.assertGreater(len(os.listdir(self.path("history"))), 1)

    def test_it_reads_one_file_at_a_time(self):
        walk = store.iter_events(self.home)
        with mock.patch("ettalib.store._events_in", wraps=store._events_in) as read:
            first = next(walk)
            opened = read.call_count
        self.assertEqual(first["seq"], 0)
        self.assertEqual(opened, 1, "the first day file, and nothing else")     # C165: no archive is looked for

    def test_a_torn_last_line_and_a_repeated_line_are_skipped(self):
        newest = store._history_files(self.home)[-1]
        with open(newest, "rb") as handle:
            line = handle.read().splitlines(True)[-1]
        with open(newest, "ab") as handle:
            handle.write(line)                                  # written twice (a sync glitch)
            handle.write(b'{"seq": 5, "at": "2027-02-01T15:01:00Z", "pat')
        self.assertEqual([e["seq"] for e in store.iter_events(self.home)], [0, 1, 2, 3, 4])

    def test_since_a_date_or_a_seq(self):
        self.assertEqual([e["seq"] for e in store.iter_events(self.home, since="2027-01-01")], [3, 4])
        self.assertEqual([e["seq"] for e in store.iter_events(self.home, since=at(START).date()
                                                              + timedelta(days=11))], [2, 3, 4])
        self.assertEqual([e["seq"] for e in store.iter_events(self.home, since=2)], [3, 4])
        for bad in ("yesterday", True, 2.5):
            with self.assertRaises(ValueError):
                list(store.iter_events(self.home, since=bad))

    def test_nothing_to_read(self):
        self.assertEqual(list(store.iter_events(os.path.join(self.tmp, "nowhere"))), [])

    def test_a_file_in_the_archive_folder_is_not_read_as_history(self):
        # C165: until 1.15 the import of a one-file JSON export kept the history it brought
        # in archive/history.jsonl, and iter_events read those events first and left out this
        # folder's own "init". Nothing writes that file now, and one found there (written
        # here by hand, as an earlier engine wrote it) is not read: the history is the
        # folder's own, from its first event.
        carried = [{"seq": 1, "at": "2026-10-01T10:00:00Z", "date": "2026-10-01", "type": "quiz_record",
                    "compact": True, "patch": {"concepts": {"alg_001": {"attempts": 1, "mastery": 0.9}}}},
                   {"seq": 2, "at": "2026-11-01T10:00:00Z", "date": "2026-11-01", "type": "quiz_record",
                    "compact": True, "patch": {"concepts": {"alg_002": {"attempts": 1, "mastery": 0.8}}}}]
        self.assertFalse(hasattr(store, "write_archive"))
        os.makedirs(self.path("archive"))
        with open(self.path("archive", "history.jsonl"), "w", encoding="utf-8") as handle:
            handle.write("".join(json.dumps(event) + "\n" for event in carried))
        events = list(store.iter_events(self.home))
        self.assertEqual([(e["type"], e["seq"]) for e in events],
                         [("init", 0), ("test", 1), ("test", 2), ("test", 3), ("test", 4)])
        self.assertEqual([e["date"] for e in store.iter_events(self.home, since="2026-10-15")][:2],
                         ["2026-12-20", "2026-12-20"])
        self.assertEqual([e["seq"] for e in store.iter_events(self.home, since=3)], [4])
        self.assertEqual(saved_part(store.rebuild(self.home)), saved_part(store.load(self.home)))


class WhatMakesAKeptMistakeOneEntry(unittest.TestCase):
    """C432: the two rules merge_mistakes counts by are public, so that quizflow, which takes a
    quiz's mistakes off a row again, asks store instead of keeping a copy of each."""

    def test_two_mistakes_with_one_pattern_are_one_entry_however_it_is_written(self):
        key = store.mistake_key({"pattern": "sign_error", "q": "2 + 2", "date": "2026-12-20"})
        for written in ("sign error", "Sign_Error", "  SIGN   error ", "sign__error"):
            with self.subTest(written=written):
                self.assertEqual(store.mistake_key({"pattern": written, "q": "another", "date": "2026-12-21"}), key)
        self.assertNotEqual(store.mistake_key({"pattern": "unit error"}), key)

    def test_a_mistake_without_a_pattern_is_only_the_same_as_itself(self):
        one = {"q": "2 + 2", "date": "2026-12-20"}
        self.assertEqual(store.mistake_key(dict(one, a="5")), store.mistake_key(dict(one, pattern="  ")))
        self.assertNotEqual(store.mistake_key(one), store.mistake_key(dict(one, date="2026-12-21")))
        self.assertNotEqual(store.mistake_key(one), store.mistake_key(dict(one, q="3 + 3")))
        self.assertNotEqual(store.mistake_key(one), store.mistake_key(dict(one, pattern="2 + 2")))

    def test_a_mistake_was_seen_once_unless_it_counts_more(self):
        for count, seen in ((None, 1), (1, 1), (4, 4), (0, 1), (-2, 1), (True, 1), ("3", 1), (2.0, 1)):
            with self.subTest(count=count):
                mistake = {"pattern": "sign error"} if count is None else {"pattern": "sign error", "count": count}
                self.assertEqual(store.mistake_count(mistake), seen)

    def test_merge_mistakes_counts_by_these_two(self):
        merged = store.merge_mistakes([{"pattern": "Sign_Error", "q": "new", "date": "2026-12-21"}],
                                      [{"pattern": "sign error", "q": "old", "date": "2026-12-20", "count": 3},
                                       {"q": "old", "date": "2026-12-20"}])
        self.assertEqual([(store.mistake_key(mistake), store.mistake_count(mistake)) for mistake in merged],
                         [(("pattern", "sign error"), 4), (("question", "old", "2026-12-20"), 1)])

    def test_the_later_sighting_stays_the_example_whichever_is_merged_in(self):
        # An old quiz's mistake relabeled into a newer pattern gave the entry the older date, and with it a
        # habit still seen counted as settled.
        older = {"pattern": "sign error", "q": "old", "date": "2026-12-01",
                 "source": {"quiz": "q-1", "q": "q1"}}
        newer = {"pattern": "sign error", "q": "new", "date": "2026-12-20", "note": "drops the minus",
                 "source": {"quiz": "q-2", "q": "q4"}}
        merged = dict(newer, count=2, also=[older["source"]])
        self.assertEqual(store.merge_mistakes([older], [newer]), [merged])
        self.assertEqual(store.merge_mistakes([newer], [older]), [merged])

    def test_quizflow_keeps_no_copy_of_either(self):
        for name in ("_mistake_key", "_times_seen"):
            self.assertFalse(hasattr(quizflow, name), name)


if __name__ == "__main__":
    unittest.main()
