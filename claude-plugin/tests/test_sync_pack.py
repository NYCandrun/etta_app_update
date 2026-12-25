"""Tests for the pack format of the shared learner record (docs/design/SYNC.md, sections 2.3 to
2.6, the parts of 3.2 the first build applies, and the pack format tests of section 11.1):

  - a part's files pack into one stream, with the index inside it, and come back identical;
  - the stream is cut so that every slot document, measured exactly as it is written, is at
    most SLICE_MAX_BYTES, and slot documents carry exactly the fields of section 2.3;
  - unpacking checks everything, and every kind of damage is caught;
  - a "loose" part and the deleted-path lists are applied last;
  - the head holds only whole numbers and text, and its checksum survives the store's doubles;
  - the slot arithmetic of a save: which slots are reused, which are new, what goes free,
    which cores are kept, and which stray documents may be adopted;
  - the zlib fallback where Python has no lzma.

The store itself is modeled here by a dictionary of documents and versions (ModelStore), so
these tests depend on nothing but the pack format.
"""

import base64
import datetime
import hashlib
import json
import lzma
import os
import random
import shutil
import sys
import tempfile
import unittest
import zlib
from unittest import mock

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import constants as C  # noqa: E402
from ettalib import partkeys, syncids, syncpack  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

import sync_retired  # noqa: E402

CREATED = "2025-12-22T09:00:00Z"
LEARNER = {"created_at": CREATED, "name": "Sam"}
REC = syncids.record_id(CREATED)
TIP = "a" * 64
BIG_TIME = 1766400000123456789          # nanoseconds: more than a double holds exactly

WORDS = ("energy momentum vector integral derivative limit matrix triangle velocity force mass "
         "gradient series convergence probability sample mean variance equation function graph "
         "slope intercept angle radius circle sine cosine tangent proof lemma theorem").split()


def text_of(rng, count):
    return " ".join(rng.choice(WORDS) for _ in range(count)).encode("utf-8")


def noise(rng, size):
    """`size` random bytes, which do not compress."""
    return rng.getrandbits(8 * size).to_bytes(size, "little") if size else b""


def file_item(path, data, mtime=BIG_TIME):
    return {"path": path, "data": data, "mtime_ns": mtime}


def unpacked_stream(stream):
    """(index, the bytes after it) of a stream, decoded by hand."""
    blob = base64.b64decode(stream["text"])
    raw = lzma.decompress(blob) if stream["codec"] == "xz" else zlib.decompress(blob)
    end = raw.index(b"\n")
    return json.loads(raw[:end].decode("ascii")), raw[end + 1:]


def doubles(text):
    """A document as the store gives it back: every number a double."""
    return json.loads(text, parse_int=float)


def store_size(doc):
    """A document's size as the store counts it: JSON without white space, in UTF-8."""
    return len(json.dumps(doc, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))


class ModelStore(object):
    """Documents and versions, as the store keeps them: versions start at 1 and rise by 1; a
    write without an expected version creates a document and is refused on one that exists;
    a call is made whole or not at all."""

    def __init__(self):
        self.docs = {}

    def commit(self, plan, calls=None):
        """Make a plan's calls (or only the first `calls` of them). Returns the head's version
        once the commit call is made, else None."""
        writes = {}
        for item in plan["slots"]:
            writes[item["path"]] = (item["text"], item["expect"])
        if plan["entry"] is not None:
            writes[plan["entry_path"]] = (plan["entry_text"], None)
        writes[plan["head_path"]] = (plan["head_text"], plan["head_expect"])
        version = None
        for call in plan["calls"][:calls]:
            for path in call:
                text, expect = writes[path]
                current = self.docs.get(path)
                if expect is None:
                    assert current is None, "a create-only write to %s, which exists" % path
                else:
                    assert current is not None and current[0] == expect, \
                        "%s expected version %s, the store holds %s" % (path, expect, current and current[0])
            for path in call:
                text, _ = writes[path]
                current = self.docs.get(path)
                self.docs[path] = ((current[0] if current else 0) + 1, text)
            if plan["head_path"] in call:
                version = self.docs[plan["head_path"]][0]
        return version

    def listing(self, rec=REC):
        """{document id: (version, data)} under etta/<record id>/p, numbers read as doubles."""
        prefix = syncids.parts_collection(rec) + "/"
        return {path[len(prefix):]: (version, doubles(text)) for path, (version, text) in self.docs.items()
                if path.startswith(prefix)}

    def head(self, rec=REC):
        version, text = self.docs[syncids.head_path(rec)]
        return syncpack.read_head(doubles(text), rec=rec, created_at=CREATED), version

    def slot_docs(self, rec=REC):
        return {name: data for name, (_, data) in self.listing(rec).items() if syncids.is_slot_id(name)}


def plan(base_head, base_version, streams, rng, day="2026-12-20", **extra):
    saved_at = extra.pop("saved_at", day + "T10:00:00Z")
    seq = extra.pop("seq", 1 if base_head is None else base_head["seq"] + 1)
    return syncpack.plan_save(base_head, base_version, streams, REC, LEARNER, syncpack.new_plan_id(rng),
                              "device1", saved_at, seq, TIP, day=day, rng=rng, **extra)


def write_folder(home, files):
    for item in files:
        path = os.path.join(home, *item["path"].split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(item["data"])
        os.utime(path, ns=(int(item["mtime_ns"]), int(item["mtime_ns"])))


def folder_files(home):
    """{relative path: (bytes, mtime_ns)} of every file under a folder."""
    out = {}
    for base, _, names in os.walk(home):
        for name in names:
            path = os.path.join(base, name)
            rel = os.path.relpath(path, home).replace(os.sep, "/")
            with open(path, "rb") as handle:
                out[rel] = (handle.read(), os.stat(path).st_mtime_ns)
    return out


def generated_year(rng):
    """The files of a year's Etta folder: studying about every other day with two quizzes a
    sitting, lessons in three subjects, two projects, charts, the views, an import's archive,
    other files, and the folders that are never carried (backups/ and exports/)."""
    files = []
    start = datetime.date(2025, 12, 22)
    clock = 1766390400 * 10 ** 9

    def add(path, data):
        files.append(file_item(path, data, clock + rng.randrange(10 ** 9)))

    seq = 0
    for offset in range(365):
        day = start + datetime.timedelta(days=offset)
        clock = (1766390400 + offset * 86400) * 10 ** 9
        if rng.random() < 0.5:
            continue
        lines = []
        for number in range(2):
            seq += 3
            quiz = "q-%s-%02d0000-alg_%03d" % (day.strftime("%Y%m%d"), 10 + number, rng.randrange(1, 200))
            folder = "quizzes/%s/" % day.strftime("%Y-%m")
            add(folder + quiz + ".json", b'{"questions": "' + text_of(rng, 120) + b'"}')
            add(folder + quiz + ".md", b"# Quiz\n\n" + text_of(rng, 160))
            if rng.random() < 0.2:
                add("charts/%s-1.svg" % quiz, b"<svg>" + text_of(rng, 40) + b"</svg>")
            lines.append(json.dumps({"seq": seq, "type": "quiz_record", "quiz": quiz}))
        add("history/%s/%s.jsonl" % (day.strftime("%Y-%m"), day.isoformat()), ("\n".join(lines) + "\n").encode())
    for subject in ("algebra", "mechanics", "probability"):
        for number in range(6):
            add("lessons/%s/lesson-%02d.md" % (subject, number), text_of(rng, 200))
    for project in ("alg_proj_01", "phy_proj_02"):
        add("projects/%s/brief.md" % project, text_of(rng, 100))
        add("projects/%s/photo.jpg" % project, noise(rng, 20000))
    add("charts/my-drawing.svg", b"<svg>" + text_of(rng, 50) + b"</svg>")
    add("dashboard.html", b"<html>" + text_of(rng, 400) + b"</html>")
    add("PROGRESS.md", text_of(rng, 150))
    state = b'{"concepts": "' + text_of(rng, 3000) + b'"}'
    add("state.json", state)
    add("state.json.bak", state[:-40] + b'"}')
    add("etta.json", b'{"etta": true}')
    add("pending/quiz-sealed.json", text_of(rng, 80))
    add("archive/history.jsonl", text_of(rng, 100))
    add("notes from the learner.txt", text_of(rng, 30))
    add("backups/state-2026-12-19.json", state)
    add("exports/etta-export-2026-12-19.zip", b"PK not carried")
    return files


class TempFolder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-pack-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.rng = random.Random(20261221)

    def folder(self, name, files=()):
        home = os.path.join(self.tmp, name)
        os.makedirs(home, exist_ok=True)
        write_folder(home, files)
        return home

    def streams_of(self, home, codec=None):
        found = partkeys.carried_files(home)
        return {key: syncpack.pack_folder_part(home, key, entries, codec=codec)
                for key, entries in found["parts"].items()}


# --- streams ------------------------------------------------------------------------------------

class Streams(TempFolder):

    def test_a_part_is_one_stream_with_its_index_first_then_the_bytes_in_path_order(self):
        files = [file_item("state.json.bak", b"copy"), file_item("etta.json", b"{}", 5),
                 file_item("state.json", b"state", "1766400000000000007")]
        stream = syncpack.pack_files("core", files)
        index, rest = unpacked_stream(stream)
        self.assertEqual(index["key"], "core")
        self.assertEqual(index["etta"], C.SYNC_FORMAT)
        self.assertEqual(index["deleted"], [])
        self.assertEqual([entry["path"] for entry in index["files"]], ["etta.json", "state.json", "state.json.bak"])
        self.assertEqual(rest, b"{}" + b"state" + b"copy")
        self.assertEqual(index["files"][1], {"path": "state.json", "size": 5,
                                             "sha256": hashlib.sha256(b"state").hexdigest(),
                                             "mtime_ns": "1766400000000000007"})
        self.assertEqual(stream["files"], 3)
        self.assertEqual(stream["sha"], hashlib.sha256(base64.b64decode(stream["text"])).hexdigest())
        self.assertEqual(stream["index"], index["files"])

    def test_the_codec_is_xz_where_python_has_lzma_and_is_recorded(self):
        stream = syncpack.pack_files("views", [file_item("PROGRESS.md", b"progress")])
        self.assertEqual(stream["codec"], "xz")
        self.assertTrue(base64.b64decode(stream["text"]).startswith(b"\xfd7zXZ"))

    def test_the_same_files_in_any_order_make_the_same_stream(self):
        files = [file_item("charts/a.svg", b"a"), file_item("charts/b.svg", b"b"), file_item("charts/c.svg", b"c")]
        first = syncpack.pack_files("charts", files)
        again = syncpack.pack_files("charts", list(reversed(files)))
        self.assertEqual((first["sha"], first["text"]), (again["sha"], again["text"]))

    def test_modification_times_are_kept_as_text_in_whole_nanoseconds(self):
        stream = syncpack.pack_files("views", [file_item("PROGRESS.md", b"x", BIG_TIME)])
        self.assertEqual(unpacked_stream(stream)[0]["files"][0]["mtime_ns"], str(BIG_TIME))
        for wrong in (1.5, True, "soon", None):
            with self.assertRaises(ValueError):
                syncpack.pack_files("views", [file_item("PROGRESS.md", b"x", wrong)])

    def test_a_file_of_another_part_is_refused(self):
        for key, path in (("core", "history/2026-12/2026-12-20.jsonl"), ("views", ".etta-sync/link.json"),
                          ("other", "backups/state-2026-12-19.json"), ("core", "./state.json"),
                          ("core", "../state.json")):
            with self.assertRaises(ValueError, msg=path):
                syncpack.pack_files(key, [file_item(path, b"x")])
        with self.assertRaises(ValueError):
            syncpack.pack_files("not a key", [])
        with self.assertRaises(ValueError):
            syncpack.pack_files("core", [file_item("state.json", b"x"), file_item("state.json", b"y")])

    def test_only_loose_carries_deleted_paths(self):
        with self.assertRaises(ValueError):
            syncpack.pack_files("core", [file_item("state.json", b"x")], deleted=["pending/old.json"])
        stream = syncpack.pack_files("loose", [file_item("state.json", b"x")],
                                     deleted=["pending/old.json", "charts/gone.svg"])
        self.assertEqual(unpacked_stream(stream)[0]["deleted"], ["charts/gone.svg", "pending/old.json"])
        for wrong in ([".etta-sync/base.json"], ["backups/state-2026-12-19.json"], ["state.json"]):
            with self.assertRaises(ValueError, msg=wrong):
                syncpack.pack_files("loose", [file_item("state.json", b"x")], deleted=wrong)

    def test_packing_from_the_folder_reads_each_file_with_its_time(self):
        home = self.folder("Etta", [file_item("state.json", b"state", BIG_TIME),
                                    file_item("state.json.bak", b"old", BIG_TIME - 1)])
        stream = syncpack.pack_folder_part(home, "core", partkeys.carried_files(home)["parts"]["core"])
        index, rest = unpacked_stream(stream)
        self.assertEqual([(item["path"], item["mtime_ns"]) for item in index["files"]],
                         [("state.json", str(BIG_TIME)), ("state.json.bak", str(BIG_TIME - 1))])
        self.assertEqual(rest, b"stateold")

    def test_a_file_removed_before_it_is_packed_is_reported_in_plain_words(self):
        home = self.folder("Etta", [file_item("state.json", b"state")])
        with self.assertRaises(EttaError) as caught:
            syncpack.pack_folder_part(home, "core", ["state.json", "state.json.bak"])
        self.assertEqual(caught.exception.code, "E_BAD_FILE")
        self.assertIn("state.json.bak", caught.exception.message)
        self.assertIn("removed while it was being saved", caught.exception.message)
        self.assertTrue(caught.exception.fix)

    @unittest.skipIf(not hasattr(os, "symlink"), "this system has no symbolic links")
    def test_a_link_is_never_packed(self):
        outside = self.folder("outside", [file_item("secret.txt", b"private")])
        home = self.folder("Etta")
        try:
            os.symlink(os.path.join(outside, "secret.txt"), os.path.join(home, "state.json"))
        except OSError:
            self.skipTest("symbolic links cannot be made here")
        with self.assertRaises(EttaError) as caught:
            syncpack.pack_folder_part(home, "core", ["state.json"])
        self.assertEqual(caught.exception.code, "E_BAD_FILE")


# --- slices -----------------------------------------------------------------------------------------

class Slices(TempFolder):

    def big_stream(self, size=700000, key="log-2026-12-3"):
        data = noise(self.rng, size)      # does not compress
        return syncpack.pack_files(key, [file_item("history/2026-12/2026-12-20.jsonl", data)])

    def test_every_slot_document_has_exactly_the_fields_of_the_design(self):
        stream = self.big_stream(300000)
        pid = syncids.new_part_id(stream["key"], stream["sha"])
        docs = syncpack.slot_documents(stream, REC, pid, 4, "pabc", 3)
        self.assertGreater(len(docs), 1)
        for number, doc in enumerate(docs, start=1):
            self.assertEqual(sorted(doc), sorted(syncpack.SLOT_FIELDS))
            self.assertEqual(sorted(doc), sorted(["etta", "rec", "key", "pid", "i", "n", "gen", "plan", "base",
                                                  "codec", "sha", "slice_sha", "blob"]))
            self.assertEqual((doc["etta"], doc["rec"], doc["key"], doc["pid"]), (1, REC, stream["key"], pid))
            self.assertEqual((doc["i"], doc["n"], doc["gen"], doc["plan"], doc["base"]),
                             (number, len(docs), 4, "pabc", 3))
            self.assertEqual((doc["codec"], doc["sha"]), (stream["codec"], stream["sha"]))
            self.assertEqual(doc["slice_sha"], hashlib.sha256(doc["blob"].encode("ascii")).hexdigest())
        self.assertEqual("".join(doc["blob"] for doc in docs), stream["text"])

    def test_no_document_is_larger_than_the_limit_measured_exactly_as_written(self):
        stream = self.big_stream(700000)
        docs = syncpack.slot_documents(stream, REC, syncids.new_part_id(stream["key"], stream["sha"]), 1, "p1", 0)
        self.assertEqual(len(docs), 4)
        for doc in docs:
            text = syncpack.document_text(doc)
            self.assertLessEqual(len(text.encode("utf-8")), C.SLICE_MAX_BYTES)
            self.assertLessEqual(store_size(doc), len(text.encode("utf-8")))
            self.assertEqual(json.loads(text), doc)
        for doc in docs[:-1]:               # full slices are filled to the limit, not estimated
            self.assertGreaterEqual(syncpack.document_size(doc), C.SLICE_MAX_BYTES - 2)

    def test_the_limit_holds_when_the_count_of_slices_grows_a_digit(self):
        stream = self.big_stream(12000)
        pid = syncids.new_part_id(stream["key"], stream["sha"])
        for limit in (1200, 1400, 1700, 2500, 3000):
            docs = syncpack.slot_documents(stream, REC, pid, 123, "p1", 99, limit=limit)
            self.assertTrue(all(syncpack.document_size(doc) <= limit for doc in docs), limit)
            self.assertEqual("".join(doc["blob"] for doc in docs), stream["text"])
            self.assertEqual([doc["i"] for doc in docs], list(range(1, len(docs) + 1)))
        self.assertGreaterEqual(len(syncpack.slot_documents(stream, REC, pid, 1, "p1", 0, limit=1200)), 10)
        with self.assertRaises(ValueError):
            syncpack.slot_documents(stream, REC, pid, 1, "p1", 0, limit=300)

    def test_a_key_with_accented_letters_is_measured_exactly(self):
        path = "lessons/m\u00e9canique/le\u00e7on.md"
        key = partkeys.part_key(path)
        data = noise(self.rng, 400000)
        stream = syncpack.pack_files(key, [file_item(path, data)])
        docs = syncpack.slot_documents(stream, REC, syncids.new_part_id(key, stream["sha"]), 1, "p1", 0)
        for doc in docs:
            self.assertLessEqual(syncpack.document_size(doc), C.SLICE_MAX_BYTES)
            self.assertLessEqual(store_size(doc), syncpack.document_size(doc))
            self.assertTrue(all(ord(char) < 128 for char in syncpack.document_text(doc)))

    def test_a_week_of_200_report_files_stays_under_the_limit_a_document(self):
        files = []
        for number in range(200):
            day = 15 + number % 7
            quiz = "q-202612%02d-%06d-alg_%03d" % (day, number, number % 90)
            ending = ".md" if number % 4 else ".svg"
            path = ("quizzes/2026-12/%s.md" % quiz) if ending == ".md" else ("charts/%s-1.svg" % quiz)
            # A report of a few thousand words of text, as the simulated heavy year writes them.
            files.append(file_item(path, b"# Report\n\n" + text_of(self.rng, 1500), BIG_TIME + number))
        stream = syncpack.pack_files("report-2026-12-3", files)
        self.assertEqual(stream["files"], 200)
        rng = random.Random(7)
        result = plan(None, 0, {"report-2026-12-3": stream}, rng)
        for item in result["slots"]:
            self.assertLessEqual(item["bytes"], C.SLICE_MAX_BYTES)
            self.assertLessEqual(store_size(json.loads(item["text"])), C.SLICE_MAX_BYTES)
        self.assertGreater(len(result["slots"]), 1)
        store = ModelStore()
        store.commit(result)
        head, _ = store.head()
        part = syncpack.unpack_part(REC, "report-2026-12-3", head["parts"]["report-2026-12-3"], store.slot_docs())
        self.assertEqual(sorted((item["path"], item["data"], item["mtime_ns"]) for item in part["files"]),
                         sorted((item["path"], item["data"], str(item["mtime_ns"])) for item in files))

    def test_no_slice_is_larger_than_a_smaller_call_learned_from_a_refusal(self):
        stream = self.big_stream(500000)
        result = plan(None, 0, {stream["key"]: stream}, random.Random(3), call_bytes=100000, call_documents=3)
        self.assertTrue(all(item["bytes"] <= 100000 for item in result["slots"]))
        sizes = {item["path"]: item["bytes"] for item in result["slots"]}
        sizes[result["head_path"]] = result["head_bytes"]
        sizes[result["entry_path"]] = len(result["entry_text"])
        for call in result["calls"]:
            self.assertLessEqual(len(call), 3)
            self.assertLessEqual(sum(sizes[path] for path in call), 100000)


# --- the head ---------------------------------------------------------------------------------------

class TheHead(TempFolder):

    def saved(self):
        """A record after three saves on three days, so the head has kept cores, free slots and a chain."""
        store, head, version = ModelStore(), None, 0
        for number, day in enumerate(("2026-12-18", "2026-12-19", "2026-12-20")):
            streams = {"core": syncpack.pack_files("core", [file_item("state.json", b"state %d" % number)]),
                       "log-2026-12-3": syncpack.pack_files("log-2026-12-3", [
                           file_item("history/2026-12/%s.jsonl" % day, b"line %d\n" % number)])}
            result = plan(head, version, streams, self.rng, day=day,
                          open_list=syncpack.update_open(head and head["open"], "device1", "computer",
                                                         day + "T09:00:00Z", day + "T10:00:00Z"))
            version = store.commit(result)
            head, _ = store.head()
        return store, head, version

    def walk(self, value, path="head"):
        if isinstance(value, dict):
            for name, item in value.items():
                self.walk(item, path + "." + name)
        elif isinstance(value, list):
            for number, item in enumerate(value):
                self.walk(item, "%s[%d]" % (path, number))
        else:
            self.assertTrue(isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool)),
                            "%s is %r" % (path, value))

    def test_the_head_holds_only_whole_numbers_and_text(self):
        _, head, _ = self.saved()
        self.assertTrue(head["keep"] and head["free"] and len(head["chain"]) == 3)
        self.walk(head)
        self.assertEqual(sorted(head), sorted(["etta", "rec", "learner", "gen", "plan", "device", "saved_at", "seq",
                                               "tip", "chain", "skill", "parts", "keep", "free", "open",
                                               "stored_bytes", "left_out", "checksum"]))
        self.assertEqual(head["open"][0]["closed"], 0)

    def test_its_checksum_survives_a_round_trip_through_doubles(self):
        _, head, _ = self.saved()
        through = doubles(syncpack.document_text(head))
        self.assertIsInstance(through["gen"], float)
        again = syncpack.read_head(through, rec=REC, created_at=CREATED)
        self.assertEqual(again, head)
        self.assertIsInstance(again["gen"], int)
        self.assertEqual(syncids.head_checksum(through), head["checksum"])

    def test_fields_it_does_not_know_are_ignored(self):
        _, head, _ = self.saved()
        newer = json.loads(json.dumps(head))
        newer["hot"] = ["quiz-2026-12-3_abcdef1234"]
        newer["parts"]["core"]["hint"] = "a field a later version adds"
        newer["skill"]["extra"] = 2
        newer["checksum"] = syncids.head_checksum(newer)
        read = syncpack.read_head(newer, rec=REC)
        self.assertEqual(read["hot"], ["quiz-2026-12-3_abcdef1234"])
        self.assertEqual(read["parts"]["core"]["pid"], head["parts"]["core"]["pid"])

    def test_any_change_breaks_the_checksum(self):
        _, head, _ = self.saved()
        for change in (lambda h: h.__setitem__("gen", h["gen"] + 1),
                       lambda h: h["parts"]["core"]["slots"][0].__setitem__(1, 7),
                       lambda h: h["free"].pop(),
                       lambda h: h["learner"].__setitem__("name", "Sami"),
                       lambda h: h.__setitem__("extra", 1),
                       lambda h: h.pop("checksum")):
            damaged = json.loads(json.dumps(head))
            change(damaged)
            with self.assertRaises(syncpack.Damaged) as caught:
                syncpack.read_head(damaged)
            self.assertEqual(caught.exception.code, "E_SYNC_DAMAGED")
            self.assertEqual(caught.exception.key, "head")

    def test_a_newer_format_is_refused_with_its_own_code(self):
        _, head, _ = self.saved()
        newer = dict(head, etta=C.PACKED_HEAD_FORMAT + 1)
        newer["checksum"] = "whatever a newer format computes"
        with self.assertRaises(EttaError) as caught:
            syncpack.read_head(newer)
        self.assertEqual(caught.exception.code, "E_SYNC_NEWER_FORMAT")
        self.assertIn("newer version of Etta", caught.exception.message)

    def test_a_head_of_another_learner_is_refused(self):
        _, head, _ = self.saved()
        with self.assertRaises(EttaError) as caught:
            syncpack.read_head(head, rec=syncids.record_id("2020-01-01T00:00:00Z"))
        self.assertEqual(caught.exception.code, "E_SYNC_WRONG_RECORD")
        with self.assertRaises(EttaError) as caught:
            syncpack.read_head(head, created_at="2020-01-01T00:00:00Z")
        self.assertEqual(caught.exception.code, "E_SYNC_WRONG_RECORD")
        mismatched = dict(head, rec=syncids.record_id("2020-01-01T00:00:00Z"))
        mismatched["checksum"] = syncids.head_checksum(mismatched)
        with self.assertRaises(syncpack.Damaged):
            syncpack.read_head(mismatched)

    def test_fractions_true_false_and_missing_values_are_refused(self):
        _, head, _ = self.saved()
        for change in (lambda h: h.__setitem__("seq", 2.5),
                       lambda h: h["open"][0].__setitem__("closed", True),
                       lambda h: h.__setitem__("left_out", None),
                       lambda h: h["parts"]["core"].__setitem__("files", "3"),
                       lambda h: h.pop("parts")):
            damaged = json.loads(json.dumps(head))
            change(damaged)
            try:
                damaged["checksum"] = syncids.head_checksum(damaged)
            except ValueError:
                damaged["checksum"] = head["checksum"]
            with self.assertRaises(syncpack.Damaged):
                syncpack.read_head(damaged)

    def test_a_slot_named_twice_is_refused(self):
        _, head, _ = self.saved()
        damaged = json.loads(json.dumps(head))
        damaged["free"].append([damaged["parts"]["core"]["slots"][0][0], 1, 1])
        damaged["checksum"] = syncids.head_checksum(damaged)
        with self.assertRaises(syncpack.Damaged) as caught:
            syncpack.read_head(damaged)
        self.assertIn("named twice", caught.exception.message)

    def test_the_chain_keeps_the_last_heads_newest_first(self):
        store, head, version = ModelStore(), None, 0
        for number in range(C.HEAD_CHAIN_LENGTH + 5):
            streams = {"core": syncpack.pack_files("core", [file_item("state.json", b"%d" % number)])}
            result = plan(head, version, streams, self.rng, seq=number + 1)
            version = store.commit(result)
            head, _ = store.head()
        self.assertEqual(len(head["chain"]), C.HEAD_CHAIN_LENGTH)
        self.assertEqual([link["gen"] for link in head["chain"]],
                         list(range(head["gen"], head["gen"] - C.HEAD_CHAIN_LENGTH, -1)))
        self.assertEqual(head["chain"][0], {"gen": head["gen"], "plan": head["plan"], "seq": head["seq"],
                                            "tip": head["tip"]})

    def test_stored_bytes_count_every_slot_the_parts_and_kept_cores_name(self):
        store, head, _ = self.saved()
        named = syncpack.named_slots(head)
        sizes = {name: len(text) for path, (_, text) in store.docs.items()
                 for name in [path.rsplit("/", 1)[1]] if name in named}
        self.assertEqual(head["stored_bytes"], sum(sizes.values()))

    def test_presence_keeps_recent_devices_and_drops_old_ones(self):
        base = [{"device": "phone", "label": "phone chat", "began": "2026-12-20T09:00:00Z",
                 "last_save": "2026-12-20T09:50:00Z", "closed": 0},
                {"device": "laptop", "label": "computer", "began": "2026-12-19T09:00:00Z",
                 "last_save": "2026-12-19T10:00:00Z", "closed": 1},
                {"device": "device1", "label": "computer", "began": "2026-12-20T08:00:00Z",
                 "last_save": "2026-12-20T08:30:00Z", "closed": 0}]
        out = syncpack.update_open(base, "device1", "computer", "2026-12-20T08:00:00Z", "2026-12-20T10:05:00Z",
                                   closed=True)
        self.assertEqual([item["device"] for item in out], ["device1", "phone"])
        self.assertEqual(out[0], {"device": "device1", "label": "computer", "began": "2026-12-20T08:00:00Z",
                                  "last_save": "2026-12-20T10:05:00Z", "closed": 1})


# --- unpacking and its checks ------------------------------------------------------------------------

class Unpacking(TempFolder):

    def setUp(self):
        TempFolder.setUp(self)
        data = noise(self.rng, 400000)
        self.files = {
            "core": [file_item("state.json", b'{"state": 1}'), file_item("etta.json", b"{}")],
            "log-2026-12-3": [file_item("history/2026-12/2026-12-20.jsonl", data, BIG_TIME)],
            "views": [file_item("PROGRESS.md", b"progress"), file_item("dashboard.html", b"<html></html>")],
        }
        streams = {key: syncpack.pack_files(key, files) for key, files in self.files.items()}
        self.store = ModelStore()
        self.store.commit(plan(None, 0, streams, self.rng))
        self.head, self.version = self.store.head()
        self.docs = self.store.slot_docs()
        self.entry = self.head["parts"]["log-2026-12-3"]
        self.assertEqual(len(self.entry["slots"]), 3)

    def unpack(self, key="log-2026-12-3", docs=None, entry=None, rec=REC):
        return syncpack.unpack_part(rec, key, entry or self.head["parts"][key], self.docs if docs is None else docs)

    def damaged(self, docs=None, entry=None, key="log-2026-12-3", contains=None):
        with self.assertRaises(syncpack.Damaged) as caught:
            self.unpack(key, docs, entry)
        self.assertEqual(caught.exception.code, "E_SYNC_DAMAGED")
        self.assertEqual(caught.exception.key, key)
        if contains:
            self.assertIn(contains, caught.exception.message)
        self.assertTrue(caught.exception.fix)
        return caught.exception

    def slot(self, number):
        return self.entry["slots"][number - 1][0]

    def with_doc(self, number, **changes):
        docs = dict(self.docs)
        docs[self.slot(number)] = dict(self.docs[self.slot(number)], **changes)
        return docs

    def crafted(self, raw, key="core", codec="xz"):
        """A part whose stream is `raw` with every checksum made to match, so that only the
        checks inside the stream can find what is wrong."""
        blob = lzma.compress(raw) if codec == "xz" else zlib.compress(raw)
        sha = hashlib.sha256(blob).hexdigest()
        text = base64.b64encode(blob).decode("ascii")
        pid = syncids.new_part_id(key, sha)
        doc = {"etta": 1, "rec": REC, "key": key, "pid": pid, "i": 1, "n": 1, "gen": 1, "plan": "p1", "base": 0,
               "codec": codec, "sha": sha, "slice_sha": hashlib.sha256(text.encode("ascii")).hexdigest(),
               "blob": text}
        return {"pid": pid, "sha": sha, "bytes": 1, "files": 1, "slots": [["s000000001", 1]]}, \
            {"s000000001": doc}

    def index_line(self, files, key="core", deleted=()):
        return json.dumps({"etta": 1, "key": key, "files": files, "deleted": list(deleted)}).encode() + b"\n"

    def test_every_part_comes_back_with_its_files_and_times(self):
        for key, files in self.files.items():
            part = self.unpack(key)
            self.assertEqual(part["pid"], self.head["parts"][key]["pid"])
            self.assertEqual(sorted((item["path"], item["data"], item["mtime_ns"]) for item in part["files"]),
                             sorted((item["path"], item["data"], str(item["mtime_ns"])) for item in files))
            self.assertEqual(part["deleted"], [])

    def test_a_flipped_character_in_a_slice_is_caught(self):
        blob = self.docs[self.slot(2)]["blob"]
        flipped = blob[:1000] + ("A" if blob[1000] != "A" else "B") + blob[1001:]
        self.damaged(self.with_doc(2, blob=flipped), contains="slice 2 of 3 does not match its own checksum")

    def test_a_flipped_character_with_its_slice_checksum_recomputed_is_caught_by_the_head(self):
        blob = self.docs[self.slot(2)]["blob"]
        flipped = blob[:1000] + ("A" if blob[1000] != "A" else "B") + blob[1001:]
        docs = self.with_doc(2, blob=flipped, slice_sha=hashlib.sha256(flipped.encode("ascii")).hexdigest())
        self.damaged(docs, contains="do not match the stream checksum in the head")

    def test_a_missing_slice_is_caught(self):
        docs = dict(self.docs)
        del docs[self.slot(3)]
        self.damaged(docs, contains="slice 3 of 3")

    def test_slices_in_the_wrong_order_are_caught(self):
        docs = dict(self.docs)
        docs[self.slot(1)], docs[self.slot(2)] = self.docs[self.slot(2)], self.docs[self.slot(1)]
        self.damaged(docs, contains="slice 2 of 3, where slice 1 of 3 was expected")

    def test_a_slice_from_another_record_is_caught(self):
        self.damaged(self.with_doc(1, rec=syncids.record_id("2020-01-01T00:00:00Z")), contains="another record")

    def test_a_slice_of_another_part_is_caught(self):
        core = self.head["parts"]["core"]["slots"][0][0]
        docs = dict(self.docs)
        docs[self.slot(1)] = self.docs[core]
        self.damaged(docs, contains="another part")

    def test_a_slice_of_another_stream_of_the_same_part_is_caught(self):
        self.damaged(self.with_doc(1, sha="0" * 64), contains="different stream")

    def test_a_wrong_checksum_in_the_head_is_caught(self):
        version, text = self.store.docs[syncids.head_path(REC)]
        head = json.loads(text)
        head["parts"]["views"]["sha"] = "0" * 64
        with self.assertRaises(syncpack.Damaged) as caught:
            syncpack.read_head(head)
        self.assertEqual(caught.exception.key, "head")
        head["checksum"] = syncids.head_checksum(head)           # a head rewritten consistently ...
        self.damaged(entry=syncpack.read_head(head)["parts"]["views"], key="views")     # ... still fails the part

    def test_a_file_whose_size_or_checksum_does_not_match_the_index_is_caught(self):
        good = {"path": "state.json", "size": 5, "sha256": hashlib.sha256(b"state").hexdigest(),
                "mtime_ns": "1"}
        entry, docs = self.crafted(self.index_line([good]) + b"state")
        self.assertEqual(self.unpack("core", docs, entry)["files"][0]["data"], b"state")
        entry, docs = self.crafted(self.index_line([good]) + b"stats")
        self.damaged(docs, entry, "core", "state.json does not match its checksum")
        entry, docs = self.crafted(self.index_line([good]) + b"stat")
        self.damaged(docs, entry, "core", "state.json is shorter than its recorded size")
        entry, docs = self.crafted(self.index_line([good]) + b"state and more")
        self.damaged(docs, entry, "core", "bytes more than its index lists")
        entry, docs = self.crafted(self.index_line([dict(good, mtime_ns=1)]) + b"state")
        self.damaged(docs, entry, "core", "not a size, a checksum and a modification time")

    def test_a_stream_that_names_a_file_outside_its_part_is_caught(self):
        for path in (".etta-sync/link.json", "history/2026-12/2026-12-20.jsonl", "../state.json", "/state.json",
                     "backups/state-2026-12-19.json"):
            item = {"path": path, "size": 1, "sha256": hashlib.sha256(b"x").hexdigest(), "mtime_ns": "1"}
            entry, docs = self.crafted(self.index_line([item]) + b"x")
            self.damaged(docs, entry, "core", "not a file of this part")

    def test_a_stream_of_another_key_or_with_two_copies_of_a_file_is_caught(self):
        item = {"path": "state.json", "size": 1, "sha256": hashlib.sha256(b"x").hexdigest(), "mtime_ns": "1"}
        entry, docs = self.crafted(self.index_line([item], key="views") + b"x")
        self.damaged(docs, entry, "core", "belongs to another part")
        entry, docs = self.crafted(self.index_line([item, item]) + b"xx")
        self.damaged(docs, entry, "core", "twice")
        entry, docs = self.crafted(self.index_line([item], deleted=["pending/old.json"]) + b"x")
        self.damaged(docs, entry, "core", "only the part 'loose' may")

    def test_text_that_is_not_base64_or_does_not_decompress_is_caught(self):
        entry, docs = self.crafted(b"irrelevant")
        doc = docs["s000000001"]
        bad = "@@@@" + doc["blob"][4:]
        docs = {"s000000001": dict(doc, blob=bad, slice_sha=hashlib.sha256(bad.encode()).hexdigest())}
        self.damaged(docs, entry, "core", "not base64")
        garbage = base64.b64encode(b"not xz at all").decode()
        sha = hashlib.sha256(b"not xz at all").hexdigest()
        docs = {"s000000001": dict(doc, blob=garbage, sha=sha,
                                   slice_sha=hashlib.sha256(garbage.encode()).hexdigest())}
        self.damaged(docs, dict(entry, sha=sha), "core", "does not decompress")
        entry, docs = self.crafted(b"no index line at all")
        self.damaged(docs, entry, "core", "no index")

    def test_a_stream_that_unpacks_to_too_much_or_stops_early_is_caught(self):
        """C167: no more than the limit is ever unpacked, and a stream cut short is still
        refused (an unpacker object, unlike the one-call form, returns what it could read)."""
        for codec, pack in (("xz", lzma.compress), ("zlib", zlib.compress)):
            packed = pack(b"a" * 5000)
            self.assertEqual(syncpack._decompress(packed, codec, "core", "p"), b"a" * 5000)
            with mock.patch.object(syncpack.C, "IMPORT_TOTAL_MAX_BYTES", 4999):
                with self.assertRaises(syncpack.Damaged) as caught:
                    syncpack._decompress(packed, codec, "core", "p")
            self.assertIn("more than 4999 bytes", caught.exception.message)
            with mock.patch.object(syncpack.C, "IMPORT_TOTAL_MAX_BYTES", 5000):
                self.assertEqual(len(syncpack._decompress(packed, codec, "core", "p")), 5000)
            with self.assertRaises(syncpack.Damaged) as caught:
                syncpack._decompress(packed[:-6], codec, "core", "p")
            self.assertIn("does not decompress", caught.exception.message)

    def test_an_unknown_codec_is_caught(self):
        self.damaged(self.with_doc(1, codec="brotli"), contains="unknown codec")

    def test_a_slice_in_a_newer_format_is_refused_as_newer(self):
        with self.assertRaises(EttaError) as caught:
            self.unpack(docs=self.with_doc(1, etta=C.SYNC_FORMAT + 1))
        self.assertEqual(caught.exception.code, "E_SYNC_NEWER_FORMAT")

    def test_numbers_read_back_as_doubles_still_unpack(self):
        self.assertIsInstance(self.docs[self.slot(1)]["i"], float)
        self.assertEqual(len(self.unpack()["files"]), 1)

    def test_a_damaged_part_is_reported_and_the_others_still_load(self):
        docs = dict(self.docs)
        del docs[self.slot(2)]
        result = sync_retired.unpack_record(self.head, docs)
        self.assertEqual(sorted(result["failed"]), ["log-2026-12-3"])
        self.assertEqual(result["loaded"], ["core", "views"])
        self.assertEqual(sorted(result["files"]),
                         ["PROGRESS.md", "dashboard.html", "etta.json", "state.json"])
        dest = self.folder("copy")
        done = sync_retired.unpack_into(dest, self.head, docs)
        self.assertEqual(sorted(done["failed"]), ["log-2026-12-3"])
        self.assertEqual(sorted(folder_files(dest)), ["PROGRESS.md", "dashboard.html", "etta.json", "state.json"])
        message = done["failed"]["log-2026-12-3"].message
        self.assertIn("the history of the week of December 15, 2026", message)

    def test_only_the_keys_asked_for_are_unpacked(self):
        result = sync_retired.unpack_record(self.head, self.docs, keys=["views"])
        self.assertEqual(sorted(result["files"]), ["PROGRESS.md", "dashboard.html"])
        with self.assertRaises(ValueError):
            sync_retired.unpack_record(self.head, self.docs, keys=["charts"])

    def test_listing_problems_name_missing_and_rewritten_slots(self):
        listed = {name: version for name, (version, _) in self.store.listing().items()}
        self.assertEqual(syncpack.slot_problems(self.head, listed), {"missing": [], "different": []})
        del listed[self.slot(1)]
        listed[self.slot(2)] = 2.0
        self.assertEqual(syncpack.slot_problems(self.head, listed),
                         {"missing": [self.slot(1)], "different": [[self.slot(2), 1, 2.0]]})


class APackedHead(TempFolder):
    """A head too long for one document is stored with its parts packed, and read back as if it were not."""

    @classmethod
    def setUpClass(cls):
        days = [datetime.date(2026, 1, 1) + datetime.timedelta(days=7 * n) for n in range(520)]
        streams = {"core": syncpack.pack_files("core", [file_item("state.json", b"{}")])}
        for day in days:
            quiz = day.strftime("quizzes/%Y-%m/q-%Y%m%d-120000-a")
            for kind, rel in (("log", day.strftime("history/%Y-%m/%Y-%m-%d.jsonl")), ("quiz", quiz + ".json"),
                              ("report", quiz + ".md")):
                key = partkeys.dated_key(kind, day)
                streams.setdefault(key, syncpack.pack_files(key, [file_item(rel, str(day).encode())]))
        cls.made = plan(None, 0, streams, random.Random(5))
        cls.stored = doubles(cls.made["head_text"])

    def test_ten_years_of_weeks_fit_one_document_and_read_back_whole(self):
        self.assertGreater(syncpack.document_size(self.made["head"]), C.SLICE_MAX_BYTES)
        self.assertLessEqual(self.made["head_bytes"], C.SLICE_MAX_BYTES)
        self.assertEqual(self.stored["etta"], C.PACKED_HEAD_FORMAT)
        self.assertEqual(syncpack.read_head(self.stored, rec=REC, created_at=CREATED), self.made["head"])

    def test_a_head_that_fits_is_stored_as_before(self):
        small = dict(self.made["head"], parts={"core": self.made["head"]["parts"]["core"]})
        self.assertEqual(syncpack.stored_head_text(small), syncpack.document_text(small))

    def test_an_engine_that_reads_format_1_only_asks_for_an_update(self):
        with mock.patch.object(C, "PACKED_HEAD_FORMAT", 1):
            with self.assertRaises(EttaError) as caught:
                syncpack.read_head(self.stored)
        self.assertEqual(caught.exception.code, "E_SYNC_NEWER_FORMAT")

    def test_a_damaged_packed_head_is_caught(self):
        parts = self.stored["parts"]
        other = base64.b64encode(zlib.compress(b"{}")).decode()
        for bad in ("@" + parts, parts[:-8], parts[:400] + "AAAA" + parts[404:], other, "", 5, {}):
            with self.assertRaises(syncpack.Damaged, msg=repr(bad)[:40]):
                syncpack.read_head(dict(self.stored, parts=bad))


# --- loose and deleted paths --------------------------------------------------------------------------

class LooseAndDeletedPaths(TempFolder):

    def setUp(self):
        TempFolder.setUp(self)
        streams = {
            "core": syncpack.pack_files("core", [file_item("state.json", b"old state"),
                                                 file_item("pending/quiz.json", b"sealed")]),
            "charts": syncpack.pack_files("charts", [file_item("charts/a.svg", b"<svg>a</svg>"),
                                                     file_item("charts/b.svg", b"<svg>b</svg>")]),
            # The lean load's part: files written, and paths deleted, under keys not loaded.
            "loose": syncpack.pack_files("loose", [file_item("state.json", b"newer state", BIG_TIME),
                                                   file_item("charts/c.svg", b"<svg>c</svg>")],
                                         deleted=["pending/quiz.json", "charts/b.svg"]),
        }
        self.store = ModelStore()
        self.store.commit(plan(None, 0, streams, self.rng))
        self.head, _ = self.store.head()
        self.docs = self.store.slot_docs()

    def test_loose_is_unpacked_after_every_other_part(self):
        self.assertEqual([key for key, _, _ in sync_retired.iter_record(self.head, self.docs)],
                         ["charts", "core", "loose"])

    def test_loose_files_and_deleted_paths_win_over_every_other_part(self):
        result = sync_retired.unpack_record(self.head, self.docs)
        self.assertEqual({path: item["data"] for path, item in result["files"].items()},
                         {"state.json": b"newer state", "charts/a.svg": b"<svg>a</svg>",
                          "charts/c.svg": b"<svg>c</svg>"})
        self.assertEqual(result["files"]["state.json"]["mtime_ns"], str(BIG_TIME))
        self.assertEqual(result["deleted"], ["charts/b.svg", "pending/quiz.json"])

    def test_writing_into_a_folder_applies_loose_and_then_the_deletions_last(self):
        dest = self.folder("copy", [file_item("charts/b.svg", b"an older copy in the folder")])
        order = []

        def write(home, path, data, mtime):
            order.append(("write", path))
            from ettalib import store
            store.write_raw(home, path, data, mtime)

        def remove(home, path):
            order.append(("remove", path))
            from ettalib import store
            return store.remove_raw(home, path)

        done = sync_retired.unpack_into(dest, self.head, self.docs, write=write, remove=remove)
        self.assertEqual(order[-2:], [("remove", "charts/b.svg"), ("remove", "pending/quiz.json")])
        self.assertEqual(order[-4:-2], [("write", "charts/c.svg"), ("write", "state.json")])
        self.assertEqual(done["deleted"], ["charts/b.svg", "pending/quiz.json"])
        files = folder_files(dest)
        self.assertEqual(sorted(files), ["charts/a.svg", "charts/c.svg", "state.json"])
        self.assertEqual(files["state.json"], (b"newer state", BIG_TIME))

    def test_without_writers_the_engine_raw_writer_is_used(self):
        dest = self.folder("copy")
        sync_retired.unpack_into(dest, self.head, self.docs)
        self.assertEqual(folder_files(dest)["state.json"], (b"newer state", BIG_TIME))

    def test_a_loose_part_may_not_delete_what_the_record_never_carries(self):
        item = {"path": "state.json", "size": 1, "sha256": hashlib.sha256(b"x").hexdigest(), "mtime_ns": "1"}
        raw = json.dumps({"etta": 1, "key": "loose", "files": [item],
                          "deleted": [".etta-sync/link.json"]}).encode() + b"\nx"
        blob = lzma.compress(raw)
        sha = hashlib.sha256(blob).hexdigest()
        text = base64.b64encode(blob).decode()
        pid = syncids.new_part_id("loose", sha)
        doc = {"etta": 1, "rec": REC, "key": "loose", "pid": pid, "i": 1, "n": 1, "gen": 1, "plan": "p", "base": 0,
               "codec": "xz", "sha": sha, "slice_sha": hashlib.sha256(text.encode()).hexdigest(), "blob": text}
        entry = {"pid": pid, "sha": sha, "slots": [["s000000001", 1]]}
        with self.assertRaises(syncpack.Damaged) as caught:
            syncpack.unpack_part(REC, "loose", entry, {"s000000001": doc})
        self.assertIn("not a path the record carries", caught.exception.message)


# --- a whole year -----------------------------------------------------------------------------------

class AYearRoundTrip(TempFolder):

    def check_round_trip(self, codec=None):
        files = generated_year(self.rng)
        home = self.folder("Etta", files)
        streams = self.streams_of(home, codec)
        self.assertGreater(len(streams), 150)
        result = plan(None, 0, streams, self.rng)
        for item in result["slots"]:
            self.assertLessEqual(item["bytes"], C.SLICE_MAX_BYTES)
        sizes = {item["path"]: item["bytes"] for item in result["slots"]}
        sizes[result["head_path"]] = result["head_bytes"]
        sizes[result["entry_path"]] = len(result["entry_text"])
        for call in result["calls"]:
            self.assertLessEqual(len(call), C.CALL_BUDGET_DOCUMENTS)
            self.assertLessEqual(sum(sizes[path] for path in call), C.CALL_BUDGET_BYTES)
        self.assertEqual(result["calls"][-1][-1], result["head_path"])
        store = ModelStore()
        store.commit(result)
        head, _ = store.head()
        dest = self.folder("copy")
        done = sync_retired.unpack_into(dest, head, store.slot_docs())
        self.assertEqual(done["failed"], {})
        original = folder_files(home)
        copied = folder_files(dest)
        carried = {path: value for path, value in original.items()
                   if not path.startswith(("backups/", "exports/"))}
        self.assertEqual(sorted(copied), sorted(carried))
        for path, value in carried.items():
            self.assertEqual(copied[path], value, path)
        self.assertNotIn("backups/state-2026-12-19.json", copied)
        self.assertNotIn("exports/etta-export-2026-12-19.zip", copied)
        return head

    def test_a_generated_year_packs_and_unpacks_with_every_file_and_time_identical(self):
        head = self.check_round_trip()
        self.assertEqual(head["parts"]["core"]["files"], 4)
        self.assertEqual(head["parts"]["core"]["date"], "2026-12-20")


# --- the slots of a save -----------------------------------------------------------------------------

class SlotsOfASave(TempFolder):

    def core(self, label):
        return syncpack.pack_files("core", [file_item("state.json", b"state " + label.encode())])

    def week(self, key, label):
        day = "%s-%02d" % (key[4:11], (int(key[-1]) - 1) * 7 + 1)
        return syncpack.pack_files(key, [file_item("history/%s/%s.jsonl" % (key[4:11], day), label.encode())])

    def save(self, streams, day="2026-12-20", **extra):
        result = plan(self.head, self.version, streams, self.rng, day=day, **extra)
        self.version = self.store.commit(result)
        self.head, _ = self.store.head()
        return result

    def setUp(self):
        TempFolder.setUp(self)
        self.store, self.head, self.version = ModelStore(), None, 0

    def test_a_first_save_writes_new_slots_create_only_with_the_directory_entry(self):
        result = self.save({"core": self.core("1"), "log-2026-12-3": self.week("log-2026-12-3", "a")})
        self.assertEqual((result["gen"], result["base"], result["head_expect"]), (1, 0, None))
        self.assertTrue(all(item["expect"] is None and item["version"] == 1 and not item["reused"]
                            for item in result["slots"]))
        self.assertEqual(result["entry"], {"etta": 1, "rec": REC, "name": "Sam", "created_at": CREATED})
        self.assertEqual(result["calls"], [[item["path"] for item in result["slots"]]
                                           + [syncids.entry_path(REC), syncids.head_path(REC)]])
        self.assertEqual(self.head["free"], [])
        self.assertEqual(self.version, 1)
        self.assertTrue(all(json.loads(item["text"])["base"] == 0 for item in result["slots"]))

    def test_replaced_parts_move_to_free_stamped_with_the_new_generation(self):
        self.save({"core": self.core("1"), "log-2026-12-3": self.week("log-2026-12-3", "a")})
        first = self.head
        result = self.save({"core": self.core("2"), "log-2026-12-3": self.week("log-2026-12-3", "b")})
        self.assertEqual(self.head["gen"], 2)
        expected = sorted([item[0], item[1], 2] for key in ("core", "log-2026-12-3")
                          for item in first["parts"][key]["slots"])
        self.assertEqual(sorted(self.head["free"]), expected)
        self.assertEqual(sorted(result["freed"]), sorted([item[0], item[1]] for item in expected))
        self.assertTrue(all(json.loads(item["text"])["base"] == 1 for item in result["slots"]))

    def test_a_slot_freed_by_the_base_head_itself_is_not_reused(self):
        self.save({"core": self.core("1")})
        self.save({"core": self.core("2")})          # frees the first core's slot at generation 2
        self.assertEqual(syncpack.reusable_slots(self.head), [])
        result = self.save({"core": self.core("3")})
        self.assertFalse(any(item["reused"] for item in result["slots"]))

    def test_a_slot_freed_one_commit_earlier_is_reused_with_its_recorded_version(self):
        self.save({"core": self.core("1")})
        old_slot = self.head["parts"]["core"]["slots"][0]
        self.save({"core": self.core("2")})          # freed at generation 2
        self.save({"core": self.core("3")})          # base generation 2: not yet
        self.assertEqual(syncpack.reusable_slots(self.head), [old_slot])
        result = self.save({"core": self.core("4")})          # base generation 3: freed at 2 is reusable
        item = result["slots"][0]
        self.assertEqual((item["slot"], item["expect"], item["version"], item["reused"]),
                         (old_slot[0], old_slot[1], old_slot[1] + 1, True))
        self.assertEqual(self.head["parts"]["core"]["slots"], [[old_slot[0], old_slot[1] + 1]])
        self.assertNotIn(old_slot[0], [entry[0] for entry in self.head["free"]])
        self.assertEqual(result["reused"], [old_slot])

    def test_new_slots_are_recorded_at_version_one(self):
        self.save({"core": self.core("1")})
        result = self.save({"core": self.core("2"), "quiz-2026-12-3": syncpack.pack_files(
            "quiz-2026-12-3", [file_item("quizzes/2026-12/q-20261220-100000-alg_001.json", b"{}")])})
        for item in result["slots"]:
            self.assertEqual((item["expect"], item["version"]), (None, 1))

    def test_slots_of_a_failed_plan_are_dropped_from_free_and_not_reused(self):
        for label in "123":
            self.save({"core": self.core(label)})
        eligible = syncpack.reusable_slots(self.head)
        self.assertEqual(len(eligible), 1)
        result = self.save({"core": self.core("4")}, drop_free=[eligible[0][0]])
        self.assertFalse(result["slots"][0]["reused"])
        self.assertEqual(result["dropped"], [eligible[0]])
        self.assertNotIn(eligible[0][0], [entry[0] for entry in self.head["free"]])

    def test_reused_slots_are_written_only_in_the_commit_call(self):
        streams = {"log-2026-12-%d" % week: self.week("log-2026-12-%d" % week, "first") for week in range(1, 5)}
        for label in ("a", "b", "c"):
            self.save(dict(streams, core=self.core(label)))
        self.save({key: self.week(key, "second") for key in streams})      # frees four slots at this generation
        self.save({"core": self.core("d")})
        self.assertGreaterEqual(len(syncpack.reusable_slots(self.head)), 4)
        result = self.save({key: self.week(key, "third") for key in streams}, call_documents=3)
        self.assertGreater(len(result["calls"]), 1)
        commit = set(result["calls"][-1])
        for item in result["slots"]:
            self.assertEqual(item["commit"], item["path"] in commit)
            if item["reused"]:
                self.assertIn(item["path"], commit)
            if not item["commit"]:
                self.assertIsNone(item["expect"])
        self.assertTrue(any(item["reused"] for item in result["slots"]))
        self.assertTrue(all(len(call) <= 3 for call in result["calls"]))

    def test_in_the_one_document_a_call_fallback_reuse_may_come_before_the_head(self):
        for label in "123":
            self.save({"core": self.core(label)})
        result = self.save({"core": self.core("4")}, call_documents=1, reuse_outside_commit=True)
        self.assertEqual(len(result["calls"]), 2)
        self.assertEqual(result["calls"][-1], [syncids.head_path(REC)])
        self.assertTrue(result["slots"][0]["reused"])
        self.assertFalse(result["slots"][0]["commit"])

    def test_a_first_save_one_document_a_call_puts_the_directory_entry_first_and_the_head_last(self):
        result = self.save({"core": self.core("1"), "views": syncpack.pack_files(
            "views", [file_item("PROGRESS.md", b"p")])}, call_documents=1)
        self.assertEqual(result["calls"][0], [syncids.entry_path(REC)])
        self.assertEqual(result["calls"][-1], [syncids.head_path(REC)])
        self.assertTrue(all(len(call) == 1 for call in result["calls"]))
        self.assertEqual(len(result["calls"]), 4)
        self.assertEqual(self.version, 1)

    def test_the_plan_gives_the_checksum_of_every_text_it_writes(self):
        result = self.save({"core": self.core("1")})
        for item in result["slots"]:
            self.assertEqual(item["sha256"], hashlib.sha256(item["text"].encode("ascii")).hexdigest())
        self.assertEqual(result["head_sha256"], hashlib.sha256(result["head_text"].encode("ascii")).hexdigest())
        self.assertEqual(result["entry_sha256"], hashlib.sha256(result["entry_text"].encode("ascii")).hexdigest())
        self.assertEqual(json.loads(result["head_text"]), result["head"])
        self.assertIsNone(self.save({"core": self.core("2")})["entry_sha256"])

    def test_a_repair_writes_new_slots_only(self):
        for label in "123":
            self.save({"core": self.core(label)})
        self.assertTrue(syncpack.reusable_slots(self.head))
        result = self.save({"core": self.core("4")}, reuse=False)
        self.assertFalse(any(item["reused"] for item in result["slots"]))

    def test_a_key_whose_files_are_all_gone_is_dropped_and_its_slots_freed(self):
        self.save({"core": self.core("1"), "charts": syncpack.pack_files("charts", [file_item("charts/a.svg", b"a")])})
        charts = self.head["parts"]["charts"]["slots"]
        self.save({}, gone=["charts"])
        self.assertNotIn("charts", self.head["parts"])
        self.assertIn([charts[0][0], charts[0][1], 2], self.head["free"])
        with self.assertRaises(ValueError):
            plan(self.head, self.version, {}, self.rng, gone=["views"])

    def test_an_unchanged_part_is_not_written_again(self):
        views = syncpack.pack_files("views", [file_item("PROGRESS.md", b"same")])
        self.save({"core": self.core("1"), "views": views})
        before = self.head["parts"]["views"]
        result = self.save({"core": self.core("2"), "views": syncpack.pack_files(
            "views", [file_item("PROGRESS.md", b"same")])})
        self.assertEqual(sorted(result["parts"]), ["core"])
        self.assertEqual(self.head["parts"]["views"], before)

    def test_a_save_with_no_new_parts_still_commits_a_head(self):
        self.save({"core": self.core("1")})
        result = self.save({}, open_list=syncpack.update_open([], "device1", "computer", "2026-12-20T09:00:00Z",
                                                              "2026-12-20T11:00:00Z", closed=True))
        self.assertEqual(result["slots"], [])
        self.assertEqual(result["calls"], [[syncids.head_path(REC)]])
        self.assertEqual(self.head["open"][0]["closed"], 1)
        self.assertEqual(self.head["gen"], 2)

    def test_the_core_of_an_earlier_study_day_is_kept_and_the_same_day_core_is_freed(self):
        self.save({"core": self.core("1")}, day="2026-12-18")
        monday = self.head["parts"]["core"]
        self.save({"core": self.core("2")}, day="2026-12-18")          # same day: the earlier core goes free
        self.assertEqual(self.head["keep"], [])
        self.assertIn(monday["slots"][0][0], [entry[0] for entry in self.head["free"]])
        last_monday = self.head["parts"]["core"]
        result = self.save({"core": self.core("3")}, day="2026-12-19")  # a new day: the last core is kept
        self.assertEqual(len(self.head["keep"]), 1)
        kept = self.head["keep"][0]
        self.assertEqual((kept["date"], kept["pid"], kept["sha"], kept["slots"], kept["bytes"]),
                         ("2026-12-18", last_monday["pid"], last_monday["sha"], last_monday["slots"],
                          last_monday["bytes"]))
        self.assertEqual(result["kept"], [kept])
        self.assertNotIn(last_monday["slots"][0][0], [entry[0] for entry in self.head["free"]])
        self.assertEqual(self.head["stored_bytes"], self.head["parts"]["core"]["bytes"] + kept["bytes"])
        part = list(syncpack.iter_kept_cores(self.head, self.store.slot_docs()))
        self.assertEqual(part[0][1]["files"][0]["data"], b"state 2")

    def test_kept_cores_beyond_seven_study_days_move_to_free(self):
        start = datetime.date(2026, 12, 1)
        for offset in range(C.KEPT_CORES + 3):
            self.save({"core": self.core(str(offset))}, day=(start + datetime.timedelta(days=offset)).isoformat())
        self.assertEqual(len(self.head["keep"]), C.KEPT_CORES)
        dates = [entry["date"] for entry in self.head["keep"]]
        self.assertEqual(dates, sorted(dates, reverse=True))
        self.assertEqual(dates[0], (start + datetime.timedelta(days=C.KEPT_CORES + 1)).isoformat())
        gen = self.head["gen"]
        left = [entry for entry in self.head["free"] if entry[2] == gen]
        self.assertEqual(len(left), 1)            # the oldest kept core left at this save
        kept = set(slot for entry in self.head["keep"] for slot, _ in entry["slots"])
        self.assertNotIn(left[0][0], kept)

    def test_strays_are_adopted_only_when_their_save_can_no_longer_commit(self):
        self.save({"core": self.core("1")})
        # A two-call save that stopped after its first call: its new slot is written, its head is not.
        stopped = plan(self.head, self.version, {"core": self.core("2"), "log-2026-12-3": self.week(
            "log-2026-12-3", "x")}, self.rng, call_documents=2)
        self.assertGreater(len(stopped["calls"]), 1)
        self.store.commit(stopped, calls=1)
        stray_slots = set(stopped["calls"][0])
        listing = self.store.listing()
        strays = syncpack.find_strays(self.head, listing)
        self.assertEqual(sorted(syncids.slot_path(REC, item["slot"]) for item in strays), sorted(stray_slots))
        self.assertTrue(all(item["base"] == self.version for item in strays))
        self.assertEqual(syncpack.adoptable_strays(strays, self.version), [])     # the head has not moved
        self.save({"core": self.core("3")})                                       # another device saves
        strays = syncpack.find_strays(self.head, self.store.listing())
        adopt = syncpack.adoptable_strays(strays, self.version)
        self.assertEqual(sorted(item[0] for item in adopt), sorted(path.rsplit("/", 1)[1] for path in stray_slots))
        result = self.save({"core": self.core("4")}, adopt=adopt)
        self.assertEqual(result["adopted"], adopt)
        for slot, version in adopt:
            self.assertIn([slot, version, self.head["gen"]], self.head["free"])
            self.assertNotIn(slot, [item["slot"] for item in result["slots"]])
        self.assertEqual(syncpack.find_strays(self.head, self.store.listing()), [])
        # Adopted slots are reused like any other free slot, one commit later.
        self.save({"core": self.core("5")})
        self.assertTrue(set(slot for slot, _ in adopt) & set(slot for slot, _ in syncpack.reusable_slots(self.head)))

    def test_a_stray_that_does_not_say_its_base_is_never_adopted(self):
        strays = syncpack.find_strays(None, {"s000000001": (3, {"blob": "x"}), "head": (9, {}),
                                             "s000000002": (1.0, {"base": 2.0})})
        self.assertEqual(strays, [{"slot": "s000000001", "version": 3, "base": None},
                                  {"slot": "s000000002", "version": 1, "base": 2}])
        self.assertEqual(syncpack.adoptable_strays(strays, 3), [["s000000002", 1]])
        self.assertEqual(syncpack.adoptable_strays(strays, 2), [])

    def test_adopting_a_slot_the_head_already_names_is_refused(self):
        self.save({"core": self.core("1")})
        named = self.head["parts"]["core"]["slots"][0]
        with self.assertRaises(ValueError):
            plan(self.head, self.version, {}, self.rng, adopt=[named])

    def test_three_hundred_saves_keep_the_store_bounded_and_readers_behind_safe(self):
        rng = random.Random(300)
        heads = []
        day = datetime.date(2026, 1, 5)
        for number in range(300):
            if number % 3 == 0:
                day += datetime.timedelta(days=1)
            streams = {"core": self.core("%d" % number)}
            week = partkeys.dated_key("log", day)
            streams[week] = self.week(week, "%d" % number)
            if rng.random() < 0.3:
                key = partkeys.dated_key("quiz", day)
                streams[key] = syncpack.pack_files(key, [file_item(
                    "quizzes/%s/q-%s-100000-alg_001.json" % (day.strftime("%Y-%m"), day.strftime("%Y%m%d")),
                    noise(rng, rng.choice((100, 260000))))], codec="zlib")     # zlib: quicker, and the
                # codec plays no part in which slots are used
            self.save(streams, day=day.isoformat())
            heads.append(self.head)
            live = len(syncpack.named_slots(self.head))
            documents = len(self.store.slot_docs())
            self.assertLessEqual(documents, live + 40, "save %d" % number)
            # Readers holding the head before, or the one before that, still find every slot it names
            # at the version it recorded: nothing they read was overwritten.
            for older in heads[-3:-1]:
                for slot, version in syncpack.named_slots(older).items():
                    self.assertEqual(self.store.docs[syncids.slot_path(REC, slot)][0], version)
        listing = self.store.listing()
        self.assertEqual(syncpack.find_strays(self.head, listing), [])
        result = sync_retired.unpack_record(self.head, self.store.slot_docs())
        self.assertEqual(result["failed"], {})


# --- without lzma -------------------------------------------------------------------------------------

class TheZlibFallback(TempFolder):

    def test_without_lzma_parts_are_packed_with_zlib_and_say_so(self):
        with mock.patch.object(syncpack, "lzma", None):
            self.assertEqual(syncpack.default_codec(), "zlib")
            stream = syncpack.pack_files("views", [file_item("PROGRESS.md", b"progress " * 50)])
            self.assertEqual(stream["codec"], "zlib")
            self.assertEqual(unpacked_stream(stream)[0]["files"][0]["path"], "PROGRESS.md")
            with self.assertRaises(ValueError):
                syncpack.pack_files("views", [file_item("PROGRESS.md", b"x")], codec="xz")
            result = plan(None, 0, {"views": stream}, self.rng)
            self.assertEqual(json.loads(result["slots"][0]["text"])["codec"], "zlib")

    def test_a_generated_year_round_trips_without_lzma(self):
        with mock.patch.object(syncpack, "lzma", None):
            head = AYearRoundTrip.check_round_trip(self)
        self.assertTrue(head["parts"])

    def test_a_zlib_record_reads_back_on_a_device_with_lzma(self):
        with mock.patch.object(syncpack, "lzma", None):
            store = ModelStore()
            store.commit(plan(None, 0, {"views": syncpack.pack_files("views", [file_item("PROGRESS.md", b"p")])},
                              self.rng))
        head, _ = store.head()
        self.assertEqual(sync_retired.unpack_record(head, store.slot_docs())["files"]["PROGRESS.md"]["data"], b"p")

    def test_an_xz_part_on_a_device_without_lzma_names_the_problem(self):
        store = ModelStore()
        store.commit(plan(None, 0, {"views": syncpack.pack_files("views", [file_item("PROGRESS.md", b"p")])},
                          self.rng))
        head, _ = store.head()
        with mock.patch.object(syncpack, "lzma", None):
            with self.assertRaises(EttaError) as caught:
                sync_retired.unpack_record(head, store.slot_docs())
        self.assertEqual(caught.exception.code, "E_SYNC_NEEDS_LZMA")
        self.assertIn("no lzma module", caught.exception.message)
        self.assertNotIsInstance(caught.exception, syncpack.Damaged)


# --- content and its keys -----------------------------------------------------------------------------

class ContentChangesTheKeys(TempFolder):

    def test_the_stream_checksum_changes_whenever_any_content_changes(self):
        rng = random.Random(11)
        seen = {}
        for trial in range(150):
            files = [file_item("lessons/algebra/%02d.md" % number, text_of(rng, rng.randrange(1, 30)),
                               BIG_TIME + rng.randrange(10 ** 6)) for number in range(rng.randrange(1, 6))]
            base = syncpack.pack_files("lessons-algebra", files)
            changed = [dict(item) for item in files]
            target = rng.randrange(len(changed))
            how = rng.choice(("byte", "time", "path", "add", "remove"))
            if how == "byte":
                data = bytearray(changed[target]["data"])
                spot = rng.randrange(len(data))
                data[spot] = (data[spot] + 1) % 256
                changed[target]["data"] = bytes(data)
            elif how == "time":
                changed[target]["mtime_ns"] = changed[target]["mtime_ns"] + 1
            elif how == "path":
                changed[target]["path"] = "lessons/algebra/renamed-%d.md" % trial
            elif how == "add":
                changed.append(file_item("lessons/algebra/new-%d.md" % trial, b""))
            elif len(changed) > 1:
                changed.pop(target)
            else:
                changed[target]["data"] += b"!"
            other = syncpack.pack_files("lessons-algebra", changed)
            self.assertNotEqual(base["sha"], other["sha"], "%s, trial %d" % (how, trial))
            for stream in (base, other):
                index = json.dumps(stream["index"], sort_keys=True)
                self.assertEqual(seen.setdefault(stream["sha"], index), index)

    def test_part_ids_carry_the_content_checksum_and_are_never_repeated(self):
        stream = syncpack.pack_files("views", [file_item("PROGRESS.md", b"p")])
        first = plan(None, 0, {"views": stream}, random.Random(1))["parts"]["views"]
        second = plan(None, 0, {"views": stream}, random.Random(2))["parts"]["views"]
        self.assertNotEqual(first, second)
        for pid in (first, second):
            self.assertEqual(syncids.part_id_key(pid), "views")
            self.assertTrue(pid.startswith("views_" + stream["sha"][:6]))


# --- words --------------------------------------------------------------------------------------------

class PlainWords(unittest.TestCase):

    def test_every_kind_of_part_is_described_in_plain_words(self):
        expected = {
            "core": "the learner's plan and progress",
            "log-2026-12-3": "the history of the week of December 15, 2026",
            "quiz-2026-12-3": "the quiz records from the week of December 15, 2026",
            "report-2028-02-5": "the quiz reports and quiz figures from the week of February 29, 2028",
            "lessons-algebra": "the lesson notes for algebra",
            "project-alg_proj_01": "the files of the project alg_proj_01",
            "charts": "the charts the learner drew",
            "views": "the dashboard and the progress page",
            "archive": "the files kept in the archive folder",      # C165: no import brings history there now
            "other": "the other files kept in the Etta folder",
            "loose": "changes saved from a copy that held only part of the record",
        }
        for key, words in expected.items():
            self.assertTrue(partkeys.is_key(key), key)
            self.assertTrue(syncpack.describe_key(key).startswith(words), key)
            if "-" in key and key not in ("lessons-algebra", "project-alg_proj_01"):
                self.assertNotIn(key, syncpack.describe_key(key))

    def test_errors_say_what_failed_and_what_to_do(self):
        error = syncpack.Damaged("quiz-2026-12-3", "slice 2 of 3 is missing", "quiz-2026-12-3_abcdef1234")
        self.assertEqual(error.code, "E_SYNC_DAMAGED")
        self.assertEqual(error.message, "The part of the shared record holding the quiz records from the week of "
                                        "December 15, 2026 failed its check: slice 2 of 3 is missing.")
        self.assertIn("sync next", error.fix)
        self.assertEqual(error.to_dict()["code"], "E_SYNC_DAMAGED")
        for made in (syncpack.newer_format(2), syncpack.wrong_record("another learner"),
                     syncpack.needs_lzma("core")):
            self.assertTrue(made.message.endswith(".") and made.fix.endswith("."))
            self.assertTrue(made.code.startswith("E_SYNC_"))


if __name__ == "__main__":
    unittest.main()
