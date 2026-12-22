"""Tests for the stand-in artifact store (tests/sync_fake_store.py).

The shared-record tests trust this stand-in to behave as the real store does (section 11.1 of
docs/design/SYNC.md), so each behavior it promises is checked here on its own.
"""

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import _paths

import sync_fake_store as fake
from sync_fake_store import FakeStore, ReplyLost, SittingStopped, StoreRefused

HERE = os.path.dirname(os.path.abspath(__file__))
SLUG = fake.DEFAULT_SLUG
REC = "etta/abcdefghij"
HEAD = REC + "/p/head"
TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{0,5}[1-9])?Z$")


def blob_of(size, **fields):
    """A document of exactly `size` bytes as the store measures it."""
    data = dict(fields, blob="")
    data["blob"] = "x" * (size - fake.document_bytes(data))
    return data


class StoreCase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-fake-store-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = self.make_store()

    def make_store(self, **options):
        store = FakeStore(**options)
        self.addCleanup(store.close)
        return store

    def file(self, data, name=None):
        """A file holding one document, as the engine writes it before a save."""
        self.count = getattr(self, "count", 0) + 1
        path = os.path.join(self.tmp, name or "doc-%04d.json" % self.count)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        return path

    def write(self, documents, key=None, surface=None):
        """db_write_files with [(path, data, expected version or None)]."""
        files = []
        for path, data, expect in documents:
            entry = {"op": "set", "path": path, "file_path": self.file(data)}
            if expect is not None:
                entry["ifVersion"] = expect
            files.append(entry)
        return (surface or self.store).db_write_files(SLUG, files, idempotencyKey=key)

    def refused(self, kind, function, *args, **kwargs):
        with self.assertRaises(StoreRefused) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.kind, kind, caught.exception.message)
        if kind not in (fake.REFUSED_INVALID, fake.REFUSED_NO_ARTIFACT, fake.REFUSED_NO_DATABASE):
            self.assertIn("Nothing was written", caught.exception.message)
        return caught.exception

    @staticmethod
    def lines(path):
        with open(path, "rb") as handle:
            raw = handle.read()
        return [json.loads(line) for line in raw.decode("utf-8-sig").splitlines() if line.strip()]


class VersionsAndWrites(StoreCase):

    def test_versions_start_at_one_and_rise_by_one(self):
        reply = self.write([(HEAD, {"gen": 1}, None)])
        self.assertEqual(fake.version_of(reply, HEAD), 1)
        for expected in (2, 3, 4):
            reply = self.write([(HEAD, {"gen": expected}, expected - 1)])
            self.assertEqual(fake.version_of(reply, HEAD), expected)
        self.assertEqual(self.store.document(HEAD)["version"], 4)
        self.assertEqual(self.store.document(HEAD)["data"], {"gen": 4})

    def test_a_write_without_a_version_is_refused_on_an_existing_document(self):
        self.write([(HEAD, {"gen": 1}, None)])
        refusal = self.refused(fake.REFUSED_CONFLICT, self.write, [(HEAD, {"gen": 2}, None)])
        self.assertTrue(refusal.first_line.startswith("version_mismatch"))
        self.assertEqual(self.store.document(HEAD), {"version": 1, "updatedAt": self.store.document(HEAD)["updatedAt"],
                                                     "data": {"gen": 1}})

    def test_leaving_the_version_out_is_a_create_only_write(self):
        phone, computer = self.store.surface("phone"), self.store.default
        self.write([(REC, {"name": "Ada"}, None)], surface=computer)
        self.refused(fake.REFUSED_CONFLICT, self.write, [(REC, {"name": "Ada again"}, None)], surface=phone)
        self.assertEqual(self.store.document(REC)["data"], {"name": "Ada"})

    def test_a_wrong_expected_version_is_refused(self):
        self.write([(HEAD, {"gen": 1}, None)])
        self.write([(HEAD, {"gen": 2}, 1)])
        refusal = self.refused(fake.REFUSED_CONFLICT, self.write, [(HEAD, {"gen": 3}, 1)])
        self.assertIn("is at version 2", refusal.message)
        self.refused(fake.REFUSED_CONFLICT, self.write, [(REC + "/p/s000000001", {"i": 1}, 3)])
        self.assertIsNone(self.store.document(REC + "/p/s000000001"))

    def test_a_call_is_refused_whole(self):
        self.write([(HEAD, {"gen": 1}, None)])
        before = self.store.documents()
        self.refused(fake.REFUSED_CONFLICT, self.write, [
            (REC + "/p/s000000001", {"i": 1}, None),          # a new slot: fine on its own
            (HEAD, {"gen": 2}, 5),                            # a stale head: refused
        ])
        self.assertEqual(self.store.documents(), before)
        self.assertEqual(self.store.calls(outcome="refused")[-1]["paths"], [REC + "/p/s000000001", HEAD])

    def test_a_store_without_a_create_only_form_overwrites(self):
        store = self.make_store(create_only_without_version=False)
        self.write([(HEAD, {"gen": 1}, None)], surface=store.default)
        reply = self.write([(HEAD, {"gen": 2}, None)], surface=store.default)
        self.assertEqual(fake.version_of(reply, HEAD), 2)
        self.assertEqual(store.document(HEAD)["data"], {"gen": 2})

    def test_a_store_whose_versions_rise_by_more_than_one(self):
        store = self.make_store(version_step=3)
        self.write([(HEAD, {"gen": 1}, None)], surface=store.default)
        reply = self.write([(HEAD, {"gen": 2}, 1)], surface=store.default)
        self.assertEqual(fake.version_of(reply, HEAD), 4)

    def test_a_surface_whose_calls_are_not_whole_stops_at_the_first_refusal(self):
        loose = self.store.surface("loose", whole_call=False)
        self.write([(HEAD, {"gen": 1}, None)])
        refusal = self.refused(fake.REFUSED_CONFLICT, self.write, [
            (REC + "/p/s000000001", {"i": 1}, None), (HEAD, {"gen": 2}, 7), (REC + "/p/s000000002", {"i": 2}, None),
        ], surface=loose)
        self.assertEqual([item["path"] for item in refusal.written], [REC + "/p/s000000001"])
        self.assertIsNotNone(self.store.document(REC + "/p/s000000001"))
        self.assertIsNone(self.store.document(REC + "/p/s000000002"))

    def test_merge_update_and_delete(self):
        path = "notes/one"
        self.store.db_write(SLUG, [{"op": "merge", "path": path, "data": {"a": 1, "m": {"x": 1}}}])
        self.store.db_write(SLUG, [{"op": "update", "path": path, "ifVersion": 1,
                                    "data": {"m": {"y": 2}, "a": {"__delete__": True}}}])
        self.assertEqual(self.store.document(path), {"version": 2, "updatedAt": self.store.document(path)["updatedAt"],
                                                     "data": {"m": {"x": 1, "y": 2}}})
        self.refused(fake.REFUSED_CONFLICT, self.store.db_write, SLUG, [{"op": "update", "path": "notes/two",
                                                                        "data": {"a": 1}}])
        self.refused(fake.REFUSED_CONFLICT, self.store.db_write, SLUG, [{"op": "delete", "path": path}])
        self.store.db_write(SLUG, [{"op": "delete", "path": path, "ifVersion": 2}])
        self.assertIsNone(self.store.document(path))
        self.refused(fake.REFUSED_INVALID, self.store.db_write, SLUG, [{"op": "set", "path": path,
                                                                       "data": {"a": {"__delete__": True}}}])

    def test_the_files_a_write_names(self):
        good = self.file({"gen": 1})
        self.refused(fake.REFUSED_INVALID, self.store.db_write_files, SLUG,
                     [{"op": "set", "path": HEAD, "file_path": os.path.relpath(good)}])
        self.refused(fake.REFUSED_MISSING_FILE, self.store.db_write_files, SLUG,
                     [{"op": "set", "path": HEAD, "file_path": good + ".gone"}])
        listed = os.path.join(self.tmp, "list.json")
        with open(listed, "w") as handle:
            handle.write("[1, 2]")
        self.refused(fake.REFUSED_INVALID, self.store.db_write_files, SLUG,
                     [{"op": "set", "path": HEAD, "file_path": listed}])
        fussy = self.store.surface("fussy", refuse_tmp_files=True)
        under_tmp = tempfile.mkdtemp(dir="/tmp")
        self.addCleanup(shutil.rmtree, under_tmp, True)
        shutil.copy(good, under_tmp)
        self.refused(fake.REFUSED_INVALID, fussy.db_write_files, SLUG,
                     [{"op": "set", "path": HEAD, "file_path": os.path.join(under_tmp, os.path.basename(good))}])
        self.assertEqual(self.store.documents(), {})

    def test_paths_must_name_documents_and_collections(self):
        self.refused(fake.REFUSED_INVALID, self.write, [("etta", {"a": 1}, None)])
        self.refused(fake.REFUSED_INVALID, self.write, [("etta/x/p", {"a": 1}, None)])
        self.refused(fake.REFUSED_INVALID, self.store.db_list, SLUG, REC)
        self.refused(fake.REFUSED_INVALID, self.store.db_get, SLUG, REC + "/p")


class Limits(StoreCase):

    def test_the_real_limits_are_the_defaults(self):
        self.assertEqual((fake.DOCUMENT_BYTES, fake.CALL_DOCUMENTS, fake.CALL_BYTES, fake.STORE_BYTES,
                          fake.STORE_DOCUMENTS, fake.IN_VALUES), (262144, 50, 960 * 1024, 100000000, 25000, 30))
        self.assertEqual(self.store.db_usage(SLUG), {"documents": 0, "bytes": 0, "documents_limit": 25000,
                                                     "bytes_limit": 100000000})

    def test_a_document_over_256_kib_is_refused(self):
        self.write([(REC + "/p/s000000001", blob_of(262144), None)])
        refusal = self.refused(fake.REFUSED_TOO_LARGE, self.write, [(REC + "/p/s000000002", blob_of(262145), None)])
        self.assertIn("262,145 bytes", refusal.message)

    def test_a_file_over_1_mib_is_refused_even_when_its_document_is_small(self):
        path = os.path.join(self.tmp, "padded.json")
        with open(path, "w") as handle:
            handle.write('{"a": 1}' + " " * (1024 * 1024))
        self.refused(fake.REFUSED_TOO_LARGE, self.store.db_write_files, SLUG,
                     [{"op": "set", "path": HEAD, "file_path": path}])

    def test_fifty_documents_a_call(self):
        self.write([("c/d%02d" % n, {"n": n}, None) for n in range(50)])
        self.refused(fake.REFUSED_TOO_MANY, self.write, [("e/d%02d" % n, {"n": n}, None) for n in range(51)])
        self.assertEqual(len(self.store.documents("e/")), 0)

    def test_960_kib_of_documents_a_call(self):
        self.write([("c/d%d" % n, blob_of(250000), None) for n in range(3)])
        refusal = self.refused(fake.REFUSED_TOO_LARGE, self.write, [("e/d%d" % n, blob_of(250000), None)
                                                                   for n in range(4)])
        self.assertIn("1,000,000 bytes of documents, over 983,040", refusal.message)

    def test_a_surface_can_have_a_smaller_limit_for_each_call(self):
        small = self.store.surface("phone", call_documents=3, call_bytes=300000)
        refusal = self.refused(fake.REFUSED_TOO_MANY, self.write, [("c/d%d" % n, {"n": n}, None) for n in range(4)],
                               surface=small)
        self.assertIn("over 3 a call", refusal.message)
        self.refused(fake.REFUSED_TOO_LARGE, self.write, [("c/d%d" % n, blob_of(160000), None) for n in range(2)],
                     surface=small)
        self.write([("c/d%d" % n, {"n": n}, None) for n in range(3)], surface=small)
        self.write([("c/e%d" % n, {"n": n}, None) for n in range(4)])         # the computer's limit is the real one

    def test_the_store_holds_at_most_25000_documents(self):
        self.store.put_documents(dict(("c/d%05d" % n, {"n": n}) for n in range(24999)))
        self.write([("c/last", {"n": 1}, None)])
        self.refused(fake.REFUSED_QUOTA, self.write, [("c/one-too-many", {"n": 1}, None)])
        self.write([("c/last", {"n": 2}, 1)])                                 # rewriting a document still works

    def test_the_store_holds_a_limited_number_of_bytes(self):
        store = self.make_store(store_bytes=600000)
        self.write([("c/a", blob_of(250000), None), ("c/b", blob_of(250000), None)], surface=store.default)
        refusal = self.refused(fake.REFUSED_QUOTA, self.write, [("c/c", blob_of(200000), None)], surface=store.default)
        self.assertTrue(refusal.first_line.startswith("quota_exceeded"))
        self.write([("c/a", blob_of(100000), 1)], surface=store.default)       # shrinking is allowed
        self.write([("c/c", blob_of(200000), None)], surface=store.default)

    def test_a_rate_limit_when_switched_on(self):
        store = self.make_store(rate_files=5)
        self.write([("c/d%d" % n, {"n": n}, None) for n in range(3)], surface=store.default)
        self.refused(fake.REFUSED_RATE, self.write, [("c/e%d" % n, {"n": n}, None) for n in range(3)],
                     surface=store.default)
        store.advance(fake.RATE_WINDOW_SECONDS + 1)
        self.write([("c/e%d" % n, {"n": n}, None) for n in range(3)], surface=store.default)


class RetryKeys(StoreCase):
    KEY = "etta_" + "0123456789abcdef" * 2 + "01234567"

    def test_a_resend_gets_the_first_result_even_when_its_content_differs(self):
        first = self.write([(HEAD, {"gen": 1}, None)], key=self.KEY)
        again = self.write([(HEAD, {"gen": 99}, None), (REC + "/p/s000000001", {"i": 1}, None)], key=self.KEY)
        self.assertEqual(again, first)
        self.assertEqual(self.store.document(HEAD), {"version": 1, "updatedAt": first["written"][0]["updatedAt"],
                                                     "data": {"gen": 1}})
        self.assertIsNone(self.store.document(REC + "/p/s000000001"))
        self.assertEqual(self.store.calls()[-1]["outcome"], "repeated")

    def test_a_lost_reply_then_a_resend_under_the_same_key(self):
        self.store.default.lose_reply()
        with self.assertRaises(ReplyLost) as caught:
            self.write([(HEAD, {"gen": 1}, None)], key=self.KEY)
        self.assertTrue(caught.exception.applied)
        self.assertEqual(self.store.document(HEAD)["version"], 1)
        reply = self.write([(HEAD, {"gen": 1}, None)], key=self.KEY)
        self.assertEqual(fake.version_of(reply, HEAD), 1)
        self.assertEqual(self.store.document(HEAD)["version"], 1)

    def test_a_call_that_never_arrived_is_made_by_the_resend(self):
        self.store.default.lose_reply(applied=False)
        with self.assertRaises(ReplyLost) as caught:
            self.write([(HEAD, {"gen": 1}, None)], key=self.KEY)
        self.assertFalse(caught.exception.applied)
        self.assertIsNone(self.store.document(HEAD))
        self.write([(HEAD, {"gen": 1}, None)], key=self.KEY)
        self.assertEqual(self.store.document(HEAD)["version"], 1)

    def test_a_refusal_is_not_remembered_under_its_key_by_default(self):
        self.store.put_document(HEAD, {"gen": 0})
        self.refused(fake.REFUSED_CONFLICT, self.write, [(HEAD, {"gen": 1}, None)], key=self.KEY)
        self.store.remove_document(HEAD)
        self.write([(HEAD, {"gen": 1}, None)], key=self.KEY)
        self.assertEqual(self.store.document(HEAD)["data"], {"gen": 1})

    def test_a_store_that_remembers_refusals_under_their_keys(self):
        store = self.make_store(remember_refusals=True)
        store.put_document(HEAD, {"gen": 0})
        first = self.refused(fake.REFUSED_CONFLICT, self.write, [(HEAD, {"gen": 1}, None)], key=self.KEY,
                             surface=store.default)
        store.remove_document(HEAD)
        second = self.refused(fake.REFUSED_CONFLICT, self.write, [(HEAD, {"gen": 1}, None)], key=self.KEY,
                              surface=store.default)
        self.assertEqual(second.message, first.message)
        self.assertIsNone(store.document(HEAD))

    def test_a_key_that_has_expired_is_a_new_call(self):
        store = self.make_store(retry_key_seconds=3600)
        self.write([(HEAD, {"gen": 1}, None)], key=self.KEY, surface=store.default)
        store.advance(3599)
        self.write([(HEAD, {"gen": 1}, None)], key=self.KEY, surface=store.default)
        store.advance(2)
        self.refused(fake.REFUSED_CONFLICT, self.write, [(HEAD, {"gen": 1}, None)], key=self.KEY,
                     surface=store.default)

    def test_a_surface_without_retry_keys_ignores_them(self):
        chat = self.store.surface("chat", retry_keys=False)
        chat.lose_reply()
        with self.assertRaises(ReplyLost):
            self.write([(HEAD, {"gen": 1}, None)], key=self.KEY, surface=chat)
        self.refused(fake.REFUSED_CONFLICT, self.write, [(HEAD, {"gen": 1}, None)], key=self.KEY, surface=chat)
        self.assertEqual(self.store.calls(surface="chat")[-1]["ignored_retry_key"], self.KEY)
        self.assertIsNone(self.store.calls(surface="chat")[-1]["retry_key"])

    def test_a_malformed_key_is_refused(self):
        self.refused(fake.REFUSED_INVALID, self.write, [(HEAD, {"gen": 1}, None)], key="short")
        self.refused(fake.REFUSED_INVALID, self.write, [(HEAD, {"gen": 1}, None)], key="etta " + "a" * 20)


class Queries(StoreCase):

    def setUp(self):
        StoreCase.setUp(self)
        self.write([(REC, {"rec": "abcdefghij", "name": "Ada"}, None)])
        self.write([(REC + "/p/s%09d" % n, {"pid": "core_%d" % n, "gen": n, "key": "core" if n % 2 else "log",
                                            "tags": ["a", "b%d" % n]}, None) for n in range(40)])

    def query(self, where, **options):
        reply = self.store.db_query(SLUG, REC + "/p", where=where, limit=1000, **options)
        return sorted(item["data"]["gen"] for item in reply["documents"])

    def test_equal_greater_than_and_in(self):
        self.assertEqual(self.query([{"field": "pid", "op": "==", "value": "core_7"}]), [7])
        self.assertEqual(self.query([{"field": "gen", "op": ">", "value": 36}]), [37, 38, 39])
        self.assertEqual(self.query([{"field": "pid", "op": "in", "value": ["core_1", "core_30", "none"]}]), [1, 30])
        self.assertEqual(self.query({"key": "log", "gen": 4}), [4])
        self.assertEqual(self.query([{"field": "gen", "op": "gte", "value": 38}, {"field": "key", "op": "eq",
                                                                                 "value": "core"}]), [39])
        self.assertEqual(self.query([{"field": "tags", "op": "array-contains", "value": "b3"}]), [3])
        self.assertEqual(self.query([{"field": "gen", "op": ">", "value": "3"}]), [])     # text is not a number
        self.assertEqual(self.query([{"field": "missing", "op": "!=", "value": 1}]), [])

    def test_in_takes_at_most_30_values(self):
        values = ["core_%d" % n for n in range(30)]
        self.assertEqual(len(self.query([{"field": "pid", "op": "in", "value": values}])), 30)
        refusal = self.refused(fake.REFUSED_INVALID, self.query, [{"field": "pid", "op": "in",
                                                                   "value": values + ["core_30"]}])
        self.assertIn("at most 30 values", refusal.message)

    def test_a_sorted_query_is_one_page_without_a_cursor(self):
        reply = self.store.db_query(SLUG, REC + "/p", orderBy="-gen", limit=5)
        self.assertEqual([item["data"]["gen"] for item in reply["documents"]], [39, 38, 37, 36, 35])
        self.assertEqual(reply["nextCursor"], "")
        reply = self.store.db_query(SLUG, REC + "/p", orderBy={"field": "gen", "direction": "asc"}, limit=2)
        self.assertEqual([item["data"]["gen"] for item in reply["documents"]], [0, 1])
        page = self.store.db_query(SLUG, REC + "/p", limit=2)
        self.refused(fake.REFUSED_INVALID, self.store.db_query, SLUG, REC + "/p", orderBy="gen",
                     cursor=page["nextCursor"])

    def test_listing_a_collection_shows_only_the_documents_directly_in_it(self):
        reply = self.store.db_list(SLUG, "etta")
        self.assertEqual([item["id"] for item in reply["documents"]], ["abcdefghij"])
        self.assertEqual(self.store.db_list(SLUG, REC + "/p", limit=1000)["count"], 40)


class Pages(StoreCase):

    def test_a_page_closes_once_it_holds_about_2_5_mb(self):
        for start in range(0, 25, 3):
            self.write([("big/d%02d" % n, blob_of(240000, n=n), None) for n in range(start, min(start + 3, 25))])
        sizes, seen, cursor = [], [], None
        while True:
            reply = self.store.db_list(SLUG, "big", cursor=cursor, limit=1000, as_file=True)
            lines = self.lines(reply["file"])
            sizes.append(len(lines))
            seen += [line["data"]["n"] for line in lines]
            self.assertLess(os.path.getsize(reply["file"]), 2700000)
            cursor = reply["nextCursor"]
            if not cursor:
                break
        self.assertEqual(sizes, [11, 11, 3])
        self.assertEqual(seen, list(range(25)))

    def test_the_limit_caps_a_page(self):
        self.write([("c/d%d" % n, {"n": n}, None) for n in range(5)])
        reply = self.store.db_list(SLUG, "c", limit=2)
        self.assertEqual((reply["count"], [item["id"] for item in reply["documents"]]), (2, ["d0", "d1"]))
        self.assertTrue(reply["nextCursor"])
        self.assertEqual(self.store.db_list(SLUG, "c")["count"], 5)        # the default limit is 100
        self.refused(fake.REFUSED_INVALID, self.store.db_list, SLUG, "c", limit=1001)

    def test_a_cursor_is_not_a_snapshot(self):
        self.write([("c/" + name, {"name": name}, None) for name in ("a", "b", "c", "d", "e")])
        first = self.store.db_list(SLUG, "c", limit=2)
        self.assertEqual([item["id"] for item in first["documents"]], ["a", "b"])
        self.write([("c/a", {"name": "a, rewritten"}, 1), ("c/d", {"name": "d, rewritten"}, 1),
                    ("c/aa", {"name": "aa"}, None), ("c/z", {"name": "z"}, None)])
        rest, cursor = [], first["nextCursor"]
        while cursor:
            reply = self.store.db_list(SLUG, "c", limit=2, cursor=cursor)
            rest += [(item["id"], item["version"]) for item in reply["documents"]]
            cursor = reply["nextCursor"]
        self.assertEqual(rest, [("c", 1), ("d", 2), ("e", 1), ("z", 1)])   # "aa" sorts before the cursor

    def test_a_cursor_belongs_to_its_own_listing(self):
        self.write([("c/d%d" % n, {"n": n}, None) for n in range(3)] + [("f/d%d" % n, {"n": n}, None)
                                                                         for n in range(3)])
        cursor = self.store.db_list(SLUG, "c", limit=1)["nextCursor"]
        self.refused(fake.REFUSED_INVALID, self.store.db_list, SLUG, "f", cursor=cursor)
        self.refused(fake.REFUSED_INVALID, self.store.db_query, SLUG, "c", where={"n": 1}, cursor=cursor)
        self.refused(fake.REFUSED_INVALID, self.store.db_list, SLUG, "c", cursor="not a cursor")


class SavedFiles(StoreCase):

    def test_a_saved_listing_has_one_object_a_line_in_the_order_the_tools_write(self):
        self.write([(REC + "/p/s000000001", {"z": 1, "a": "first"}, None), (HEAD, {"gen": 1}, None)])
        self.write([(HEAD, {"gen": 2}, 1)])
        reply = self.store.db_list(SLUG, REC + "/p", limit=1000, as_file=True)
        self.assertEqual((reply["count"], reply["nextCursor"]), (2, ""))
        with open(reply["file"], "rb") as handle:
            raw = handle.read()
        self.assertTrue(raw.endswith(b"}\n") and b"\r" not in raw and not raw.startswith(b"\xef\xbb\xbf"))
        rows = [json.loads(line, object_pairs_hook=list) for line in raw.decode("utf-8").splitlines()]
        self.assertEqual([[key for key, _ in row] for row in rows], [["notice", "data", "id", "updatedAt", "version"]] * 2)
        items = [dict(row) for row in rows]
        self.assertEqual([(item["id"], item["version"]) for item in items], [("head", 2), ("s000000001", 1)])
        self.assertEqual(items[1]["data"], [("a", "first"), ("z", 1)])         # keys come back sorted
        self.assertEqual(items[0]["notice"], fake.NOTICE)
        for item in items:
            self.assertRegex(item["updatedAt"], TIME)
        self.assertIn(reply["file"], self.store.default.saved_files)
        self.assertTrue(reply["file"].startswith(self.store.default.saved_dir + os.sep))

    def test_a_document_too_large_for_a_listing_comes_back_without_data(self):
        self.write([(REC + "/p/s000000001", {"i": 1}, None), (REC + "/p/s000000002", {"i": 2}, None)])
        self.store.mark_too_large(REC + "/p/s000000002")
        reply = self.store.db_list(SLUG, REC + "/p", as_file=True)
        with open(reply["file"], encoding="utf-8") as handle:
            rows = [json.loads(line, object_pairs_hook=list) for line in handle]
        self.assertEqual([key for key, _ in rows[1]], ["notice", "id", "tooLarge", "updatedAt", "version"])
        self.assertEqual(dict(rows[1])["tooLarge"], True)
        self.assertEqual(self.store.db_get(SLUG, REC + "/p/s000000002")["data"], {"i": 2})   # read on its own, it comes back whole
        store = self.make_store(listing_too_large_bytes=100)
        self.write([("c/small", {"i": 1}, None), ("c/large", blob_of(101), None)], surface=store.default)
        reply = store.db_query(SLUG, "c")
        self.assertEqual([(item["id"], "data" in item, item.get("tooLarge")) for item in reply["documents"]],
                         [("large", False, True), ("small", True, None)])

    def test_a_document_read_alone_is_saved_the_same_way(self):
        self.write([(HEAD, {"gen": 1}, None)])
        reply = self.store.db_get(SLUG, HEAD, as_file=True)
        self.assertEqual((reply["exists"], reply["version"]), (True, 1))
        [item] = self.lines(reply["file"])
        self.assertEqual((item["id"], item["data"], item["version"]), ("head", {"gen": 1}, 1))
        missing = self.store.db_get(SLUG, REC + "/p/nothing", as_file=True)
        self.assertEqual(missing, {"exists": False})

    def test_a_read_that_finds_nothing_saves_no_file(self):
        reply = self.store.db_list(SLUG, REC + "/p", as_file=True)
        self.assertEqual(reply, {"count": 0, "nextCursor": "", "file": None})
        surface = self.store.surface("keeps-empty", save_empty_reads=True)
        reply = surface.db_list(SLUG, REC + "/p", as_file=True)
        self.assertEqual(os.path.getsize(reply["file"]), 0)

    def test_the_other_forms_a_surface_may_save(self):
        self.write([(HEAD, {"gen": 1}, None), (REC + "/p/s000000001", {"i": 1}, None)])
        odd = self.store.surface("odd", saved_style={"bom": True, "crlf": True, "ids": "path", "summary_line": True,
                                                     "notice": False})
        with open(odd.db_list(SLUG, REC + "/p", as_file=True)["file"], "rb") as handle:
            raw = handle.read()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf{\"count\": 2}\r\n"))
        rows = self.lines(odd.saved_files[-1])
        self.assertEqual([row.get("id") for row in rows], [None, HEAD, REC + "/p/s000000001"])
        self.assertNotIn("notice", rows[1])
        single = self.store.surface("single", saved_style={"single_object": True})
        with open(single.db_get(SLUG, HEAD, as_file=True)["file"], encoding="utf-8") as handle:
            text = handle.read()
        self.assertGreater(text.count("\n"), 3)
        self.assertEqual(json.loads(text)["data"], {"gen": 1})
        with self.assertRaises(ValueError):
            self.store.surface("wrong", saved_style={"tabs": True})

    def test_numbers_are_kept_as_doubles(self):
        self.write([("c/n", {"big": 2 ** 53 + 1, "ns": 1797824608278299123, "whole": 3.0, "part": 0.1,
                             "flag": True, "list": [1, 2.5]}, None)])
        data = self.store.document("c/n")["data"]
        self.assertEqual(data["big"], 2 ** 53)
        self.assertNotEqual(data["ns"], 1797824608278299123)
        self.assertEqual((data["whole"], type(data["whole"])), (3, int))
        self.assertEqual((data["part"], data["flag"], data["list"]), (0.1, True, [1, 2.5]))
        exact = self.make_store(numbers_as_doubles=False)
        self.write([("c/n", {"ns": 1797824608278299123}, None)], surface=exact.default)
        self.assertEqual(exact.document("c/n")["data"]["ns"], 1797824608278299123)

    def test_the_time_is_written_as_the_tools_write_it(self):
        self.store.advance(0.5 - fake.CALL_SECONDS)
        self.write([("c/a", {"n": 1}, None)])
        self.assertEqual(self.store.document("c/a")["updatedAt"], "2027-01-04T15:00:00.5Z")
        self.store.advance(0.25)
        self.write([("c/b", {"n": 1}, None)])
        self.assertEqual(self.store.document("c/b")["updatedAt"], "2027-01-04T15:00:01Z")


class Rules(StoreCase):

    def setUp(self):
        StoreCase.setUp(self)
        self.write([(REC, {"name": "Ada"}, None), (HEAD, {"gen": 1}, None), ("public/x", {"n": 1}, None)])

    def test_only_the_owner_reads_or_writes_under_etta(self):
        for level in ("view", "interact", "admin"):
            self.assertEqual(self.store.db_list(SLUG, "etta", asLevel=level)["count"], 0)
            self.assertEqual(self.store.db_list(SLUG, REC + "/p", asLevel=level)["count"], 0)
            self.assertEqual(self.store.db_get(SLUG, HEAD, asLevel=level), {"exists": False})
            self.refused(fake.REFUSED_NO_ACCESS, self.store.db_write, SLUG,
                         [{"op": "set", "path": HEAD, "ifVersion": 1, "data": {"gen": 2}}], asLevel=level)
        self.assertEqual(self.store.db_get(SLUG, "public/x", asLevel="view")["data"], {"n": 1})
        viewer = self.store.surface("viewer", caller="view")
        self.assertEqual(viewer.db_list(SLUG, REC + "/p")["count"], 0)
        self.refused(fake.REFUSED_NO_ACCESS, self.write, [(HEAD, {"gen": 2}, 1)], surface=viewer)
        self.assertEqual(viewer.db_get(SLUG, HEAD, asLevel="admin"), {"exists": False})   # asLevel only lowers
        self.assertEqual(self.store.document(HEAD)["data"], {"gen": 1})
        self.assertEqual(self.store.db_list(SLUG, REC + "/p")["count"], 1)

    def test_a_store_whose_rule_does_not_reach_below_its_collection(self):
        store = self.make_store(rules_cover_subpaths=False)
        self.write([(REC, {"name": "Ada"}, None), (HEAD, {"gen": 1}, None)], surface=store.default)
        self.assertEqual(store.db_list(SLUG, "etta", asLevel="view")["count"], 0)
        self.assertEqual(store.db_list(SLUG, REC + "/p", asLevel="view")["count"], 1)

    def test_the_rules_can_be_declared_again(self):
        self.store.declare([{"path": "etta", "read": "view", "write": "owner"}])
        self.assertEqual(self.store.db_list(SLUG, REC + "/p", asLevel="view")["count"], 1)
        with self.assertRaises(ValueError):
            self.store.declare([{"path": "etta", "read": "everyone", "write": "owner"}])

    def test_another_artifact_or_one_without_a_database(self):
        self.refused(fake.REFUSED_NO_ARTIFACT, self.store.db_list, "another-slug", "etta")
        self.store.declared = False
        self.refused(fake.REFUSED_NO_DATABASE, self.store.db_get, SLUG, HEAD)


class InjectedFailures(StoreCase):

    def test_stop_after_k_calls(self):
        self.store.default.stop_after(2)
        self.write([("c/a", {"n": 1}, None)])
        self.store.db_get(SLUG, "c/a")
        with self.assertRaises(SittingStopped):
            self.write([("c/b", {"n": 1}, None)])
        with self.assertRaises(SittingStopped):
            self.store.db_list(SLUG, "c")
        self.assertIsNone(self.store.document("c/b"))
        self.assertEqual([entry["outcome"] for entry in self.store.calls()], ["done", "done", "stopped", "stopped"])
        phone = self.store.surface("phone")
        self.assertEqual(phone.db_list(SLUG, "c")["count"], 1)                # another device is not stopped
        self.store.default.resume()
        self.write([("c/b", {"n": 1}, None)])

    def test_a_lost_reply_to_a_read(self):
        self.write([("c/a", {"n": 1}, None)])
        self.store.default.lose_reply(on="read")
        with self.assertRaises(ReplyLost):
            self.store.db_list(SLUG, "c", as_file=True)
        self.assertEqual(len(self.store.default.saved_files), 1)              # saved, but the reply never came
        self.store.default.lose_reply(on="db_get", applied=False)
        with self.assertRaises(ReplyLost):
            self.store.db_get(SLUG, "c/a", as_file=True)
        self.assertEqual(len(self.store.default.saved_files), 1)
        self.assertEqual(self.store.db_list(SLUG, "c")["count"], 1)

    def test_a_stale_read(self):
        self.write([(HEAD, {"gen": 1}, None)])
        self.write([(HEAD, {"gen": 2}, 1)])
        phone = self.store.surface("phone")
        phone.stale_reads(reads=1, writes_behind=1)
        stale = phone.db_get(SLUG, HEAD)
        self.assertEqual((stale["version"], stale["data"]), (1, {"gen": 1}))
        self.refused(fake.REFUSED_CONFLICT, self.write, [(HEAD, {"gen": 3}, stale["version"])], surface=phone)
        self.assertEqual(phone.db_get(SLUG, HEAD)["version"], 2)
        phone.stale_reads(writes_behind=2)
        self.assertEqual(phone.db_list(SLUG, REC + "/p")["count"], 0)

    def test_each_injected_refusal(self):
        codes = {fake.REFUSED_RATE: "rate_limited", fake.REFUSED_QUOTA: "quota_exceeded",
                 fake.REFUSED_TOO_LARGE: "too_large", fake.REFUSED_TOO_MANY: "too_many_documents",
                 fake.REFUSED_NO_ACCESS: "permission_denied", fake.REFUSED_UNKNOWN: "internal_error"}
        self.assertEqual(sorted(codes), sorted(fake.INJECTABLE))
        for kind, code in sorted(codes.items()):
            self.store.default.refuse(kind)
            refusal = self.refused(kind, self.write, [("c/" + kind, {"n": 1}, None)])
            self.assertTrue(refusal.first_line.startswith(code + ":"), refusal.first_line)
            self.assertIsNone(self.store.document("c/" + kind))
            self.write([("c/" + kind, {"n": 1}, None)])
        self.store.default.refuse(fake.REFUSED_RATE, on="read", after=1, times=2)
        self.store.db_list(SLUG, "c")
        for _ in range(2):
            self.refused(fake.REFUSED_RATE, self.store.db_list, SLUG, "c")
        self.store.db_list(SLUG, "c")
        with self.assertRaises(ValueError):
            self.store.default.refuse("conflict")

    def test_a_reset_sandbox(self):
        self.write([(HEAD, {"gen": 1}, None)])
        saved = self.store.db_get(SLUG, HEAD, as_file=True)["file"]
        working_copy = os.path.join(self.tmp, "etta-records", "abcdefghij")
        os.makedirs(os.path.join(working_copy, "out"))
        planned = self.file({"gen": 2}, name="planned-head.json")
        shutil.move(planned, os.path.join(working_copy, "out", "head.json"))
        self.store.default.reset_sandbox(working_copy)
        self.assertFalse(os.path.exists(saved) or os.path.exists(working_copy))
        self.refused(fake.REFUSED_MISSING_FILE, self.store.db_write_files, SLUG,
                     [{"op": "set", "path": HEAD, "file_path": os.path.join(working_copy, "out", "head.json"),
                       "ifVersion": 1}])
        self.assertEqual(self.store.document(HEAD)["data"], {"gen": 1})


class PrintedSteps(StoreCase):

    def test_a_claude_code_step_is_carried_out_with_its_arguments_exactly(self):
        path = self.file({"gen": 1})
        reply = self.store.run_code_step({"code_tool": "db_write_files", "code_args": {
            "slug": SLUG, "files": [{"op": "set", "path": HEAD, "file_path": path}],
            "idempotencyKey": "etta_" + "a" * 40}})
        self.assertEqual(fake.version_of(reply, HEAD), 1)
        reply = self.store.call("mcp__claude-artifacts__db_query", {
            "slug": SLUG, "collection": REC + "/p", "where": [{"field": "gen", "op": "==", "value": 1}],
            "as_file": True, "limit": 1000})
        self.assertEqual(reply["count"], 1)

    def test_a_tool_refuses_unknown_missing_and_null_arguments(self):
        for args in ({"slug": SLUG, "collection": "etta", "limt": 5}, {"slug": SLUG},
                     {"slug": SLUG, "collection": "etta", "cursor": None}):
            refusal = self.refused(fake.REFUSED_INVALID, self.store.call, "db_list", args)
            self.assertTrue(refusal.first_line.startswith("invalid_argument: db_list"))
        self.refused(fake.REFUSED_INVALID, self.store.call, "db_rename", {"slug": SLUG})
        self.assertEqual([entry["outcome"] for entry in self.store.calls()], ["refused"] * 4)
        self.refused(fake.REFUSED_INVALID, self.store.call, "db_write_files", {"slug": SLUG, "files": [
            {"op": "set", "path": HEAD, "file_path": self.file({"gen": 1}), "ifVersion": 0}]})

    def test_a_generic_step_is_carried_out_as_a_chat_tool_would(self):
        written = self.store.run_generic_step({
            "step": "write", "op": "write", "artifact": SLUG, "retry_key": "etta_" + "b" * 40,
            "documents": [{"path": HEAD, "from_file": self.file({"gen": 1}), "expect_version": "new"},
                          {"path": REC, "from_file": self.file({"name": "Ada"}), "expect_version": "new"}]})
        self.assertEqual(fake.version_of(written, HEAD), 1)
        self.store.run_generic_step({"step": "write", "op": "write", "artifact": SLUG, "documents": [
            {"path": HEAD, "from_file": self.file({"gen": 2}), "expect_version": 1}]})
        read = self.store.run_generic_step({"step": "read", "op": "query", "artifact": SLUG,
                                            "collection": REC + "/p", "where": [["gen", "in", [2]]],
                                            "save_to_file": True})
        self.assertEqual([item["version"] for item in self.lines(read["file"])], [2])
        got = self.store.run_generic_step({"step": "read", "op": "get", "artifact": SLUG, "path": REC})
        self.assertEqual(self.lines(got["file"])[0]["data"], {"name": "Ada"})
        listed = self.store.run_generic_step({"step": "read", "op": "list", "artifact": SLUG, "collection": "etta"})
        self.assertEqual(listed["count"], 1)
        self.refused(fake.REFUSED_INVALID, self.store.run_generic_step, {"step": "say", "text": "hello"})


class TwoDevices(StoreCase):

    def test_devices_share_the_documents_but_keep_their_own_files_and_failures(self):
        phone = self.store.surface("phone")
        self.write([(HEAD, {"gen": 1}, None)], surface=phone)
        computer_file = self.store.db_get(SLUG, HEAD, as_file=True)["file"]
        phone_file = phone.db_get(SLUG, HEAD, as_file=True)["file"]
        self.assertNotEqual(os.path.dirname(computer_file), os.path.dirname(phone_file))
        phone.stop_after(0)
        self.write([(HEAD, {"gen": 2}, 1)])
        with self.assertRaises(SittingStopped):
            phone.db_get(SLUG, HEAD)
        self.assertEqual([entry["surface"] for entry in self.store.calls(kind="write")], ["phone", "computer"])
        with self.assertRaises(ValueError):
            self.store.surface("phone")


class StandsAlone(unittest.TestCase):

    def test_it_imports_only_the_standard_library_and_nothing_from_etta(self):
        with open(os.path.join(HERE, "sync_fake_store.py"), encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), feature_version=(3, 8))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                names.add((node.module or "").split(".")[0])
        self.assertEqual(names, {"base64", "collections", "copy", "datetime", "decimal", "json", "math", "os", "re",
                                 "shutil", "tempfile"})
        script = ("import sys; sys.path.insert(0, %r); import sync_fake_store, json; "
                  "print(json.dumps(sorted(getattr(m, '__file__', None) or '' for m in list(sys.modules.values()))))"
                  % HERE)
        done = subprocess.run([sys.executable, "-B", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=self.tmp_dir(), timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
        loaded = json.loads(done.stdout.decode("utf-8"))
        self.assertEqual([path for path in loaded if path.startswith(_paths.SKILL_DIR + os.sep)], [])

    def tmp_dir(self):
        folder = tempfile.mkdtemp(prefix="etta-fake-store-alone-")
        self.addCleanup(shutil.rmtree, folder, True)
        return folder


class TheBehaviorLockCopy(unittest.TestCase):
    """C319: tools/behavior_lock keeps its own copy of the stand-in store, so that the tool
    runs without the tests folder. The two must stay the same file, or the tests and the
    tool would try the engine against stores with different rules."""

    def test_the_behavior_lock_copy_is_the_same_bytes(self):
        copy = os.path.join(_paths.TOOLS_DIR, "behavior_lock", "lockkit", "sim_store.py")
        with open(os.path.join(HERE, "sync_fake_store.py"), "rb") as handle:
            ours = handle.read()
        with open(copy, "rb") as handle:
            theirs = handle.read()
        self.assertTrue(ours == theirs,
                        "tests/sync_fake_store.py and tools/behavior_lock/lockkit/sim_store.py differ: "
                        "copy tests/sync_fake_store.py over lockkit/sim_store.py and record the "
                        "behavior lock again")


if __name__ == "__main__":
    unittest.main()
