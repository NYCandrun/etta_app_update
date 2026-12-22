"""Tests for ettalib.syncsteps: how the shared learner record talks to the store
(docs/design/SYNC.md):

  - the steps `sync next` prints, in their generic form and with Claude Code's tool and
    arguments, checked against the artifact tools' own schemas (section 5.1);
  - the retry key of each write call (section 2.5);
  - how a save is split into calls within 49 documents and 900 KiB, or a smaller limit
    learned from a refusal, down to one document a call (sections 2.5 and 10);
  - what a refusal's first line means (section 5.1);
  - the files a read saves, and removing them once used (section 5.3);
  - and all of it carried out on the stand-in store of tests/sync_fake_store.py.
"""

import copy
import hashlib
import json
import os
import random
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants as C  # noqa: E402
from ettalib import syncids, syncpack  # noqa: E402
from ettalib import syncsteps as S  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

import sync_fake_store as fake  # noqa: E402
import sync_retired  # noqa: E402

REC = "abcdefghij"
OTHER_REC = "zyxwvutsrq"
SLUG = fake.DEFAULT_SLUG
PARTS = syncids.parts_collection(REC)          # etta/abcdefghij/p
HEAD = syncids.head_path(REC)                  # etta/abcdefghij/p/head
ENTRY = syncids.entry_path(REC)                # etta/abcdefghij
SHA = "a" * 64

# The artifact tools' argument schemas, copied from the tools' own definitions on December 21
# 2026 by reading them (loading the definitions), never by calling the tools. Descriptions are
# shortened; every type, name, list of allowed values and limit is as the tools give it.
TOOL_SCHEMAS = {
    "db_list": {
        "type": "object", "required": ["slug", "collection"],
        "properties": {
            "asLevel": {"type": "string", "enum": ["view", "interact", "admin"]},
            "as_file": {"type": "boolean"},
            "collection": {"type": "string"},
            "cursor": {"type": "string"},
            "limit": {"type": "integer"},          # "Documents per page, 1 to 1000 (default 100)."
            "slug": {"type": "string"},
        },
    },
    "db_query": {
        "type": "object", "required": ["slug", "collection"],
        "properties": {
            "asLevel": {"type": "string", "enum": ["view", "interact", "admin"]},
            "as_file": {"type": "boolean"},
            "collection": {"type": "string"},
            "cursor": {"type": "string"},
            "limit": {"type": "integer"},
            "orderBy": {"anyOf": [{"type": "string"},
                                  {"type": "object", "required": ["field"],
                                   "properties": {"direction": {"type": "string", "enum": ["asc", "desc"]},
                                                  "field": {"type": "string"}}}]},
            "slug": {"type": "string"},
            "where": {"anyOf": [
                {"type": "object"},
                {"type": "array", "items": {
                    "type": "object", "required": ["field", "op", "value"],
                    "properties": {
                        "field": {"type": "string"},
                        "op": {"type": "string", "enum": ["==", "!=", "<", "<=", ">", ">=", "in", "not-in",
                                                          "array-contains", "eq", "ne", "lt", "lte", "gt", "gte"]},
                        "value": {}}}}]},
        },
    },
    "db_get": {
        "type": "object", "required": ["slug", "path"],
        "properties": {
            "asLevel": {"type": "string", "enum": ["view", "interact", "admin"]},
            "as_file": {"type": "boolean"},
            "cursor": {"type": "string"},
            "path": {"type": "string"},
            "slug": {"type": "string"},
        },
    },
    "db_write_files": {
        "type": "object", "additionalProperties": False, "required": ["slug", "files"],
        "properties": {
            "files": {"type": "array", "minItems": 1, "maxItems": 50, "items": {
                "type": "object", "additionalProperties": False, "required": ["op", "path"],
                "properties": {
                    "file_path": {"type": "string"},
                    "ifVersion": {"type": "integer", "minimum": 1},
                    "op": {"type": "string", "enum": ["set", "merge", "update"]},
                    "path": {"type": "string"},
                    "uri": {"type": "string"},     # "Leave out: the client fills it in."
                }}},
            "idempotencyKey": {"type": "string"},  # "16 to 128 letters, digits, _ or -."
            "shared_live": {"type": "string"},
            "slug": {"type": "string"},
        },
    },
}
LIST_LIMIT_RANGE = (1, 1000)                       # stated in the description of limit
IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9_-]{16,128}$")   # stated in the description of idempotencyKey
LEAVE_OUT = {("db_write_files", "uri"), ("db_write_files", "shared_live")}   # the tools say to leave these out


def schema_problems(value, schema, where="the arguments"):
    """What in `value` the schema does not allow. Stricter than the tools in one way: an object
    may hold only the properties its schema names, and nothing may be null (section 5.1: nulls
    are left out)."""
    if value is None:
        return ["%s is null" % where]
    if "anyOf" in schema:
        if all(schema_problems(value, option, where) for option in schema["anyOf"]):
            return ["%s matches none of the forms the tool takes" % where]
        return []
    problems = []
    kind = schema.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            return ["%s is not an object" % where]
        for name in schema.get("required", ()):
            if name not in value:
                problems.append("%s lacks %s" % (where, name))
        properties = schema.get("properties")
        for name, item in value.items():
            if properties is not None and name not in properties:
                problems.append("%s has %s, which the tool does not take" % (where, name))
            elif properties is not None:
                problems.extend(schema_problems(item, properties[name], "%s.%s" % (where, name)))
            elif item is None:
                problems.append("%s.%s is null" % (where, name))
    elif kind == "array":
        if not isinstance(value, list):
            return ["%s is not a list" % where]
        if len(value) < schema.get("minItems", 0):
            problems.append("%s has fewer than %d items" % (where, schema["minItems"]))
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            problems.append("%s has more than %d items" % (where, schema["maxItems"]))
        for number, item in enumerate(value):
            problems.extend(schema_problems(item, schema.get("items", {}), "%s[%d]" % (where, number)))
    elif kind == "string":
        if not isinstance(value, str):
            problems.append("%s is not text" % where)
    elif kind == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            problems.append("%s is not a whole number" % where)
        elif "minimum" in schema and value < schema["minimum"]:
            problems.append("%s is below %d" % (where, schema["minimum"]))
    elif kind == "boolean":
        if not isinstance(value, bool):
            problems.append("%s is not true or false" % where)
    else:
        problems.extend(nulls_in(value, where))
    if "enum" in schema and value not in schema["enum"]:
        problems.append("%s is not one of %s" % (where, schema["enum"]))
    return problems


def nulls_in(value, where):
    if value is None:
        return ["%s is null" % where]
    if isinstance(value, dict):
        return [problem for name, item in value.items() for problem in nulls_in(item, "%s.%s" % (where, name))]
    if isinstance(value, list):
        return [problem for number, item in enumerate(value) for problem in nulls_in(item, "%s[%d]" % (where, number))]
    return []


def code_problems(step):
    """Everything wrong with a step's Claude Code tool and arguments, by the tool's schema and
    the limits its descriptions state."""
    tool, args = step.get("code_tool"), step.get("code_args")
    if tool not in TOOL_SCHEMAS:
        return ["%r is not one of the tools read" % (tool,)]
    problems = schema_problems(args, TOOL_SCHEMAS[tool])
    if isinstance(args, dict):
        if "limit" in args and not LIST_LIMIT_RANGE[0] <= args["limit"] <= LIST_LIMIT_RANGE[1]:
            problems.append("limit is outside 1 to 1000")
        if "idempotencyKey" in args and not IDEMPOTENCY_KEY.match(args["idempotencyKey"]):
            problems.append("idempotencyKey is not 16 to 128 letters, digits, _ or -")
        for name in args:
            if (tool, name) in LEAVE_OUT:
                problems.append("%s is one the tool says to leave out" % name)
        for item in args.get("files", ()) if tool == "db_write_files" else ():
            if isinstance(item, dict) and "uri" in item:
                problems.append("a file has uri, which the tool says to leave out")
    return problems


def make_doc(path, size, expect=S.NEW, sha=None):
    """A document of a save plan, as write_step and sync_retired.plan_calls take it."""
    return {"path": path, "from_file": "/work/out/%s.json" % path.replace("/", "_"), "expect_version": expect,
            "bytes": size, "sha256": sha or hashlib.sha256(path.encode("utf-8")).hexdigest()}


def slot(number):
    return "%s/s%09d" % (PARTS, number)


def saved_line(data, doc_id, version=1, notice=True):
    """One line of a saved file, in the order Claude Code was seen to write its keys."""
    parts = []
    if notice:
        parts.append('"notice":' + json.dumps(fake.NOTICE))
    if data is not None:
        parts.append('"data":' + json.dumps(data, separators=(",", ":"), ensure_ascii=False))
    parts.append('"id":' + json.dumps(doc_id))
    parts.append('"updatedAt":"2027-01-04T15:00:00Z"')
    parts.append('"version":%d' % version)
    return "{" + ",".join(parts) + "}"


class TempCase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-sync-steps-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write(self, name, content):
        path = os.path.join(self.tmp, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(content.encode("utf-8") if isinstance(content, str) else content)
        return path


# --- the schemas checker itself ----------------------------------------------------------------

class TheSchemaCheckHasTeeth(unittest.TestCase):
    """The schema check is what stands between these tests and a step the real tool would
    refuse, so it must itself refuse what the tools refuse."""

    def test_it_refuses_arguments_the_tools_refuse(self):
        bad = [
            ("db_list", {"slug": SLUG}),                                             # no collection
            ("db_list", {"slug": SLUG, "collection": PARTS, "cursor": None}),        # a null
            ("db_list", {"slug": SLUG, "collection": PARTS, "as_file": "true"}),     # text for true
            ("db_list", {"slug": SLUG, "collection": PARTS, "limit": 5000}),         # over 1000
            ("db_list", {"slug": SLUG, "collection": PARTS, "out_dir": "/x"}),       # not a property
            ("db_query", {"slug": SLUG, "collection": PARTS, "where": [["pid", "in", ["a"]]]}),
            ("db_query", {"slug": SLUG, "collection": PARTS,
                          "where": [{"field": "pid", "op": "within", "value": ["a"]}]}),
            ("db_get", {"slug": SLUG, "path": HEAD, "limit": 10}),
            ("db_write_files", {"slug": SLUG, "files": []}),
            ("db_write_files", {"slug": SLUG, "files": [{"op": "set", "path": HEAD, "file_path": "/a",
                                                         "ifVersion": 0}]}),
            ("db_write_files", {"slug": SLUG, "files": [{"op": "set", "path": HEAD, "file_path": "/a",
                                                         "expect_version": 3}]}),
            ("db_write_files", {"slug": SLUG, "files": [{"op": "replace", "path": HEAD, "file_path": "/a"}]}),
            ("db_write_files", {"slug": SLUG, "files": [{"op": "set", "path": HEAD, "file_path": "/a"}],
                                "idempotencyKey": "short"}),
            ("db_write_files", {"slug": SLUG, "files": [{"op": "set", "path": HEAD, "file_path": "/a",
                                                         "uri": "x"}]}),
            ("db_write_files", {"slug": SLUG, "files": [{"op": "set", "path": slot(n), "file_path": "/a"}
                                                        for n in range(51)]}),
        ]
        for tool, args in bad:
            with self.subTest(tool=tool, args=args):
                self.assertNotEqual(code_problems({"code_tool": tool, "code_args": args}), [])

    def test_it_accepts_arguments_the_tools_take(self):
        good = [
            ("db_list", {"slug": SLUG, "collection": PARTS, "limit": 1000, "as_file": True, "cursor": "c"}),
            ("db_query", {"slug": SLUG, "collection": PARTS, "where": [{"field": "pid", "op": "in", "value": ["a"]}]}),
            ("db_get", {"slug": SLUG, "path": HEAD, "as_file": True}),
            ("db_write_files", {"slug": SLUG, "files": [{"op": "set", "path": HEAD, "file_path": "/a", "ifVersion": 3}],
                                "idempotencyKey": "etta_" + "0" * 40}),
        ]
        for tool, args in good:
            with self.subTest(tool=tool):
                self.assertEqual(code_problems({"code_tool": tool, "code_args": args}), [])


# --- read steps ------------------------------------------------------------------------------------

class ReadSteps(unittest.TestCase):
    """Section 5.1: a read is a listing, a query or a get, saved to a file."""

    def test_a_listing_in_its_generic_form(self):
        step = S.list_step(SLUG, PARTS)
        self.assertEqual(step["step"], "read")
        self.assertEqual(step["op"], "list")
        self.assertEqual(step["artifact"], SLUG)
        self.assertEqual(step["collection"], PARTS)
        self.assertIs(step["save_to_file"], True)
        self.assertEqual(step["limit"], C.STORE_LIST_LIMIT)
        self.assertNotIn("cursor", step)
        self.assertEqual(step["then"], "sync next --saved <the file the read saved>")
        self.assertIn("--cursor", step["if_more"])
        self.assertIn("--saved", step["if_more"])
        self.assertEqual(step["if_nothing"], "sync next --saved none")

    def test_a_listing_for_claude_code(self):
        step = S.list_step(SLUG, PARTS)
        self.assertEqual(step["code_tool"], "db_list")
        self.assertEqual(step["code_args"], {"slug": SLUG, "collection": PARTS, "limit": 1000, "as_file": True})
        self.assertEqual(code_problems(step), [])

    def test_the_next_page_of_a_listing_carries_the_cursor_in_both_forms(self):
        step = S.list_step(SLUG, PARTS, cursor="eyJhZnRlciI6InMxIn0=")
        self.assertEqual(step["cursor"], "eyJhZnRlciI6InMxIn0=")
        self.assertEqual(step["code_args"]["cursor"], "eyJhZnRlciI6InMxIn0=")
        self.assertEqual(code_problems(step), [])

    def test_the_directory_of_learners_is_a_listing_of_etta(self):
        step = S.list_step(SLUG, syncids.STORE_ROOT)
        self.assertEqual(step["code_args"]["collection"], "etta")
        self.assertEqual(code_problems(step), [])

    def test_a_query_gives_filters_as_triples_and_as_objects(self):
        step = S.query_step(SLUG, PARTS, [["pid", "in", ["core_abc123wxyz", "log-2026-12-3_def456abcd"]],
                                          ["etta", "==", 1]])
        self.assertEqual(step["op"], "query")
        self.assertEqual(step["where"], [["pid", "in", ["core_abc123wxyz", "log-2026-12-3_def456abcd"]],
                                         ["etta", "==", 1]])
        self.assertEqual(step["code_tool"], "db_query")
        self.assertEqual(step["code_args"]["where"], [
            {"field": "pid", "op": "in", "value": ["core_abc123wxyz", "log-2026-12-3_def456abcd"]},
            {"field": "etta", "op": "==", "value": 1}])
        self.assertEqual(step["code_args"]["limit"], 1000)
        self.assertIs(step["code_args"]["as_file"], True)
        self.assertEqual(code_problems(step), [])

    def test_reads_by_part_id_are_split_at_thirty_values(self):
        ids = ["key%02d_abcdef%04d" % (n, n) for n in range(61)]
        steps = S.query_steps(SLUG, PARTS, "pid", ids + ids[:5])
        self.assertEqual([len(step["where"][0][2]) for step in steps], [30, 30, 1])
        self.assertEqual([value for step in steps for value in step["where"][0][2]], ids)
        for step in steps:
            self.assertEqual(code_problems(step), [])
            self.assertLessEqual(len(step["code_args"]["where"][0]["value"]), C.STORE_IN_FILTER_MAX_VALUES)

    def test_every_split_query_keeps_the_other_filters(self):
        steps = S.query_steps(SLUG, PARTS, "pid", ["p%d_abcdef0000" % n for n in range(45)], also=[["etta", "==", 1]])
        self.assertEqual(len(steps), 2)
        for step in steps:
            self.assertEqual(step["where"][1], ["etta", "==", 1])

    def test_no_values_means_no_queries(self):
        self.assertEqual(S.query_steps(SLUG, PARTS, "pid", []), [])

    def test_split_values_keeps_the_first_order_and_drops_repeats(self):
        self.assertEqual(S.split_values(["b", "a", "b", "c"], size=2), [["b", "a"], ["c"]])
        self.assertEqual(S.split_values(list(range(31))), [list(range(30)), [30]])

    def test_a_single_query_refuses_more_values_than_the_store_takes(self):
        with self.assertRaises(ValueError):
            S.query_step(SLUG, PARTS, [["pid", "in", ["x%d" % n for n in range(31)]]])

    def test_a_query_refuses_what_the_tool_cannot_take(self):
        for where in ([], [["pid", "within", ["a"]]], [["pid", "in", []]], [["pid", "in", "a"]],
                      [["", "==", 1]], [["data.rec", "==", REC]], [["pid", "=="]], "pid == a",
                      [["pid", "==", float("nan")]]):
            with self.subTest(where=where):
                with self.assertRaises(ValueError):
                    S.query_step(SLUG, PARTS, where)

    def test_a_get_reads_one_document(self):
        step = S.get_step(SLUG, HEAD)
        self.assertEqual((step["op"], step["path"]), ("get", HEAD))
        self.assertEqual(step["code_tool"], "db_get")
        self.assertEqual(step["code_args"], {"slug": SLUG, "path": HEAD, "as_file": True})
        self.assertEqual(code_problems(step), [])

    def test_a_document_too_large_for_one_answer_is_read_on_with_its_cursor(self):
        step = S.get_step(SLUG, HEAD, cursor="part-2")
        self.assertEqual(step["code_args"]["cursor"], "part-2")
        self.assertEqual(code_problems(step), [])

    def test_paths_and_names_are_checked(self):
        with self.assertRaises(ValueError):
            S.list_step(SLUG, HEAD)                 # a document, not a collection
        with self.assertRaises(ValueError):
            S.get_step(SLUG, PARTS)                 # a collection, not a document
        for bad in ("", " %s" % SLUG, "two words", None):
            with self.assertRaises(ValueError):
                S.list_step(bad, PARTS)
        for bad in ("etta//p", "/etta", "etta/", "etta/../x", "etta/ a/p"):
            with self.assertRaises(ValueError):
                S.list_step(SLUG, bad)
        for bad in ("", 3):                         # None is the first page
            with self.assertRaises(ValueError):
                S.list_step(SLUG, PARTS, cursor=bad)

    def test_what_to_run_next_can_be_given(self):
        step = S.get_step(SLUG, HEAD, then="sync next --saved <file> --head", if_more="m", if_nothing="n")
        self.assertEqual((step["then"], step["if_more"], step["if_nothing"]),
                         ("sync next --saved <file> --head", "m", "n"))
        with self.assertRaises(ValueError):
            S.get_step(SLUG, HEAD, then="")


# --- write steps -----------------------------------------------------------------------------------

class WriteSteps(TempCase):
    """Section 5.1: a write sends documents from files, each with its expected version or "new",
    under the call's retry key; the tutor confirms it with the head's new version."""

    def documents(self):
        return [make_doc(slot(1), 200000), make_doc(slot(2), 1000, expect=7), make_doc(HEAD, 30000, expect=12)]

    def test_the_generic_form(self):
        step = S.write_step(SLUG, self.documents())
        self.assertEqual((step["step"], step["op"], step["artifact"]), ("write", "write", SLUG))
        self.assertEqual(step["documents"], [
            {"path": slot(1), "from_file": "/work/out/%s.json" % slot(1).replace("/", "_"), "expect_version": "new"},
            {"path": slot(2), "from_file": "/work/out/%s.json" % slot(2).replace("/", "_"), "expect_version": 7},
            {"path": HEAD, "from_file": "/work/out/%s.json" % HEAD.replace("/", "_"), "expect_version": 12}])
        self.assertTrue(S.is_retry_key(step["retry_key"]))
        self.assertEqual(step["then"], "sync next --wrote <the version the reply gives for %s>" % HEAD)
        self.assertEqual(step["if_refused"], "sync next --refused '<the first line of the error>'")
        self.assertEqual(step["if_no_reply"], "sync next --lost")

    def test_the_form_for_claude_code(self):
        step = S.write_step(SLUG, self.documents())
        self.assertEqual(step["code_tool"], "db_write_files")
        self.assertEqual(step["code_args"], {
            "slug": SLUG,
            "files": [{"op": "set", "path": slot(1), "file_path": "/work/out/%s.json" % slot(1).replace("/", "_")},
                      {"op": "set", "path": slot(2), "file_path": "/work/out/%s.json" % slot(2).replace("/", "_"),
                       "ifVersion": 7},
                      {"op": "set", "path": HEAD, "file_path": "/work/out/%s.json" % HEAD.replace("/", "_"),
                       "ifVersion": 12}],
            "idempotencyKey": step["retry_key"]})
        self.assertEqual(code_problems(step), [])

    def test_a_new_document_has_no_expected_version_and_nothing_is_null(self):
        step = S.write_step(SLUG, [make_doc(ENTRY, 300), make_doc(HEAD, 30000)])
        for item in step["code_args"]["files"]:
            self.assertNotIn("ifVersion", item)
        self.assertEqual(nulls_in(step, "step"), [])

    def test_sizes_and_hashes_are_not_printed(self):
        text = json.dumps(S.write_step(SLUG, self.documents()))
        self.assertNotIn("sha256", text)
        self.assertNotIn('"bytes"', text)

    def test_the_step_never_says_which_version_to_expect(self):
        # The tutor must report what the reply says; printing the expected number would invite
        # an echo. The head expects 12 and should come back as 13.
        step = S.write_step(SLUG, self.documents())
        for field in ("then", "if_refused", "if_no_reply"):
            self.assertNotIn("13", step[field])
            self.assertIsNone(re.search(r"\d", step[field].replace(REC, "")), step[field])

    def test_a_call_without_the_head_is_confirmed_by_its_last_document(self):
        step = S.write_step(SLUG, [make_doc(slot(1), 200000), make_doc(slot(2), 200000)])
        self.assertEqual(step["then"], "sync next --wrote <the version the reply gives for %s>" % slot(2))

    def test_documents_are_checked(self):
        bad_lists = [
            [], [make_doc(slot(1), 10)] * 2,
            [dict(make_doc(slot(1), 10), from_file="out/s1.json")],
            [dict(make_doc(slot(1), 10), expect_version=0)],
            [dict(make_doc(slot(1), 10), expect_version=True)],
            [dict(make_doc(slot(1), 10), expect_version="3")],
            [dict(make_doc(slot(1), 10), sha256="abc")],
            [dict(make_doc(slot(1), 10), path=PARTS)],
            [make_doc(slot(n), 10) for n in range(C.STORE_CALL_MAX_DOCUMENTS + 1)],
        ]
        for documents in bad_lists:
            with self.subTest(documents=len(documents)):
                with self.assertRaises(ValueError):
                    S.write_step(SLUG, documents)
        with self.assertRaises(ValueError):
            S.write_step(SLUG, [make_doc(slot(1), 10)], retry_key="etta_short")

    def test_fifty_documents_is_the_most_a_write_step_takes(self):
        step = S.write_step(SLUG, [make_doc(slot(n), 10) for n in range(C.STORE_CALL_MAX_DOCUMENTS)])
        self.assertEqual(code_problems(step), [])

    def test_a_given_retry_key_is_used_as_given(self):
        key = "etta_" + "1" * 40
        step = S.write_step(SLUG, [dict(make_doc(slot(1), 10), sha256=None)], retry_key=key)
        self.assertEqual(step["retry_key"], key)
        self.assertEqual(step["code_args"]["idempotencyKey"], key)

    def test_planned_documents_describe_the_bytes_written(self):
        raw = b'{"etta":1,"rec":"abcdefghij"}'
        path = self.write("out/s1.json", raw)
        planned = S.planned_document(slot(1), path, S.NEW, raw)
        self.assertEqual(planned, {"path": slot(1), "from_file": path, "expect_version": "new", "bytes": len(raw),
                                   "sha256": hashlib.sha256(raw).hexdigest()})
        # C148: document_from_file, which measured the same from the file and which nothing
        # in the engine called, was removed; the file must still be named by an absolute path.
        self.assertEqual(S.planned_document(slot(1), path, S.NEW, raw.decode("ascii")), planned)
        with self.assertRaises(ValueError):
            S.planned_document(slot(1), "out/s1.json", S.NEW, raw)
        with self.assertRaises(ValueError):
            S.planned_document(slot(1), path, S.NEW, b"x" * (C.STORE_DOCUMENT_MAX_BYTES + 1))

    def test_a_whole_save_becomes_one_step_a_call_each_with_its_own_key(self):
        documents = [make_doc(slot(n), 250000) for n in range(10)] + [make_doc(HEAD, 30000, expect=4)]
        steps = sync_retired.write_steps(SLUG, documents)
        self.assertEqual(len(steps), 4)
        self.assertEqual(len(set(step["retry_key"] for step in steps)), 4)
        self.assertIn(HEAD, steps[-1]["then"])
        for step in steps:
            self.assertEqual(code_problems(step), [])


class OtherSteps(unittest.TestCase):

    def test_wait_say_and_ready(self):
        self.assertEqual(S.wait_step(), {"step": "wait", "seconds": C.RATE_WAIT_SECONDS, "then": "sync next"})
        self.assertEqual(S.wait_step(5)["seconds"], 5)
        self.assertEqual(S.say_step("Your record is saved."),
                         {"step": "say", "text": "Your record is saved.", "then": "sync next"})
        self.assertEqual(S.ready_step(), {"step": "ready"})
        self.assertEqual(S.ready_step(loaded=3), {"step": "ready", "loaded": 3})

    def test_bad_wait_say_and_ready_are_refused(self):
        for seconds in (0, -1, 2.5, True, "30"):
            with self.assertRaises(ValueError):
                S.wait_step(seconds)
        for text in ("", "   ", None):
            with self.assertRaises(ValueError):
                S.say_step(text)
        with self.assertRaises(ValueError):
            S.ready_step(step="say")

    # C364: this test was ..._and_claude_code_gets_both, and held that the Claude Code step is
    # the whole step. Claude Code now gets the tool and its arguments without the generic form
    # of the same thing; the chat's half is as it was.
    def test_a_chat_gets_the_generic_form_and_claude_code_the_tool_and_its_arguments(self):
        for step in (S.list_step(SLUG, PARTS), S.query_step(SLUG, PARTS, [["pid", "in", ["a"]]]),
                     S.get_step(SLUG, HEAD), S.list_step(SLUG, PARTS, cursor="next-page"),
                     S.write_step(SLUG, [make_doc(HEAD, 100, expect=2)])):
            whole = copy.deepcopy(step)
            chat = S.for_surface(step, "chat")
            self.assertNotIn("code_tool", chat)
            self.assertNotIn("code_args", chat)
            self.assertEqual(dict(chat, code_tool=step["code_tool"], code_args=step["code_args"]), step)
            code = S.for_surface(step, "code")
            for name in ("documents", "retry_key", "collection", "where", "limit", "path", "cursor", "save_to_file"):
                self.assertNotIn(name, code)
            for name in step:
                if name not in code:
                    continue
                self.assertEqual(code[name], step[name])
            self.assertEqual(sorted(set(step) - set(code)),
                             sorted(name for name in step if name in S.GENERIC_FIELDS))
            for name in ("step", "op", "artifact", "code_tool", "code_args", "then"):
                self.assertIn(name, code)
            self.assertEqual(step, whole)          # the original is untouched
        # Everything the generic form says is in the arguments Claude Code is given.
        write = S.write_step(SLUG, [make_doc(HEAD, 100, expect=2), make_doc(PARTS + "/s123456789", 50)])
        files = write["code_args"]["files"]
        self.assertEqual([(item["path"], item["file_path"], item.get("ifVersion")) for item in files],
                         [(item["path"], item["from_file"], None if item["expect_version"] == "new"
                           else item["expect_version"]) for item in write["documents"]])
        self.assertEqual(write["code_args"]["idempotencyKey"], write["retry_key"])
        self.assertEqual(S.for_surface(S.say_step("Hi."), "chat"), S.say_step("Hi."))
        with self.assertRaises(ValueError):
            S.for_surface(S.ready_step(), "phone")

    def test_every_step_is_plain_json(self):
        steps = [S.list_step(SLUG, PARTS), S.query_step(SLUG, PARTS, [["pid", "in", ["a"]]]), S.get_step(SLUG, HEAD),
                 S.write_step(SLUG, [make_doc(HEAD, 100, expect=2)]), S.wait_step(), S.say_step("Hi."), S.ready_step()]
        for step in steps:
            self.assertEqual(json.loads(json.dumps(step, allow_nan=False)), step)


class EveryStepAgainstTheToolSchemas(unittest.TestCase):
    """Every Claude Code tool and argument list the builders can print, checked against the
    tools' own schemas."""

    def test_many_variants_all_fit_the_schemas(self):
        rng = random.Random(5)
        steps = []
        for _ in range(40):
            cursor = rng.choice([None, "c%d" % rng.randrange(1000)])
            steps.append(S.list_step(SLUG, rng.choice([PARTS, "etta"]), cursor=cursor))
            steps.append(S.get_step(SLUG, rng.choice([HEAD, ENTRY, slot(rng.randrange(99))]), cursor=cursor))
            values = ["p%d_abcdef%04d" % (n, n) for n in range(rng.randrange(1, 80))]
            steps.extend(S.query_steps(SLUG, PARTS, "pid", values, also=rng.choice([[], [["gen", ">", 3]]])))
            docs = [make_doc(slot(n), rng.randrange(1, 250000), expect=rng.choice([S.NEW, rng.randrange(1, 50)]))
                    for n in rng.sample(range(500), rng.randrange(0, 70))]
            docs.append(make_doc(HEAD, rng.randrange(1000, 160000), expect=rng.choice([S.NEW, rng.randrange(1, 9)])))
            if rng.random() < 0.3:
                docs.append(make_doc(ENTRY, 300))
            limit = rng.choice([None, {"documents": rng.randrange(1, 60)}, {"bytes": rng.randrange(1, 10 ** 6)}])
            steps.extend(sync_retired.write_steps(SLUG, docs, limit))
        for step in steps:
            self.assertEqual(code_problems(step), [], step["code_tool"])
            self.assertEqual(nulls_in(step, "step"), [])


# --- retry keys ------------------------------------------------------------------------------------

class RetryKeys(unittest.TestCase):
    """Section 2.5: "etta_" and the first 40 hexadecimal characters of the SHA-256 of the call's
    paths, expected versions and file hashes; the same key only ever with the same content."""

    def documents(self):
        return [make_doc(slot(1), 10, sha="1" * 64), make_doc(slot(2), 10, expect=4, sha="2" * 64),
                make_doc(HEAD, 10, expect=9, sha="3" * 64)]

    def test_a_key_is_etta_and_forty_hexadecimal_characters_of_the_content_hash(self):
        content = sorted([[item["path"], item["expect_version"], item["sha256"]] for item in self.documents()])
        expected = "etta_" + hashlib.sha256(json.dumps(content, separators=(",", ":")).encode("ascii")).hexdigest()[:40]
        key = S.compute_retry_key(self.documents())
        self.assertEqual(key, expected)
        self.assertEqual(len(key), 45)
        self.assertTrue(IDEMPOTENCY_KEY.match(key))
        self.assertTrue(S.is_retry_key(key))

    def test_the_same_content_in_any_order_has_the_same_key(self):
        documents = self.documents()
        self.assertEqual(S.compute_retry_key(documents), S.compute_retry_key(list(reversed(documents))))
        self.assertEqual(S.compute_retry_key(documents),
                         S.compute_retry_key([dict(item, sha256=item["sha256"].upper()) for item in documents]))
        self.assertEqual(S.compute_retry_key(documents),
                         S.compute_retry_key([dict(item, bytes=1, from_file="/elsewhere") for item in documents]))

    def test_any_change_of_path_version_or_content_changes_the_key(self):
        base = S.compute_retry_key(self.documents())
        changes = [
            lambda docs: docs[0].update(path=slot(3)),
            lambda docs: docs[0].update(expect_version=1),
            lambda docs: docs[1].update(expect_version=5),
            lambda docs: docs[2].update(expect_version=S.NEW),
            lambda docs: docs[1].update(sha256="4" * 64),
            lambda docs: docs.append(make_doc(slot(9), 10)),
            lambda docs: docs.pop(0),
        ]
        keys = set()
        for change in changes:
            documents = self.documents()
            change(documents)
            key = S.compute_retry_key(documents)
            self.assertNotEqual(key, base)
            keys.add(key)
        self.assertEqual(len(keys), len(changes))

    def test_bad_content_is_refused(self):
        for documents in ([], [make_doc(slot(1), 1)] * 2, [dict(make_doc(slot(1), 1), sha256=None)],
                          [dict(make_doc(slot(1), 1), expect_version=0)], "etta"):
            with self.assertRaises(ValueError):
                S.compute_retry_key(documents)

    def test_what_counts_as_a_key(self):
        self.assertFalse(S.is_retry_key("etta_" + "A" * 40))
        self.assertFalse(S.is_retry_key("etta_" + "0" * 39))
        self.assertFalse(S.is_retry_key("etta-" + "0" * 40))
        self.assertFalse(S.is_retry_key(None))


# --- the call budget ---------------------------------------------------------------------------------

class CallBudget(unittest.TestCase):
    """Section 2.5: the commit call holds the head and as many slices as fit within 49
    documents and 900 KiB, or a smaller learned limit; earlier calls hold new slots only.
    Section 10: one document a call when that is all a surface takes."""

    def check(self, calls, documents, limit=None):
        """The rules every plan keeps, whatever its documents."""
        limit = S.call_limit(limit)
        flat = [item for call in calls for item in call]
        self.assertEqual(sorted(item["path"] for item in flat), sorted(item["path"] for item in documents))
        self.assertEqual(len(flat), len(documents))
        self.assertEqual(calls[-1][-1]["path"], HEAD)
        for call in calls:
            self.assertGreaterEqual(len(call), 1)
            self.assertLessEqual(len(call), limit["documents"])
            self.assertLessEqual(sync_retired.call_bytes(call), limit["bytes"])
        if all(len(call) == 1 for call in calls) and len(calls) > 1:
            return "one document a call"
        for call in calls[:-1]:
            for item in call:
                self.assertEqual(item["expect_version"], S.NEW, item["path"])
                self.assertNotIn(item["path"], (HEAD, ENTRY))
        return "normal"

    def test_the_budget_is_49_documents_and_900_kib(self):
        self.assertEqual(S.call_limit(), {"documents": 49, "bytes": 921600})
        self.assertEqual(S.call_limit(), {"documents": C.CALL_BUDGET_DOCUMENTS, "bytes": C.CALL_BUDGET_BYTES})

    def test_a_learned_limit_only_ever_lowers_the_budget(self):
        self.assertEqual(S.call_limit({"documents": 10}), {"documents": 10, "bytes": 921600})
        self.assertEqual(S.call_limit({"bytes": 500000}), {"documents": 49, "bytes": 500000})
        self.assertEqual(S.call_limit({"documents": 80, "bytes": 2000000}), {"documents": 49, "bytes": 921600})
        self.assertEqual(S.call_limit({"documents": 10.0}), {"documents": 10, "bytes": 921600})

    def test_a_learned_byte_limit_never_stops_one_document_going_alone(self):
        self.assertEqual(S.call_limit({"bytes": 1000})["bytes"], C.STORE_DOCUMENT_MAX_BYTES)

    def test_a_damaged_learned_limit_is_ignored(self):
        for learned in ({"documents": 0}, {"documents": -3}, {"documents": "ten"}, {"documents": True},
                       {"bytes": None}, {"bytes": 2.5}, {"documents": float("nan")}, "ten", [], None):
            with self.subTest(learned=learned):
                self.assertEqual(S.call_limit(learned), {"documents": 49, "bytes": 921600})

    def test_a_save_after_a_quiz_is_one_call(self):
        documents = [make_doc(slot(1), 250000, expect=3), make_doc(slot(2), 148000, expect=3),
                     make_doc(slot(3), 56000), make_doc(slot(4), 182000), make_doc(slot(5), 100000),
                     make_doc(HEAD, 35000, expect=41)]
        calls = sync_retired.plan_calls(documents)
        self.assertEqual(len(calls), 1)
        self.assertEqual([item["path"] for item in calls[0]],
                         [slot(3), slot(4), slot(5), slot(1), slot(2), HEAD])
        self.assertEqual(self.check(calls, documents), "normal")

    def test_a_save_of_only_the_head_is_one_call(self):
        documents = [make_doc(HEAD, 35000, expect=2)]
        self.assertEqual(sync_retired.plan_calls(documents), [documents])

    def test_a_first_save_puts_the_head_and_directory_entry_in_the_commit_call(self):
        big = [make_doc(slot(n), 250000) for n in range(40)]
        small = [make_doc(slot(100 + n), 50000) for n in range(5)]
        documents = big + small + [make_doc(ENTRY, 300), make_doc(HEAD, 35000)]
        calls = sync_retired.plan_calls(documents)
        self.assertEqual(self.check(calls, documents), "normal")
        # 40 slices of 250,000 bytes go three to a call at most, so 14 calls is the least possible.
        self.assertEqual(len(calls), 14)
        self.assertEqual([item["path"] for item in calls[-1][-2:]], [ENTRY, HEAD])
        for call in calls[:-1]:
            self.assertNotIn(ENTRY, [item["path"] for item in call])

    def test_reused_slots_are_written_only_in_the_commit_call(self):
        documents = [make_doc(slot(n), 250000) for n in range(6)] + \
                    [make_doc(slot(10 + n), 120000, expect=2 + n) for n in range(3)] + [make_doc(HEAD, 60000, expect=8)]
        calls = sync_retired.plan_calls(documents)
        self.assertEqual(self.check(calls, documents), "normal")
        self.assertGreater(len(calls), 1)
        last = [item["path"] for item in calls[-1]]
        for n in range(3):
            self.assertIn(slot(10 + n), last)

    def test_the_commit_call_takes_as_many_new_slots_as_fit(self):
        documents = [make_doc(slot(n), 200000) for n in range(8)] + [make_doc(HEAD, 100000, expect=3)]
        calls = sync_retired.plan_calls(documents)
        self.assertEqual(len(calls[-1]), 5)            # four slots beside the head: 900,000 bytes
        self.assertEqual(len(calls), 2)

    def test_a_smaller_learned_limit_is_kept_to(self):
        documents = [make_doc(slot(n), 30000) for n in range(40)] + [make_doc(HEAD, 35000, expect=3)]
        for limit in ({"documents": 10}, {"bytes": 300000}, {"documents": 3, "bytes": 270000}):
            with self.subTest(limit=limit):
                calls = sync_retired.plan_calls(documents, limit)
                self.assertEqual(self.check(calls, documents, limit), "normal")

    def test_one_document_a_call_sends_slices_first_and_the_head_last(self):
        documents = [make_doc(HEAD, 35000), make_doc(slot(1), 250000), make_doc(ENTRY, 300),
                     make_doc(slot(2), 10000, expect=5), make_doc(slot(3), 90000)]
        calls = sync_retired.plan_calls(documents, {"documents": 1})
        self.assertEqual(self.check(calls, documents, {"documents": 1}), "one document a call")
        self.assertEqual([call[0]["path"] for call in calls], [slot(1), slot(3), slot(2), ENTRY, HEAD])

    def test_when_the_reused_slots_do_not_fit_beside_the_head_each_document_goes_alone(self):
        documents = [make_doc(slot(n), 1000, expect=2) for n in range(4)] + [make_doc(slot(9), 1000),
                                                                             make_doc(HEAD, 1000, expect=6)]
        calls = sync_retired.plan_calls(documents, {"documents": 3})
        self.assertEqual(self.check(calls, documents, {"documents": 3}), "one document a call")
        self.assertEqual([call[0]["path"] for call in calls], [slot(9), slot(0), slot(1), slot(2), slot(3), HEAD])

    def test_the_engine_carries_one_planner_of_a_saves_calls(self):
        # C148: syncsteps held a second splitter of a save into calls (plan_calls, with
        # write_steps, call_bytes, room_beside_head and document_from_file around it) that
        # nothing in the engine called: syncpack.plan_save plans the calls, and syncsave
        # makes one write_step for each. The splitter is now a helper of these tests
        # (sync_retired), and the tests of its order in this class test that helper.
        for name in ("plan_calls", "write_steps", "call_bytes", "room_beside_head", "document_from_file"):
            self.assertFalse(hasattr(S, name), name)
        self.assertTrue(callable(S.write_step) and callable(S.call_limit) and callable(syncpack.plan_save))
        # What the removed room_beside_head worked out is the limit less the head: a call
        # that holds the head has room for 48 more documents.
        limit = S.call_limit()
        documents = [make_doc(slot(n), 1000) for n in range(60)] + [make_doc(HEAD, 35000, expect=4)]
        calls = sync_retired.plan_calls(documents)
        self.assertEqual((len(calls[-1]) - 1, limit["documents"] - 1), (48, 48))

    def test_a_plan_must_hold_one_head_of_one_record(self):
        bad = [
            [],
            [make_doc(slot(1), 10)],
            [make_doc(HEAD, 10), make_doc(HEAD, 10)],
            [make_doc(HEAD, 10), make_doc(syncids.head_path(OTHER_REC), 10)],
            [make_doc(HEAD, 10), make_doc(syncids.slot_path(OTHER_REC, "s123456789"), 10)],
            [make_doc(HEAD, 10), make_doc("other/abc/p/s1", 10)],
            [make_doc(HEAD, C.STORE_DOCUMENT_MAX_BYTES + 1)],
            [make_doc(HEAD, -1)],
            [dict(make_doc(HEAD, 10), bytes=None)],
            [dict(make_doc(HEAD, 10), expect_version=0)],
        ]
        for documents in bad:
            with self.subTest(documents=[item["path"] for item in documents]):
                with self.assertRaises(ValueError):
                    sync_retired.plan_calls(documents)

    def test_random_plans_keep_every_rule(self):
        rng = random.Random(11)
        for _ in range(400):
            documents = [make_doc(slot(n), rng.choice([rng.randrange(1, 250001), 250000]),
                                  expect=rng.choice([S.NEW, S.NEW, rng.randrange(1, 40)]))
                         for n in rng.sample(range(1000), rng.randrange(0, 90))]
            documents.append(make_doc(HEAD, rng.randrange(500, 200000),
                                      expect=rng.choice([S.NEW, rng.randrange(1, 99)])))
            if rng.random() < 0.3:
                documents.append(make_doc(ENTRY, rng.randrange(100, 1000)))
            rng.shuffle(documents)
            limit = rng.choice([None, {"documents": rng.randrange(1, 50)}, {"bytes": rng.randrange(1, 921600)},
                                {"documents": rng.randrange(1, 6), "bytes": rng.randrange(262144, 600000)}])
            calls = sync_retired.plan_calls(documents, limit)
            mode = self.check(calls, documents, limit)
            if mode == "normal":
                commit = [item["path"] for item in calls[-1]]
                for item in documents:
                    if item["expect_version"] != S.NEW or item["path"] == ENTRY:
                        self.assertIn(item["path"], commit)
            else:
                commit_group = [item for item in documents if item["expect_version"] != S.NEW
                                or item["path"] in (HEAD, ENTRY)]
                budget = S.call_limit(limit)
                self.assertTrue(len(commit_group) > budget["documents"]
                                or sync_retired.call_bytes(commit_group) > budget["bytes"] or budget["documents"] == 1)


class LimitsLearnedFromRefusals(unittest.TestCase):
    """Section 10: a surface that refuses a call for its size teaches a smaller limit, kept in
    link.json and used from then on, down to one document a call."""

    def test_a_stated_number_of_documents_is_taken(self):
        line = "too_many_documents: the call holds 12 documents, over 10 a call. Nothing was written."
        self.assertEqual(S.learn_limit(S.TOO_MANY_DOCUMENTS, 12, 900000, first_line=line),
                         {"documents": 10, "bytes": 921600})

    def test_without_a_stated_number_the_documents_are_halved(self):
        self.assertEqual(S.learn_limit(S.TOO_MANY_DOCUMENTS, 12, 900000), {"documents": 6, "bytes": 921600})
        self.assertEqual(S.learn_limit(S.TOO_MANY_DOCUMENTS, 3, 900000), {"documents": 1, "bytes": 921600})

    def test_a_stated_number_no_smaller_than_what_was_sent_is_not_believed(self):
        line = "too_many_documents: over 50 a call."
        self.assertEqual(S.learn_limit(S.TOO_MANY_DOCUMENTS, 12, 900000, first_line=line)["documents"], 6)

    def test_a_stated_byte_limit_is_taken(self):
        line = "too_large: the call holds 950,000 bytes of documents, over 600,000 bytes a call. Nothing was written."
        self.assertEqual(S.learn_limit(S.TOO_LARGE, 5, 950000, first_line=line), {"documents": 49, "bytes": 600000})
        line = "Payload too large: over 512 KiB per call"
        self.assertEqual(S.learn_limit(S.TOO_LARGE, 5, 950000, first_line=line)["bytes"], 512 * 1024)

    def test_without_a_stated_size_the_bytes_are_halved_down_to_one_document(self):
        self.assertEqual(S.learn_limit(S.TOO_LARGE, 5, 900000), {"documents": 49, "bytes": 450000})
        self.assertEqual(S.learn_limit(S.TOO_LARGE, 3, 400000)["bytes"], C.STORE_DOCUMENT_MAX_BYTES)

    def test_when_the_bytes_cannot_go_lower_fewer_documents_are_sent(self):
        limit = S.learn_limit(S.TOO_LARGE, 3, 250000)
        self.assertEqual(limit, {"documents": 2, "bytes": C.STORE_DOCUMENT_MAX_BYTES})

    def test_a_refused_call_of_one_document_leaves_nothing_smaller_to_try(self):
        self.assertIsNone(S.learn_limit(S.TOO_LARGE, 1, 250000))
        self.assertIsNone(S.learn_limit(S.TOO_MANY_DOCUMENTS, 1, 250000))

    def test_the_current_learned_limit_is_never_raised(self):
        limit = S.learn_limit(S.TOO_MANY_DOCUMENTS, 8, 100000, current={"documents": 8, "bytes": 300000})
        self.assertEqual(limit, {"documents": 4, "bytes": 300000})

    def test_only_refusals_about_size_teach_a_limit(self):
        for kind in (S.VERSION_CONFLICT, S.RATE, S.STORE_FULL, S.NO_ACCESS, S.UNKNOWN, "big"):
            with self.assertRaises(ValueError):
                S.learn_limit(kind, 5, 5000)
        with self.assertRaises(ValueError):
            S.learn_limit(S.TOO_LARGE, -1, 5000)

    def test_stated_limits_are_read_only_where_they_are_per_call(self):
        cases = {
            "over 10 a call": {"documents": 10},
            "at most 10 documents per call": {"documents": 10},
            "maximum of 8 files per request": {"documents": 8},
            "over 600,000 bytes a call": {"bytes": 600000},
            "exceeds 1 MiB per call": {"bytes": 1048576},
            "over 0.5 MB in one call": {"bytes": 500000},
            "Array must contain at most 50 element(s)": {},
            "the database would hold 25,001 documents, over its limit of 25,000 documents": {},
            "etta/x/p/s1 holds a document over 262,144 bytes: 300,000 bytes": {},
            "": {},
        }
        for line, expected in cases.items():
            with self.subTest(line=line):
                self.assertEqual(S.stated_call_limit(line), expected)

    def test_repeated_refusals_always_reach_a_plan_the_surface_takes_or_stop(self):
        rng = random.Random(23)
        for _ in range(150):
            true_documents = rng.choice([1, 2, 3, 7, 10, 25, 50])
            true_bytes = rng.choice([200000, 262144, 300000, 500000, 983040])
            documents = [make_doc(slot(n), rng.randrange(1000, 250001)) for n in range(rng.randrange(0, 60))]
            documents.append(make_doc(HEAD, rng.randrange(1000, 150000), expect=4))
            limit, rounds = None, 0
            while True:
                rounds += 1
                self.assertLess(rounds, 40)
                calls = sync_retired.plan_calls(documents, limit)
                refused = [call for call in calls if len(call) > true_documents or sync_retired.call_bytes(call) > true_bytes]
                if not refused:
                    break
                call = refused[0]
                kind = S.TOO_MANY_DOCUMENTS if len(call) > true_documents else S.TOO_LARGE
                learned = S.learn_limit(kind, len(call), sync_retired.call_bytes(call), limit)
                if learned is None:
                    # Only a lone document the surface cannot take ends the search.
                    self.assertEqual(len(call), 1)
                    self.assertGreater(sync_retired.call_bytes(call), true_bytes)
                    break
                before = S.call_limit(limit)
                self.assertTrue(learned["documents"] <= before["documents"] and learned["bytes"] <= before["bytes"])
                self.assertTrue(learned["documents"] < len(call) or learned["bytes"] < sync_retired.call_bytes(call))
                limit = learned


# --- refusals ------------------------------------------------------------------------------------------

class Refusals(unittest.TestCase):
    """Section 5.1: a refusal's first line is a version conflict, too large, too many
    documents, rate, store full, no access, or unknown."""

    def assertKinds(self, cases):
        for line, kind in cases:
            with self.subTest(line=line):
                self.assertEqual(S.classify_refusal(line), kind)

    def test_the_stand_in_stores_messages(self):
        self.assertKinds([
            (fake.INJECTED_MESSAGES[fake.REFUSED_RATE], S.RATE),
            (fake.INJECTED_MESSAGES[fake.REFUSED_QUOTA], S.STORE_FULL),
            (fake.INJECTED_MESSAGES[fake.REFUSED_TOO_LARGE], S.TOO_LARGE),
            (fake.INJECTED_MESSAGES[fake.REFUSED_TOO_MANY], S.TOO_MANY_DOCUMENTS),
            (fake.INJECTED_MESSAGES[fake.REFUSED_NO_ACCESS], S.NO_ACCESS),
            (fake.INJECTED_MESSAGES[fake.REFUSED_UNKNOWN], S.UNKNOWN),
            ("version_mismatch: etta/abcdefghij/p/head is at version 4, but the write expected version 3. "
             "Nothing was written.", S.VERSION_CONFLICT),
            ("version_mismatch: etta/abcdefghij already exists (version 1), and the write gave no ifVersion.",
             S.VERSION_CONFLICT),
            ("rate_limited: too many documents written in the last 2 seconds; wait and send the call again.", S.RATE),
            ("quota_exceeded: the database would hold 25,001 documents, over its limit of 25,000 documents.",
             S.STORE_FULL),
            ("too_large: etta/abcdefghij/p/s123456789 holds a document over 262,144 bytes: 300,000 bytes.",
             S.TOO_LARGE),
            ("artifact_not_found: there is no artifact 'x' that you can open.", S.NO_ACCESS),
            ("no_database: this artifact's published page declares no database.", S.NO_ACCESS),
            ("invalid_argument: file_path must be an absolute path, not 'a.json'.", S.UNKNOWN),
            ("file_not_found: /work/out/s1.json does not exist. Nothing was written.", S.UNKNOWN),
        ])

    def test_what_the_real_store_was_seen_to_say(self):
        self.assertKinds([
            ("version_mismatch (nothing was written)", S.VERSION_CONFLICT),
            ("The call holds a document over 256 KiB", S.TOO_LARGE),
        ])

    def test_codes_are_found_behind_a_prefix_in_any_letter_case_or_quotes(self):
        self.assertKinds([
            ("Error: version_mismatch: the head changed", S.VERSION_CONFLICT),
            ("MCP error -32603: RATE_LIMITED: slow down", S.RATE),
            ('"quota_exceeded: the database is full"', S.STORE_FULL),
            ("`permission_denied`", S.NO_ACCESS),
            ("  \n  too_many_documents: 60 documents\nsecond line about rate limits", S.TOO_MANY_DOCUMENTS),
        ])

    def test_http_statuses(self):
        self.assertKinds([
            ("Request failed with status code 409", S.VERSION_CONFLICT),
            ("HTTP 412", S.VERSION_CONFLICT),
            ("Request failed with status code 413", S.TOO_LARGE),
            ("HTTP 429", S.RATE),
            ("error 403", S.NO_ACCESS),
            ("status: 401", S.NO_ACCESS),
            ("HTTP 507", S.STORE_FULL),
            ("HTTP 500", S.UNKNOWN),
        ])

    def test_words_without_a_code(self):
        self.assertKinds([
            # C361: the bare word "conflict" no longer decides (this row was VERSION_CONFLICT). An
            # unknown refusal reads the head as well, which is what settles a real conflict.
            ("Conflict: the document was changed by someone else", S.UNKNOWN),
            ("Version conflict: the document was changed by someone else", S.VERSION_CONFLICT),
            ("The document already exists", S.VERSION_CONFLICT),
            ("You have hit the rate limit, try again in 30 seconds", S.RATE),
            ("Rate quota exceeded", S.RATE),
            ("Too many requests", S.RATE),
            ("Storage quota exceeded for this artifact", S.STORE_FULL),
            ("The database is full", S.STORE_FULL),
            ("Too many documents in one call", S.TOO_MANY_DOCUMENTS),
            ("files: Array must contain at most 50 element(s)", S.TOO_MANY_DOCUMENTS),
            ("Payload too large", S.TOO_LARGE),
            ("The request exceeds the size limit", S.TOO_LARGE),
            ("You do not have access to this artifact", S.NO_ACCESS),
            ("Forbidden", S.NO_ACCESS),
            ("This feature needs a paid plan", S.NO_ACCESS),
        ])

    def test_a_loose_word_alone_does_not_decide(self):
        # C361: these lines are made up, as most of the lines above are; each used to be read as
        # the kind its one loose word suggests, and the learner told a wrong reason.
        self.assertKinds([
            ("Stale session, please reload", S.UNKNOWN),
            ("Conflict with network policy", S.UNKNOWN),
            ("quota of 3 retries exceeded", S.UNKNOWN),
            ("The success rate of this tool is low right now", S.UNKNOWN),
            ("Storage quota reached", S.STORE_FULL),
            ("The quota of this database is used up", S.STORE_FULL),
            ("Rate quota exceeded", S.RATE),
        ])

    def test_anything_else_is_unknown(self):
        self.assertKinds([("", S.UNKNOWN), (None, S.UNKNOWN), ("   ", S.UNKNOWN), (42, S.UNKNOWN),
                          ("Something unexpected happened", S.UNKNOWN), ("internal_error", S.UNKNOWN)])

    def test_a_code_word_inside_a_file_path_decides_nothing(self):
        self.assertKinds([
            ("Could not write /work/out/too_large/s1.json: permission denied", S.NO_ACCESS),
            ("file_not_found: /work/rate_limited/s1.json does not exist", S.UNKNOWN),
        ])
        self.assertIsNone(S.refusal_code("Could not read /x/version_mismatch.json"))

    def test_the_code_is_reported_for_cases_the_kind_does_not_separate(self):
        self.assertEqual(S.refusal_code("file_not_found: /work/out/s1.json does not exist."), "file_not_found")
        self.assertEqual(S.refusal_code("Error: version_mismatch: x"), "version_mismatch")
        self.assertIsNone(S.refusal_code("Forbidden"))

    def test_every_kind_has_plain_words(self):
        self.assertEqual(set(S.REFUSAL_WORDS), set(S.REFUSAL_KINDS))
        self.assertEqual(len(S.REFUSAL_KINDS), 7)
        for kind, words in S.REFUSAL_WORDS.items():
            self.assertNotIn("_", words, kind)
            self.assertEqual(words, words.strip())


# --- saved files -----------------------------------------------------------------------------------

def slice_data(rec=REC, **fields):
    data = {"etta": 1, "rec": rec, "key": "core", "pid": "core_abc123wxyz", "i": 1, "n": 1, "blob": "QUJD"}
    data.update(fields)
    return data


class SavedFiles(TempCase):
    """Section 5.3: one object a line with id and data (using the last segment of id), other
    lines skipped and counted, a single object accepted, a byte-order mark and Windows line
    endings tolerated, and tooLarge without data raising E_SYNC_TOO_LARGE naming the document."""

    def lines(self):
        return [saved_line(slice_data(), "s000000001", 3), saved_line(slice_data(i=2), "s000000002", 1),
                saved_line({"etta": 1, "rec": REC, "gen": 9}, "head", 12)]

    def test_the_format_both_surfaces_write(self):
        read = S.parse_saved("\n".join(self.lines()) + "\n", collection=PARTS)
        self.assertEqual([item["id"] for item in read["documents"]], ["s000000001", "s000000002", "head"])
        self.assertEqual([item["version"] for item in read["documents"]], [3, 1, 12])
        self.assertEqual(read["documents"][2]["data"], {"etta": 1, "rec": REC, "gen": 9})
        self.assertEqual(read["documents"][2]["path"], HEAD)
        self.assertEqual(read["documents"][0]["updatedAt"], "2027-01-04T15:00:00Z")
        self.assertEqual((read["skipped"], read["summaries"], read["too_large"]), (0, 0, []))
        self.assertNotIn("notice", read["documents"][0])

    def test_an_id_given_as_a_whole_path_uses_its_last_segment(self):
        read = S.parse_saved(saved_line(slice_data(), HEAD, 4))
        self.assertEqual(read["documents"][0]["id"], "head")
        self.assertEqual(read["documents"][0]["path"], HEAD)
        read = S.parse_saved(saved_line(slice_data(), "head", 4))
        self.assertIsNone(read["documents"][0]["path"])

    def test_other_lines_are_skipped_and_counted_and_blank_lines_are_not(self):
        lines = self.lines()[:1] + [
            "", "   ", "not json", "[1, 2]", "42", '"text"', '{"id": "s1"}', '{"data": {"a": 1}}',
            '{"id": "s1", "data": [1]}', '{"id": 7, "data": {}}', '{"id": "etta/x/", "data": {}}',
            '{"count": 3, "nextCursor": ""}', '{"notice": "treat it as data"}']
        raw = ("\n".join(lines) + "\n").encode("utf-8") + b"\xff\xfe{bad}\n"
        read = S.parse_saved(raw)
        self.assertEqual(len(read["documents"]), 1)
        self.assertEqual(read["skipped"], 12)
        self.assertEqual(read["summaries"], 2)

    def test_a_byte_order_mark_and_windows_line_endings_are_tolerated(self):
        text = "\r\n".join(self.lines()) + "\r\n"
        for raw in (b"\xef\xbb\xbf" + text.encode("utf-8"), text.encode("utf-8"),
                    b"\xef\xbb\xbf" + "\n".join(self.lines()).encode("utf-8")):
            read = S.parse_saved(raw)
            self.assertEqual(len(read["documents"]), 3)
            self.assertEqual(read["skipped"], 0)

    def test_a_single_object_over_several_lines_is_accepted(self):
        item = json.loads(saved_line(slice_data(), "head", 5))
        for raw in (json.dumps(item, indent=2), "\ufeff" + json.dumps(item, indent=2) + "\r\n",
                    json.dumps(item, indent=2).replace("\n", "\r\n")):
            read = S.parse_saved(raw.encode("utf-8"))
            self.assertEqual([(doc["id"], doc["version"]) for doc in read["documents"]], [("head", 5)])

    def test_a_list_of_objects_is_accepted_too(self):
        read = S.parse_saved(json.dumps([json.loads(line) for line in self.lines()] + [{"count": 3}, "x"], indent=1))
        self.assertEqual(len(read["documents"]), 3)
        self.assertEqual((read["skipped"], read["summaries"]), (2, 1))

    def test_a_line_separator_inside_text_does_not_end_the_line(self):
        data = slice_data(note="before\u2028after\u2029end\x85")
        read = S.parse_saved(saved_line(data, "s000000001") + "\n" + saved_line(slice_data(), "s000000002"))
        self.assertEqual(len(read["documents"]), 2)
        self.assertEqual(read["documents"][0]["data"]["note"], "before\u2028after\u2029end\x85")

    def test_versions_are_whole_numbers_or_none(self):
        cases = [(3, 3), (3.0, 3), (True, None), ("3", None), (0, None), (-1, None), (2.5, None), (None, None)]
        for given, expected in cases:
            item = {"id": "head", "data": {"rec": REC}, "version": given}
            self.assertEqual(S.parse_saved(json.dumps(item))["documents"][0]["version"], expected, given)

    def test_a_document_too_large_for_a_listing_is_named_so_it_can_be_read_alone(self):
        raw = "\n".join([self.lines()[0], saved_line(None, "s000000009", 2) .replace('"id"', '"tooLarge":true,"id"')])
        with self.assertRaises(EttaError) as caught:
            S.parse_saved(raw, name="/tmp/page-1.txt", collection=PARTS)
        error = caught.exception
        self.assertEqual(error.code, "E_SYNC_TOO_LARGE")
        self.assertIn(PARTS + "/s000000009", error.message)
        self.assertIn("/tmp/page-1.txt", error.message)
        self.assertIn("get", error.fix)
        self.assertEqual(error.documents, [PARTS + "/s000000009"])

    def test_every_document_too_large_is_named(self):
        lines = ['{"id": "%s", "tooLarge": true, "version": 1}' % name for name in ("s000000001", "s000000002")]
        with self.assertRaises(EttaError) as caught:
            S.parse_saved("\n".join(lines), collection=PARTS)
        self.assertEqual(caught.exception.documents, [PARTS + "/s000000001", PARTS + "/s000000002"])
        self.assertIn(" and ", caught.exception.message)
        with self.assertRaises(EttaError) as caught:
            S.parse_saved(lines[0])
        self.assertEqual(caught.exception.documents, ["s000000001"])

    def test_documents_too_large_can_be_returned_instead(self):
        raw = "\n".join([self.lines()[0], '{"id": "s000000009", "tooLarge": true, "version": 2}'])
        read = S.parse_saved(raw, collection=PARTS, allow_too_large=True)
        self.assertEqual(read["too_large"], [PARTS + "/s000000009"])
        self.assertEqual(len(read["documents"]), 1)

    def test_too_large_with_its_data_is_an_ordinary_document(self):
        read = S.parse_saved('{"id": "s1", "tooLarge": true, "data": {"rec": "%s"}, "version": 2}' % REC)
        self.assertEqual(len(read["documents"]), 1)
        self.assertEqual(read["too_large"], [])

    def test_an_empty_file_holds_nothing(self):
        for raw in (b"", b"\xef\xbb\xbf", b"\n\r\n"):
            self.assertEqual(S.parse_saved(raw)["documents"], [])

    def test_reading_a_saved_file(self):
        path = self.write("saved/page.txt", "\n".join(self.lines()))
        read = S.read_saved(path, collection=PARTS)
        self.assertEqual(read["file"], os.path.abspath(path))
        self.assertEqual(read["bytes"], os.path.getsize(path))
        self.assertEqual(len(read["documents"]), 3)

    def test_a_saved_file_that_cannot_be_read(self):
        missing = os.path.join(self.tmp, "gone.txt")
        with self.assertRaises(EttaError) as caught:
            S.read_saved(missing)
        self.assertEqual(caught.exception.code, "E_BAD_FILE")
        self.assertIn(missing, caught.exception.message)
        self.assertTrue(caught.exception.fix)
        with self.assertRaises(EttaError):
            S.read_saved(self.tmp)               # a folder
        with self.assertRaises(ValueError):
            S.read_saved("")

    def test_bad_arguments(self):
        with self.assertRaises(ValueError):
            S.parse_saved(None)
        with self.assertRaises(ValueError):
            S.parse_saved(b"", collection=HEAD)

    def test_the_newest_of_each_document_wins(self):
        first = S.parse_saved("\n".join([saved_line(slice_data(i=1), "s000000001", 3),
                                         saved_line(slice_data(i=1), "head", 7)]))
        second = S.parse_saved("\n".join([saved_line(slice_data(i=2), "s000000001", 2),
                                          saved_line(slice_data(i=3), "head", 8),
                                          saved_line(slice_data(i=4), "s000000002", 1)]))
        newest = S.newest_by_id([first, second])
        self.assertEqual({name: doc["version"] for name, doc in newest.items()},
                         {"s000000001": 3, "head": 8, "s000000002": 1})
        self.assertEqual(S.newest_by_id(first)["head"]["version"], 7)


class RemovingUsedFiles(TempCase):
    """Section 5.3: a fully used file is removed only when every line in it belonged to this
    record, and the outcome is reported as inputs_removed or inputs_kept with the reason; it
    never fails."""

    def saved(self, name, lines):
        path = self.write(os.path.join("tool-results", name), "\n".join(lines) + "\n")
        return S.read_saved(path, collection=PARTS, allow_too_large=True)

    def own(self, name="page.txt", extra=()):
        return self.saved(name, [saved_line(slice_data(), "s000000001", 2), saved_line(slice_data(), "head", 5)]
                          + list(extra))

    def test_a_file_of_this_records_documents_is_removed(self):
        read = self.own()
        outcome = S.remove_used(read, REC)
        self.assertEqual(outcome, {"inputs_removed": [read["file"]], "inputs_kept": []})
        self.assertFalse(os.path.exists(read["file"]))

    def test_the_tools_summary_lines_do_not_keep_a_file(self):
        read = self.own(extra=['{"count": 2, "nextCursor": ""}'])
        self.assertEqual(S.remove_used(read, REC)["inputs_removed"], [read["file"]])

    def test_a_file_holding_another_records_documents_is_kept(self):
        read = self.own(extra=[saved_line(slice_data(rec=OTHER_REC), "s000000003", 1)])
        outcome = S.remove_used(read, REC)
        self.assertEqual(outcome["inputs_removed"], [])
        self.assertEqual(outcome["inputs_kept"][0]["file"], read["file"])
        self.assertIn("another record", outcome["inputs_kept"][0]["reason"])
        self.assertTrue(os.path.exists(read["file"]))

    def test_a_listing_of_every_learner_is_kept(self):
        read = self.saved("learners.txt", [saved_line({"rec": REC, "name": "Sam"}, REC),
                                           saved_line({"rec": OTHER_REC, "name": "Alex"}, OTHER_REC)])
        self.assertEqual(S.remove_used(read, REC)["inputs_removed"], [])

    def test_a_document_that_names_no_record_keeps_the_file(self):
        read = self.own(extra=[saved_line({"etta": 1}, "s000000004", 1)])
        self.assertIn("of none", S.remove_used(read, REC)["inputs_kept"][0]["reason"])

    def test_a_line_that_is_not_a_document_keeps_the_file(self):
        read = self.own(extra=["the learner's own words"])
        reason = S.remove_used(read, REC)["inputs_kept"][0]["reason"]
        self.assertEqual(reason, "it holds 1 line that is not a document from the store")
        read = self.own(name="two.txt", extra=["one", "two"])
        self.assertEqual(S.remove_used(read, REC)["inputs_kept"][0]["reason"],
                         "it holds 2 lines that are not documents from the store")

    def test_a_file_without_documents_is_kept(self):
        read = self.saved("empty.txt", ['{"count": 0, "nextCursor": ""}'])
        self.assertEqual(S.remove_used(read, REC)["inputs_kept"][0]["reason"], "it holds no documents of this record")

    def test_a_file_the_store_left_a_document_out_of_is_kept(self):
        read = self.own(extra=['{"id": "s000000009", "tooLarge": true, "version": 2}'])
        self.assertIn("left a document out", S.remove_used(read, REC)["inputs_kept"][0]["reason"])

    def test_nothing_inside_the_learners_folder_is_removed(self):
        home = os.path.join(self.tmp, "Etta")
        path = self.write(os.path.join("Etta", "page.txt"), saved_line(slice_data(), "head", 5))
        read = S.read_saved(path)
        outcome = S.remove_used(read, REC, keep_inside=[home])
        self.assertEqual(outcome["inputs_removed"], [])
        self.assertIn("where Etta never removes anything", outcome["inputs_kept"][0]["reason"])
        self.assertTrue(os.path.exists(path))

    def test_nothing_inside_the_skills_folder_is_removed(self):
        read = self.own()
        with mock.patch.object(S, "_SKILL_DIR", os.path.dirname(read["file"])):
            outcome = S.remove_used(read, REC)
        self.assertEqual(outcome["inputs_removed"], [])
        self.assertTrue(os.path.exists(read["file"]))

    def test_the_skills_folder_is_the_one_holding_the_engine(self):
        self.assertEqual(os.path.realpath(S._SKILL_DIR), os.path.realpath(_paths.SKILL_DIR))

    def test_a_file_that_changed_after_it_was_read_is_kept(self):
        read = self.own()
        with open(read["file"], "a") as handle:
            handle.write("\n")
        self.assertEqual(S.remove_used(read, REC)["inputs_kept"][0]["reason"], "it changed after it was read")

    @unittest.skipIf(not hasattr(os, "symlink"), "this system has no links")
    def test_a_link_is_not_removed_and_what_it_points_to_is_untouched(self):
        read = self.own()
        link = os.path.join(self.tmp, "link.txt")
        try:
            os.symlink(read["file"], link)
        except OSError:
            self.skipTest("this system does not allow links here")
        linked = dict(read, file=link)
        self.assertEqual(S.remove_used(linked, REC)["inputs_kept"][0]["reason"], "it is a link, not a plain file")
        self.assertTrue(os.path.exists(read["file"]))

    def test_a_file_already_gone_is_reported_not_raised(self):
        read = self.own()
        os.remove(read["file"])
        self.assertEqual(S.remove_used(read, REC),
                         {"inputs_removed": [],
                          "inputs_kept": [{"file": read["file"], "reason": "it was no longer there"}]})

    def test_a_surface_that_forbids_removing_never_fails_the_step(self):
        read = self.own()
        with mock.patch.object(S.os, "remove", side_effect=PermissionError(1, "Operation not permitted")):
            outcome = S.remove_used(read, REC)
        self.assertEqual(outcome["inputs_removed"], [])
        self.assertEqual(outcome["inputs_kept"],
                         [{"file": read["file"], "reason": "this system did not allow it to be removed "
                                                           "(Operation not permitted)"}])
        self.assertTrue(os.path.exists(read["file"]))

    def test_several_files_at_once_each_once(self):
        first, second = self.own("one.txt"), self.own("two.txt", extra=["stray"])
        outcome = S.remove_used([first, second, first, {"file": None}], REC)
        self.assertEqual(outcome["inputs_removed"], [first["file"]])
        self.assertEqual([item["file"] for item in outcome["inputs_kept"]], [second["file"]])

    def test_bad_arguments_are_refused(self):
        read = self.own()
        for rec in ("ABCDEFGHIJ", "abc", None):
            with self.assertRaises(ValueError):
                S.remove_used(read, rec)
        with self.assertRaises(ValueError):
            S.remove_used("page.txt", REC)
        with self.assertRaises(ValueError):
            S.remove_used(read, REC, keep_inside=self.tmp)
        self.assertTrue(os.path.exists(read["file"]))


# --- on the stand-in store -------------------------------------------------------------------------

class OnTheStandInStore(TempCase):
    """The printed steps carried out as a tutor would: Claude Code's tool and arguments exactly as
    printed, or the generic form as a chat's tool would make it."""

    def setUp(self):
        TempCase.setUp(self)
        self.store = fake.FakeStore()
        self.addCleanup(self.store.close)
        self.rng = random.Random(3)

    def document(self, path, data, expect):
        raw = json.dumps(data, separators=(",", ":"), sort_keys=True).encode("utf-8")
        name = path.replace("/", "_") + "-%d.json" % self.rng.randrange(10 ** 9)
        return S.planned_document(path, self.write(os.path.join("out", name), raw), expect, raw)

    def first_save(self, slices=12, size=200000):
        slots = [syncids.new_slot_id(self.rng) for _ in range(slices)]
        documents = [self.document(syncids.slot_path(REC, name), slice_data(i=n + 1, blob="x" * size), S.NEW)
                     for n, name in enumerate(slots)]
        documents.append(self.document(ENTRY, {"rec": REC, "name": "Sam"}, S.NEW))
        documents.append(self.document(HEAD, {"etta": 1, "rec": REC, "gen": 1, "slots": slots}, S.NEW))
        return slots, documents

    def test_a_first_save_lands_whole_by_claude_codes_tool(self):
        slots, documents = self.first_save()
        steps = sync_retired.write_steps(SLUG, documents)
        self.assertGreater(len(steps), 1)
        for step in steps:
            reply = self.store.run_code_step(step)
            self.assertTrue(reply["ok"])
        self.assertEqual(fake.version_of(reply, HEAD), 1)
        held = self.store.documents(PARTS + "/")
        self.assertEqual(len(held), len(slots) + 1)
        for item in documents:
            with open(item["from_file"], "rb") as handle:
                self.assertEqual(self.store.document(item["path"])["data"], json.loads(handle.read().decode("utf-8")))

    def test_the_same_save_lands_by_the_generic_form(self):
        phone = self.store.surface("phone")
        _, documents = self.first_save(slices=5)
        for step in sync_retired.write_steps(SLUG, documents):
            phone.run_generic_step(S.for_surface(step, "chat"))
        self.assertEqual(self.store.document(HEAD)["version"], 1)

    def test_a_save_on_top_expects_the_versions_it_read(self):
        slots, documents = self.first_save(slices=3)
        for step in sync_retired.write_steps(SLUG, documents):
            self.store.run_code_step(step)
        again = [self.document(syncids.slot_path(REC, slots[0]), slice_data(i=9), 1),
                 self.document(HEAD, {"etta": 1, "rec": REC, "gen": 2}, 1)]
        reply = self.store.run_code_step(S.write_step(SLUG, again))
        self.assertEqual(fake.version_of(reply, HEAD), 2)
        stale = [self.document(HEAD, {"etta": 1, "rec": REC, "gen": 2, "other": True}, 1)]
        with self.assertRaises(fake.StoreRefused) as caught:
            self.store.run_code_step(S.write_step(SLUG, stale))
        self.assertEqual(S.classify_refusal(caught.exception.first_line), S.VERSION_CONFLICT)

    def test_a_first_save_when_another_device_made_the_record_is_a_conflict(self):
        _, documents = self.first_save(slices=1)
        self.store.run_code_step(S.write_step(SLUG, documents))
        _, again = self.first_save(slices=1)
        with self.assertRaises(fake.StoreRefused) as caught:
            self.store.run_code_step(S.write_step(SLUG, again))
        self.assertEqual(S.classify_refusal(caught.exception.first_line), S.VERSION_CONFLICT)

    def test_a_lost_reply_resent_under_the_same_key_gives_the_first_result(self):
        _, documents = self.first_save(slices=1)
        step = S.write_step(SLUG, documents)
        self.store.default.lose_reply()
        with self.assertRaises(fake.ReplyLost):
            self.store.run_code_step(step)
        reply = self.store.run_code_step(step)
        self.assertEqual(fake.version_of(reply, HEAD), 1)
        self.assertEqual(self.store.calls(outcome="repeated")[0]["retry_key"], step["retry_key"])

    def test_a_listing_read_page_by_page_finds_every_document(self):
        slots, documents = self.first_save(slices=14)
        for step in sync_retired.write_steps(SLUG, documents):
            self.store.run_code_step(step)
        reads, cursor, pages = [], None, 0
        while True:
            pages += 1
            reply = self.store.run_code_step(S.list_step(SLUG, PARTS, cursor=cursor))
            reads.append(S.read_saved(reply["file"], collection=PARTS))
            cursor = reply["nextCursor"] or None
            if cursor is None:
                break
        self.assertGreater(pages, 1)                       # 14 slices of 200 KB come in pages of about 2.5 MB
        newest = S.newest_by_id(reads)
        self.assertEqual(set(newest), set(slots) | {"head"})
        self.assertEqual(newest["head"]["version"], 1)
        self.assertEqual(newest["head"]["path"], HEAD)
        outcome = S.remove_used(reads, REC)
        self.assertEqual(len(outcome["inputs_removed"]), pages)
        self.assertEqual(outcome["inputs_kept"], [])

    def test_a_listing_of_learners_is_read_and_its_file_kept(self):
        _, documents = self.first_save(slices=1)
        self.store.run_code_step(S.write_step(SLUG, documents))
        self.store.put_document(syncids.entry_path(OTHER_REC), {"rec": OTHER_REC, "name": "Alex"})
        reply = self.store.run_code_step(S.list_step(SLUG, "etta"))
        read = S.read_saved(reply["file"], collection="etta")
        self.assertEqual(sorted(item["id"] for item in read["documents"]), sorted([REC, OTHER_REC]))
        self.assertEqual(S.remove_used(read, REC)["inputs_removed"], [])

    def test_reads_by_part_id_in_groups_of_thirty_are_all_taken(self):
        pids = ["core_%06x%s" % (n, "abcd") for n in range(65)]
        self.store.put_documents(dict((syncids.slot_path(REC, "s%09d" % n), slice_data(pid=pid))
                                      for n, pid in enumerate(pids)))
        found = []
        for step in S.query_steps(SLUG, PARTS, "pid", pids):
            reply = self.store.run_code_step(step)
            found.extend(item["data"]["pid"] for item in S.read_saved(reply["file"])["documents"])
            chat = self.store.surface("chat-%d" % len(found))
            chat_reply = chat.run_generic_step(S.for_surface(step, "chat"))
            self.assertEqual(chat_reply["count"], reply["count"])
        self.assertEqual(sorted(found), sorted(pids))

    def test_a_get_of_a_missing_document_saves_nothing(self):
        reply = self.store.run_code_step(S.get_step(SLUG, HEAD))
        self.assertEqual(reply, {"exists": False})

    def test_every_way_a_surface_saves_a_read_parses_the_same(self):
        _, documents = self.first_save(slices=3, size=1000)
        for step in sync_retired.write_steps(SLUG, documents):
            self.store.run_code_step(step)
        styles = [{}, {"bom": True}, {"crlf": True}, {"bom": True, "crlf": True}, {"notice": False},
                  {"summary_line": True}, {"ids": "path"}, {"single_object": True}]
        expected = None
        for number, style in enumerate(styles):
            surface = self.store.surface("style-%d" % number, saved_style=style)
            listing = S.read_saved(surface.run_code_step(S.list_step(SLUG, PARTS))["file"], collection=PARTS)
            got = sorted((item["id"], item["path"], item["version"]) for item in listing["documents"])
            expected = expected or got
            self.assertEqual(got, expected, style)
            head = S.read_saved(surface.run_code_step(S.get_step(SLUG, HEAD))["file"], collection=PARTS)
            self.assertEqual([(item["id"], item["version"]) for item in head["documents"]], [("head", 1)], style)
            self.assertEqual(head["documents"][0]["data"]["rec"], REC)
            outcome = S.remove_used([listing, head], REC)
            self.assertEqual(outcome["inputs_kept"], [], style)

    def test_a_document_too_large_for_a_listing_is_named_and_then_read_alone(self):
        slots, documents = self.first_save(slices=2, size=1000)
        for step in sync_retired.write_steps(SLUG, documents):
            self.store.run_code_step(step)
        big = syncids.slot_path(REC, slots[1])
        self.store.mark_too_large(big)
        reply = self.store.run_code_step(S.list_step(SLUG, PARTS))
        with self.assertRaises(EttaError) as caught:
            S.read_saved(reply["file"], collection=PARTS)
        self.assertEqual(caught.exception.documents, [big])
        alone = self.store.run_code_step(S.get_step(SLUG, caught.exception.documents[0]))
        self.assertEqual(S.read_saved(alone["file"])["documents"][0]["id"], slots[1])

    def test_each_refusal_the_store_can_make_is_classified(self):
        expected = {fake.REFUSED_RATE: S.RATE, fake.REFUSED_QUOTA: S.STORE_FULL, fake.REFUSED_TOO_LARGE: S.TOO_LARGE,
                    fake.REFUSED_TOO_MANY: S.TOO_MANY_DOCUMENTS, fake.REFUSED_NO_ACCESS: S.NO_ACCESS,
                    fake.REFUSED_UNKNOWN: S.UNKNOWN}
        _, documents = self.first_save(slices=1)
        step = S.write_step(SLUG, documents)
        for kind, ours in expected.items():
            self.store.default.refuse(kind)
            with self.assertRaises(fake.StoreRefused) as caught:
                self.store.run_code_step(step)
            self.assertEqual(S.classify_refusal(caught.exception.first_line), ours, kind)

    def test_a_surface_with_smaller_calls_teaches_a_limit_the_next_plan_keeps(self):
        cases = (({"call_documents": 10}, 30, 1000), ({"call_bytes": 500000}, 12, 200000),
                 ({"call_documents": 1}, 4, 1000))
        for options, slices, size in cases:
            with self.subTest(options=options):
                store = fake.FakeStore()
                self.addCleanup(store.close)
                surface = store.surface("small", **options)
                _, documents = self.first_save(slices=slices, size=size)
                limit, refusals = None, 0
                while True:
                    steps = sync_retired.write_steps(SLUG, documents, limit)
                    try:
                        for step in steps:
                            surface.run_code_step(step)
                        break
                    except fake.StoreRefused as refusal:
                        refusals += 1
                        self.assertLess(refusals, 12)
                        kind = S.classify_refusal(refusal.first_line)
                        self.assertIn(kind, (S.TOO_LARGE, S.TOO_MANY_DOCUMENTS))
                        refused = steps[[s["retry_key"] for s in steps].index(store.log[-1]["retry_key"])]
                        sent = [item for item in documents
                                if item["path"] in set(d["path"] for d in refused["documents"])]
                        limit = S.learn_limit(kind, len(sent), sync_retired.call_bytes(sent), limit, refusal.first_line)
                        self.assertIsNotNone(limit)
                        # A new plan writes fresh slots: what the refused plan wrote is left as strays.
                        _, documents = self.first_save(slices=slices, size=size)
                        store.remove_document(HEAD)
                        store.remove_document(ENTRY)
                self.assertGreaterEqual(refusals, 1)
                self.assertEqual(store.document(HEAD)["version"], 1)


if __name__ == "__main__":
    unittest.main()
