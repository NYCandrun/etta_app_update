"""How the shared learner record talks to the store: the steps `sync next` prints, the files
a read saves, the retry key of each write, how a save is split into calls, and what a
refusal means.

From docs/design/SYNC.md:

  2.5  Calls and retry keys. The commit call holds the head (and, on a record's first save,
       its directory entry), every reused slot, and as many new slots as fit: at most 49
       documents and 900 KiB a call, or a smaller limit learned from a refusal. Earlier
       calls, only when the rest does not fit, hold new slots only. Every call carries a
       retry key: "etta_" and the first 40 hexadecimal characters of the SHA-256 of its
       paths, expected versions and file hashes, so the same key always means the same
       content.
  5.1  The steps, each in its generic form (an operation any artifact tool can make) and
       with Claude Code's exact tool (code_tool) and arguments (code_args):
         read   a listing, a query or a get, saved to a file
         write  documents from files, each with its expected version or "new"
         wait   a pause, after the store asked for one
         say    words for the tutor to give the learner
         ready  nothing more to do
       and the classes a refusal falls into: version conflict, too large, too many
       documents, rate, store full, no access, or unknown. A step is built with both
       forms and printed with one: for_surface leaves out the form the surface does not use.
  5.3  The files a read saves: one JSON object a line with id, data, version and updatedAt.
       Once a file is fully used it is removed, as best the surface allows, but only when
       every line in it belonged to this record.
  10   The smaller limit a surface's refusal teaches, down to one document a call.

Everything here is worked out from its arguments alone: nothing reads the learner's folder
or its sync state, and nothing calls the store. Three functions touch files they are given:
read_saved reads a file a read saved, document_from_file reads a file a save will send,
and remove_used removes saved files once they are fully used, as best it can.

Functions given bad input by the code that calls them raise ValueError, as the other
engine modules do for a mistake in the calling code. A saved file that cannot be read, or
a document the store would not send back, is EttaError: the tutor acts on those.

For the reviewer
----------------
What this module owns: the exact form of every step the tutor is handed (and so the
arguments Claude Code's tools are called with), the retry key, the split of a save's
documents into calls, the reading of saved files, and the meaning of a refusal's first line.

What it must never do: read the learner's folder or its sync state; call the store; say in
a write step which version the reply should give (the engine checks that number against
its plan); remove a file other than a saved read that was fully used.

Hold it to these:

  - A write step writes all of its documents or none, and each document carries the version
    it expects, or "new": no document is ever written without one.
  - The same retry key always means the same paths, expected versions and file contents.
  - plan_calls gives back the very dicts it was given, each once, with the head last in the
    last call. A reused slot is in the commit call, unless every document goes in a call of
    its own.
  - A call limit is never above the engine's budget, and never below one document or the
    bytes of one whole document a call.
  - classify_refusal reads the first line only: an error code decides, then an HTTP status,
    then the words, and anything else is UNKNOWN.
  - remove_used never raises for a file it cannot remove, and never removes anything inside
    a folder it was told to keep or inside the skill's own folder.

The best order to read it in: the step makers, list_step to for_surface; compute_retry_key;
call_limit, plan_calls and learn_limit; classify_refusal and the tables above it;
parse_saved; remove_used and _reason_to_keep.
"""

import hashlib
import json
import os
import re

from . import constants as C
from . import syncids
from .errors import EttaError

# --- the step format (section 5.1) -------------------------------------------------------------

STEP_READ = "read"
STEP_WRITE = "write"
STEP_WAIT = "wait"
STEP_SAY = "say"
STEP_READY = "ready"

OP_LIST = "list"        # every document directly in a collection, a page at a time
OP_QUERY = "query"      # the documents of a collection that match filters
OP_GET = "get"          # one document by its path
OP_WRITE = "write"      # documents from files, all of them or none

NEW = "new"             # the expected version of a document that must not exist yet (create-only)

SURFACE_CODE = "code"   # Claude Code: the step's code_tool and code_args are called exactly as printed
SURFACE_CHAT = "chat"   # a claude.ai chat: the generic form, made with the chat's own artifact tool
SURFACES = (SURFACE_CODE, SURFACE_CHAT)

# Claude Code's artifact tools, by the short names their schemas give them.
TOOL_LIST = "db_list"
TOOL_QUERY = "db_query"
TOOL_GET = "db_get"
TOOL_WRITE_FILES = "db_write_files"
_READ_TOOL = {OP_LIST: TOOL_LIST, OP_QUERY: TOOL_QUERY, OP_GET: TOOL_GET}
WRITE_OP = "set"        # every document is written whole, from a file (section 2.5)

# The operators the query tool takes, as its schema lists them.
QUERY_OPERATORS = ("==", "!=", "<", "<=", ">", ">=", "in", "not-in", "array-contains",
                   "eq", "ne", "lt", "lte", "gt", "gte")
_VALUE_LIST_OPERATORS = ("in", "not-in")

# What the tutor runs after a step. The text in angle brackets is for the tutor to fill in.
THEN_NEXT = "sync next"
THEN_SAVED = "sync next --saved <the file the read saved>"
IF_MORE = "sync next --saved <the file the read saved> --cursor <the nextCursor the reply gives>"
IF_NOTHING_SAVED = "sync next --saved none"
THEN_WROTE = "sync next --wrote <the version the reply gives for %s>"
# Single quotes: the store's error line is pasted into a shell command, and inside double quotes
# a shell would still run any $( ) or backticks the line holds.
IF_REFUSED = "sync next --refused '<the first line of the error>'"
IF_NO_REPLY = "sync next --lost"


def list_step(artifact, collection, cursor=None, then=THEN_SAVED, if_more=IF_MORE, if_nothing=IF_NOTHING_SAVED):
    """A read of every document directly in `collection`, saved to a file, one page at a time.
    `cursor` is the nextCursor of the page before (None for the first page)."""
    _check_artifact(artifact)
    _check_collection(collection)
    step = _read_head(OP_LIST, artifact)
    step["collection"] = collection
    step["limit"] = C.STORE_LIST_LIMIT
    return _read_tail(step, cursor, {"slug": artifact, "collection": collection, "limit": C.STORE_LIST_LIMIT},
                      then, if_more, if_nothing)


def query_step(artifact, collection, where, cursor=None, then=THEN_SAVED, if_more=IF_MORE,
               if_nothing=IF_NOTHING_SAVED):
    """A read of the documents in `collection` that match every filter in `where`, saved to a
    file. `where` is a list of [field, operator, value]; an "in" or "not-in" filter takes a
    list of at most STORE_IN_FILTER_MAX_VALUES values (use query_steps to split a longer one).
    A page after the first must repeat the same `where`, with the cursor the page before gave."""
    _check_artifact(artifact)
    _check_collection(collection)
    filters = _checked_where(where)
    step = _read_head(OP_QUERY, artifact)
    step["collection"] = collection
    step["where"] = [[field, op, _copy(value)] for field, op, value in filters]
    step["limit"] = C.STORE_LIST_LIMIT
    args = {"slug": artifact, "collection": collection,
            "where": [{"field": field, "op": op, "value": _copy(value)} for field, op, value in filters],
            "limit": C.STORE_LIST_LIMIT}
    return _read_tail(step, cursor, args, then, if_more, if_nothing)


def query_steps(artifact, collection, field, values, also=(), then=THEN_SAVED, if_more=IF_MORE,
                if_nothing=IF_NOTHING_SAVED):
    """The queries that read every document whose `field` is one of `values` (for example
    every slot of a list of part ids): one query for each group of at most
    STORE_IN_FILTER_MAX_VALUES values, because the store's "in" filter takes no more.
    Repeated values are asked for once. `also` holds further filters every query keeps.
    No values, no queries."""
    _check_field(field)
    return [query_step(artifact, collection, [[field, "in", group]] + [list(item) for item in also],
                       then=then, if_more=if_more, if_nothing=if_nothing)
            for group in split_values(values)]


def split_values(values, size=None):
    """`values` without repeats, in their first order, in groups of at most `size` (by default
    STORE_IN_FILTER_MAX_VALUES, the most an "in" filter takes)."""
    size = C.STORE_IN_FILTER_MAX_VALUES if size is None else size
    if isinstance(size, bool) or not isinstance(size, int) or size < 1:
        raise ValueError("a group holds at least one value, not %r" % (size,))
    if isinstance(values, (str, bytes)) or not isinstance(values, (list, tuple)):
        raise ValueError("the values of an \"in\" filter are a list, not %r" % (type(values).__name__,))
    unique, seen = [], set()
    for value in values:
        try:
            mark = json.dumps(value, sort_keys=True, allow_nan=False)
        except (TypeError, ValueError):
            raise ValueError("%r cannot be sent as JSON" % (value,))
        if mark not in seen:
            seen.add(mark)
            unique.append(value)
    return [unique[start:start + size] for start in range(0, len(unique), size)]


def get_step(artifact, path, cursor=None, then=THEN_SAVED, if_more=IF_MORE, if_nothing=IF_NOTHING_SAVED):
    """A read of one document by its path, saved to a file. A document too large for one
    answer comes in parts: `cursor` is the nextCursor of the part before."""
    _check_artifact(artifact)
    _check_document_path(path)
    step = _read_head(OP_GET, artifact)
    step["path"] = path
    return _read_tail(step, cursor, {"slug": artifact, "path": path}, then, if_more, if_nothing)


def write_step(artifact, documents, retry_key=None, then=None, if_refused=IF_REFUSED, if_no_reply=IF_NO_REPLY):
    """One write call: every document in `documents` is written whole from its file, all of
    them or none.

    Each document is a dict with "path" (the store path), "from_file" (the absolute path of
    the file holding it as one JSON object), "expect_version" (the version the document must
    have, or NEW for one that must not exist yet) and, unless `retry_key` is given, "sha256"
    (of the file's bytes) for the call's retry key. Extra fields (such as "bytes") are not
    printed.

    The tutor confirms the call with the version the reply gives for the head, or, in a call
    without the head, for the call's last document. The step never says which number to
    expect: the engine checks the number against its plan.
    """
    _check_artifact(artifact)
    if not isinstance(documents, (list, tuple)) or not documents:
        raise ValueError("a write holds at least one document")
    if len(documents) > C.STORE_CALL_MAX_DOCUMENTS:
        raise ValueError("a write holds at most %d documents, not %d" % (C.STORE_CALL_MAX_DOCUMENTS, len(documents)))
    checked = [_checked_document(item, need_file=True, need_hash=retry_key is None, need_bytes=False)
               for item in documents]
    _check_unique_paths(checked)
    key = compute_retry_key(checked) if retry_key is None else retry_key
    if not is_retry_key(key):
        raise ValueError("%r is not a retry key (\"etta_\" and 40 hexadecimal characters)" % (key,))
    heads = [item for item in checked if _is_head_path(item["path"])]
    confirm = heads[0]["path"] if heads else checked[-1]["path"]
    files = []
    for item in checked:
        entry = {"op": WRITE_OP, "path": item["path"], "file_path": item["from_file"]}
        if item["expect_version"] != NEW:
            entry["ifVersion"] = item["expect_version"]
        files.append(entry)
    return {
        "step": STEP_WRITE, "op": OP_WRITE, "artifact": artifact,
        "documents": [{"path": item["path"], "from_file": item["from_file"],
                       "expect_version": item["expect_version"]} for item in checked],
        "retry_key": key,
        "code_tool": TOOL_WRITE_FILES,
        "code_args": {"slug": artifact, "files": files, "idempotencyKey": key},
        "then": then if then is not None else THEN_WROTE % confirm,
        "if_refused": if_refused, "if_no_reply": if_no_reply,
    }


def write_steps(artifact, documents, limit=None):
    """The write steps of a whole save: its documents split into calls by plan_calls (the
    commit call, holding the head, last), each call with its own retry key."""
    return [write_step(artifact, call) for call in plan_calls(documents, limit)]


def wait_step(seconds=None, then=THEN_NEXT):
    """A pause the store asked for (by default RATE_WAIT_SECONDS), then the next step."""
    seconds = C.RATE_WAIT_SECONDS if seconds is None else seconds
    if isinstance(seconds, bool) or not isinstance(seconds, int) or seconds < 1:
        raise ValueError("a wait lasts a whole number of seconds from 1, not %r" % (seconds,))
    return {"step": STEP_WAIT, "seconds": seconds, "then": _checked_then(then)}


def say_step(text, then=THEN_NEXT):
    """Words for the tutor to give the learner, then the next step."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("a say step needs the words to say")
    return {"step": STEP_SAY, "text": text, "then": _checked_then(then)}


def ready_step(**fields):
    """Nothing more to do. Any fields given (for example what was loaded) are printed with it."""
    if "step" in fields:
        raise ValueError("a ready step's kind is fixed")
    out = {"step": STEP_READY}
    out.update(fields)
    return out


# The fields of a read or a write step that say in the generic form what "code_args" says for
# Claude Code's tool: the documents of a write and its retry key; where a read looks, how far,
# and that its result goes to a file.
GENERIC_FIELDS = ("documents", "retry_key", "collection", "where", "limit", "path", "cursor", "save_to_file")
CODE_FIELDS = ("code_tool", "code_args")


def for_surface(step, surface):
    """The step as printed for one surface: each gets one form of the operation, not both.

    In a chat the tutor makes the generic operation with the chat's own artifact tool, so
    Claude Code's tool and arguments are left out. In Claude Code the tutor calls the tool with
    the arguments exactly as printed, so the generic form of the same thing is left out
    (GENERIC_FIELDS; on a save it was about two fifths of the step). A step with no tool to
    call (wait, say, ready) is the same on both. The step itself is not changed: what the
    engine keeps of it (step.json) is the whole step."""
    if surface not in SURFACES:
        raise ValueError("a surface is one of %s, not %r" % (", ".join(SURFACES), surface))
    if not isinstance(step, dict):
        raise ValueError("a step is a JSON object")
    if surface == SURFACE_CODE:
        left_out = GENERIC_FIELDS if "code_args" in step else ()
    else:
        left_out = CODE_FIELDS
    return dict((name, value) for name, value in step.items() if name not in left_out)


def _read_head(op, artifact):
    """The fields every read step begins with."""
    return {"step": STEP_READ, "op": op, "artifact": artifact}


def _read_tail(step, cursor, args, then, if_more, if_nothing):
    """Finish a read step and return it: the cursor of the page before (if there was one), that
    the reply is saved to a file, Claude Code's tool with its arguments (`args`, which is
    completed here), and what to run afterward."""
    if cursor is not None:
        if not isinstance(cursor, str) or not cursor:
            raise ValueError("a cursor is the text a reply gave as its nextCursor, not %r" % (cursor,))
        step["cursor"] = cursor
        args["cursor"] = cursor
    step["save_to_file"] = True
    args["as_file"] = True
    step["code_tool"] = _READ_TOOL[step["op"]]
    step["code_args"] = args
    step["then"] = _checked_then(then)
    step["if_more"] = _checked_then(if_more)
    step["if_nothing"] = _checked_then(if_nothing)
    return step


def _checked_then(text):
    """The command to run next, checked to be text that says something."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("what to run next is a command, not %r" % (text,))
    return text


def _checked_where(where):
    """The filters of a query as (field, operator, value), each checked: a top-level field, an
    operator the query tool takes and a value that can be sent as JSON. An "in" or "not-in"
    filter takes 1 to STORE_IN_FILTER_MAX_VALUES values, which are copied into a new list."""
    if not isinstance(where, (list, tuple)) or not where:
        raise ValueError("a query needs at least one filter, each [field, operator, value]")
    out = []
    for item in where:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise ValueError("a filter is [field, operator, value], not %r" % (item,))
        field, op, value = item
        _check_field(field)
        if op not in QUERY_OPERATORS:
            raise ValueError("%r is not an operator the query tool takes (%s)" % (op, ", ".join(QUERY_OPERATORS)))
        if op in _VALUE_LIST_OPERATORS:
            if not isinstance(value, (list, tuple)) or not value:
                raise ValueError("an %s filter takes a list of values" % op)
            if len(value) > C.STORE_IN_FILTER_MAX_VALUES:
                raise ValueError("an %s filter takes at most %d values, not %d: split it with query_steps"
                                 % (op, C.STORE_IN_FILTER_MAX_VALUES, len(value)))
            value = list(value)
        _check_json(value)
        out.append((field, op, value))
    return out


def _check_field(field):
    """ValueError unless `field` names a top-level field: text without "." or "/"."""
    if not isinstance(field, str) or not field or "." in field or "/" in field:
        raise ValueError("a filter names a top-level field of the document, not %r" % (field,))


def _check_json(value):
    """ValueError unless `value` can be written as JSON (a NaN or an infinity cannot)."""
    try:
        json.dumps(value, allow_nan=False)
    except (TypeError, ValueError):
        raise ValueError("%r cannot be sent as JSON" % (value,))


def _copy(value):
    """A deep copy of a JSON value, made by writing and reading it, so a tuple comes back as a list."""
    return json.loads(json.dumps(value))


# --- store paths ----------------------------------------------------------------------------------

def _segments(path):
    """The parts of a store path between its slashes, or None when it is not a plain path: text
    with no empty part, no "." or ".." and no part with white space at either end."""
    if not isinstance(path, str) or not path or path.startswith("/") or path.endswith("/"):
        return None
    parts = path.split("/")
    if any(part in ("", ".", "..") or part != part.strip() for part in parts):
        return None
    return parts


def _check_document_path(path):
    """The parts of a document's path (collection and id pairs, so an even number); ValueError
    for anything else."""
    parts = _segments(path)
    if parts is None or len(parts) % 2:
        raise ValueError("%r is not a document's path (collection/id, an even number of parts)" % (path,))
    return parts


def _check_collection(path):
    """ValueError unless `path` is a collection's path (an odd number of parts)."""
    parts = _segments(path)
    if parts is None or not len(parts) % 2:
        raise ValueError("%r is not a collection's path (an odd number of parts)" % (path,))


def _check_artifact(artifact):
    """ValueError unless `artifact` is a slug: text with no white space anywhere in it."""
    if not isinstance(artifact, str) or not artifact or artifact != artifact.strip() or any(
            ch.isspace() for ch in artifact):
        raise ValueError("an artifact is named by its slug, not %r" % (artifact,))


def _is_head_path(path):
    """Whether a store path is a record's head: etta/<record id>/p/head."""
    parts = _segments(path)
    return parts is not None and len(parts) == 4 and parts[0] == syncids.STORE_ROOT \
        and parts[2] == syncids.PARTS_COLLECTION and parts[3] == syncids.HEAD_NAME


def _is_entry_path(path):
    """Whether a store path is a record's directory entry: etta/<record id>."""
    parts = _segments(path)
    return parts is not None and len(parts) == 2 and parts[0] == syncids.STORE_ROOT


def _record_of(path):
    """The record id in a store path under etta/, or None for a path that is not under it."""
    parts = _segments(path)
    return parts[1] if parts is not None and len(parts) >= 2 and parts[0] == syncids.STORE_ROOT else None


# --- the documents of a save ------------------------------------------------------------------------

def planned_document(path, from_file, expect_version, content):
    """A document a save will send, described for plan_calls and write_step, from the bytes
    the engine wrote to `from_file`: {"path", "from_file", "expect_version", "bytes", "sha256"}."""
    if isinstance(content, str):
        content = content.encode("utf-8")
    if not isinstance(content, (bytes, bytearray)):
        raise ValueError("a document's content is the bytes written to its file")
    return _checked_document({"path": path, "from_file": from_file, "expect_version": expect_version,
                              "bytes": len(content), "sha256": hashlib.sha256(bytes(content)).hexdigest()},
                             need_file=True, need_hash=True, need_bytes=True)


def document_from_file(path, from_file, expect_version):
    """The same, measured from the file itself (its size and SHA-256)."""
    if not isinstance(from_file, str) or not os.path.isabs(from_file):
        raise ValueError("a document's file is given by its absolute path, not %r" % (from_file,))
    digest, size = hashlib.sha256(), 0
    with open(from_file, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    return _checked_document({"path": path, "from_file": from_file, "expect_version": expect_version,
                              "bytes": size, "sha256": digest.hexdigest()},
                             need_file=True, need_hash=True, need_bytes=True)


def _checked_document(item, need_file, need_hash, need_bytes):
    """A document to write, checked and returned as it was given. Its path and expected version
    are always checked; its file (an absolute path), its SHA-256 and its size (at most
    STORE_DOCUMENT_MAX_BYTES) only when the caller needs them."""
    if not isinstance(item, dict):
        raise ValueError("a document to write is a dict with path, from_file and expect_version")
    _check_document_path(item.get("path"))
    expect = item.get("expect_version")
    if expect != NEW and (isinstance(expect, bool) or not isinstance(expect, int) or expect < 1):
        raise ValueError("%s: the expected version is a whole number from 1, or %r for a new document, not %r"
                         % (item.get("path"), NEW, expect))
    if need_file:
        from_file = item.get("from_file")
        if not isinstance(from_file, str) or not os.path.isabs(from_file):
            raise ValueError("%s: the tools take a document's file by its absolute path, not %r"
                             % (item["path"], from_file))
    if need_hash:
        sha = item.get("sha256")
        if not isinstance(sha, str) or re.fullmatch(r"[0-9a-fA-F]{64}", sha) is None:
            raise ValueError("%s: the file's SHA-256 is 64 hexadecimal characters, not %r" % (item["path"], sha))
    if need_bytes:
        size = item.get("bytes")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ValueError("%s: a document's size is a whole number of bytes, not %r" % (item["path"], size))
        if size > C.STORE_DOCUMENT_MAX_BYTES:
            raise ValueError("%s: %d bytes is over the store's limit of %d bytes a document"
                             % (item["path"], size, C.STORE_DOCUMENT_MAX_BYTES))
    return item


def _check_unique_paths(documents):
    """ValueError when two of the documents have the same store path."""
    seen = set()
    for item in documents:
        if item["path"] in seen:
            raise ValueError("%s is written twice in one save" % item["path"])
        seen.add(item["path"])


# --- retry keys (section 2.5) ------------------------------------------------------------------------

RETRY_KEY_PREFIX = "etta_"
RETRY_KEY_HEX_CHARS = 40
_RETRY_KEY = re.compile(r"%s[0-9a-f]{%d}" % (re.escape(RETRY_KEY_PREFIX), RETRY_KEY_HEX_CHARS))


def compute_retry_key(documents):
    """The retry key of a write call: "etta_" and the first 40 hexadecimal characters of the
    SHA-256 of the call's content, which is each document's path, expected version and file
    SHA-256. The order of the documents does not matter. The same key therefore only ever
    goes with the same content; a plan made afresh has new part ids, so new files, so a new
    key."""
    if not isinstance(documents, (list, tuple)) or not documents:
        raise ValueError("a retry key is for a call of at least one document")
    checked = [_checked_document(item, need_file=False, need_hash=True, need_bytes=False) for item in documents]
    _check_unique_paths(checked)
    content = sorted([item["path"], item["expect_version"], item["sha256"].lower()] for item in checked)
    text = json.dumps(content, separators=(",", ":"), ensure_ascii=True)
    return RETRY_KEY_PREFIX + hashlib.sha256(text.encode("ascii")).hexdigest()[:RETRY_KEY_HEX_CHARS]


def is_retry_key(text):
    """Whether `text` has the form of a retry key, as compute_retry_key makes one."""
    return isinstance(text, str) and _RETRY_KEY.fullmatch(text) is not None


# --- the call budget (sections 2.5 and 10) --------------------------------------------------------------

LIMIT_DOCUMENTS = "documents"   # the fields of a per-call limit, as link.json keeps one learned from a refusal
LIMIT_BYTES = "bytes"


def call_limit(learned=None):
    """The limit each write call keeps to: CALL_BUDGET_DOCUMENTS and CALL_BUDGET_BYTES, or a
    smaller limit learned from a refusal on this surface ({"documents": n, "bytes": n}, either
    or both, as link.json keeps it). A learned value that is not a whole number from 1 is
    ignored. The byte limit never falls below STORE_DOCUMENT_MAX_BYTES, so any document the
    store takes can always be sent on its own."""
    documents, size = C.CALL_BUDGET_DOCUMENTS, C.CALL_BUDGET_BYTES
    if isinstance(learned, dict):
        wanted = _whole_number(learned.get(LIMIT_DOCUMENTS))
        if wanted is not None and wanted >= 1:
            documents = min(documents, wanted)
        wanted = _whole_number(learned.get(LIMIT_BYTES))
        if wanted is not None and wanted >= 1:
            size = min(size, max(C.STORE_DOCUMENT_MAX_BYTES, wanted))
    return {LIMIT_DOCUMENTS: documents, LIMIT_BYTES: size}


def room_beside_head(limit=None, head_bytes=0, entry_bytes=None):
    """How much the commit call can hold besides the head (and the directory entry, on a first
    save, when `entry_bytes` is given): {"documents", "bytes"}. Slots reused from `free` are
    written only in the commit call, so a plan should reuse no more than this."""
    limit = call_limit(limit)
    fixed = [head_bytes] + ([] if entry_bytes is None else [entry_bytes])
    for size in fixed:
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ValueError("a document's size is a whole number of bytes, not %r" % (size,))
    return {LIMIT_DOCUMENTS: max(0, limit[LIMIT_DOCUMENTS] - len(fixed)),
            LIMIT_BYTES: max(0, limit[LIMIT_BYTES] - sum(fixed))}


def plan_calls(documents, limit=None):
    """A save's documents split into write calls, in the order to send them; the last call is
    the commit call, which holds the head.

    Each document is a dict with "path", "expect_version" (a whole number, or NEW) and "bytes"
    (its size exactly as sent); the same dicts come back, grouped. `limit` is a learned limit
    as call_limit takes it.

    - The commit call holds the head, the directory entry etta/<record id> if the save writes
      one, every document written with an expected version (a slot reused from `free`), and
      as many new slots as fit.
    - New slots that do not fit go first, in earlier calls, packed as tightly as they go.
    - When the head, the directory entry and the reused slots do not all fit in one call
      (a surface that takes one document a call, or a small learned limit), every document
      goes in a call of its own: new slots first, then reused slots, then the directory
      entry, then the head (section 10). A save stopped partway then leaves only slots no
      head names, which section 2.6 deals with.
    """
    limit = call_limit(limit)
    if not isinstance(documents, (list, tuple)) or not documents:
        raise ValueError("a save writes at least its head")
    docs = [_checked_document(item, need_file=False, need_hash=False, need_bytes=True) for item in documents]
    _check_unique_paths(docs)
    head = _head_of_one_record(docs)
    entries = [item for item in docs if _is_entry_path(item["path"])]
    order = dict((id(item), number) for number, item in enumerate(docs))
    reused = [item for item in docs if item is not head and item not in entries and item["expect_version"] != NEW]
    new = [item for item in docs if item is not head and item not in entries and item["expect_version"] == NEW]
    fixed = reused + entries + [head]
    room_documents = limit[LIMIT_DOCUMENTS] - len(fixed)
    room_bytes = limit[LIMIT_BYTES] - sum(item["bytes"] for item in fixed)
    if room_documents < 0 or room_bytes < 0:
        return [[item] for item in new + reused + entries + [head]]
    beside, earlier = _packed_new_slots(new, order, room_documents, room_bytes, limit)
    calls = [sorted(call, key=lambda item: order[id(item)]) for call in earlier]
    calls.sort(key=lambda call: order[id(call[0])])
    calls.append(sorted(beside, key=lambda item: order[id(item)]) + reused + entries + [head])
    return calls


def _head_of_one_record(docs):
    """The head among a save's documents, once they are seen to be the documents of one record
    under etta/ with exactly one head among them."""
    records = set(_record_of(item["path"]) for item in docs)
    if len(records) != 1 or None in records:
        raise ValueError("one save writes the documents of one record under %s/, not %s"
                         % (syncids.STORE_ROOT, sorted(str(rec) for rec in records)))
    heads = [item for item in docs if _is_head_path(item["path"])]
    if len(heads) != 1:
        raise ValueError("a save writes its head exactly once, not %d times" % len(heads))
    return heads[0]


def _packed_new_slots(new, order, room_documents, room_bytes, limit):
    """Where a save's new slots go: (those that fit in the commit call, which has room for
    `room_documents` more documents and `room_bytes` more bytes; the earlier calls that hold
    the rest). Each new slot, largest first, goes beside the head if it still fits there,
    else into the first earlier call with room for it, else into a new earlier call. `order`
    maps the id() of each document to its place in the list given."""
    # Largest first, so the calls are packed tightly; ties keep the order given.
    by_size = sorted(new, key=lambda item: (-item["bytes"], order[id(item)]))
    beside, earlier = [], []
    for item in by_size:
        if room_documents >= 1 and item["bytes"] <= room_bytes:
            beside.append(item)
            room_documents -= 1
            room_bytes -= item["bytes"]
            continue
        for call in earlier:
            if len(call) < limit[LIMIT_DOCUMENTS] and sum(other["bytes"] for other in call) + item["bytes"] \
                    <= limit[LIMIT_BYTES]:
                call.append(item)
                break
        else:
            earlier.append([item])
    return beside, earlier


def call_bytes(call):
    """The bytes of documents in one call, as plan_calls counts them."""
    return sum(item["bytes"] for item in call)


def learn_limit(kind, sent_documents, sent_bytes, current=None, first_line=""):
    """The smaller per-call limit a refusal teaches (section 10), to keep in link.json and use
    for the rest of the sitting (the next `sync next --start` forgets it: the kind of a refusal
    is read from its wording, and a limit learned from a line misread must not last); None when
    nothing smaller can be tried.

    `kind` is TOO_MANY_DOCUMENTS or TOO_LARGE (from classify_refusal); `sent_documents` and
    `sent_bytes` describe the refused call; `current` is the limit it was planned with. The
    limit the refusal states ("over 10 a call", "over 600,000 bytes a call") is taken when it
    is below what was sent; otherwise the refused call's size is halved. Every learned limit is
    below the refused call in documents or in bytes, so the same call is never planned again,
    and repeated refusals end at one document a call. A call of one document that is still
    refused has nothing smaller to try: the save cannot be made on this surface.
    """
    if kind not in (TOO_MANY_DOCUMENTS, TOO_LARGE):
        raise ValueError("only a refusal for too many documents or too large a call teaches a limit, not %r"
                         % (kind,))
    for name, value in (("documents", sent_documents), ("bytes", sent_bytes)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("the refused call's %s are a whole number, not %r" % (name, value))
    limit = call_limit(current)
    if sent_documents <= 1:
        return None
    stated = stated_call_limit(first_line).get(LIMIT_DOCUMENTS if kind == TOO_MANY_DOCUMENTS else LIMIT_BYTES)
    if kind == TOO_MANY_DOCUMENTS:
        wanted = stated if stated is not None and stated < sent_documents else sent_documents // 2
        limit[LIMIT_DOCUMENTS] = max(1, min(limit[LIMIT_DOCUMENTS], wanted))
        return limit
    wanted = stated if stated is not None and stated < sent_bytes else sent_bytes // 2
    limit[LIMIT_BYTES] = max(C.STORE_DOCUMENT_MAX_BYTES, min(limit[LIMIT_BYTES], wanted))
    if limit[LIMIT_BYTES] >= sent_bytes:
        # The bytes cannot go lower than one whole document, so send fewer documents instead.
        limit[LIMIT_DOCUMENTS] = max(1, min(limit[LIMIT_DOCUMENTS], sent_documents - 1))
    return limit


_UNIT_BYTES = {"": 1, "b": 1, "byte": 1, "bytes": 1, "kb": 1000, "kib": 1024, "mb": 1000000, "mib": 1048576}
_UNIT_DOCUMENTS = ("documents", "document", "files", "file", "writes", "write", "items", "item")
_STATED = re.compile(
    r"\b(?:over|more than|above|exceeds?|exceeding|at most|maximum(?: of| is)?|max(?: of| is)?|"
    r"limit(?: of| is)?|up to)\s*:?\s*(\d[\d,]*(?:\.\d+)?)\s*"
    r"(bytes|byte|b|kib|kb|mib|mb|documents|document|files|file|writes|write|items|item)?"
    r"(?:\s+of documents)?\s+(?:a|per|each|in one|in a|for one|for each)\s+(?:call|request|write)\b")


def stated_call_limit(first_line):
    """The per-call limit a refusal's first line states, if it states one:
    {"documents": n} for "over 10 a call" or "at most 10 documents per call",
    {"bytes": n} for "over 600,000 bytes a call" or "over 960 KiB a call", otherwise {}.
    A number with no unit counts documents; a byte limit needs a unit."""
    line = _first_line(first_line).lower()
    for match in _STATED.finditer(line):
        number, unit = match.group(1), match.group(2) or ""
        try:
            value = float(number.replace(",", ""))
        except ValueError:
            continue
        if unit in _UNIT_DOCUMENTS or unit == "":
            if value >= 1 and value == int(value):
                return {LIMIT_DOCUMENTS: int(value)}
            continue
        size = int(value * _UNIT_BYTES[unit])
        if size >= 1:
            return {LIMIT_BYTES: size}
    return {}


def _whole_number(value):
    """An integer from an integer or a whole double (JSON may give either), else None. True and
    false are not numbers."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value and value not in (float("inf"), float("-inf")) \
            and value == int(value):
        return int(value)
    return None


# --- what a refusal means (section 5.1) ----------------------------------------------------------------

VERSION_CONFLICT = "version_conflict"       # another device saved first: a version is not the one expected
TOO_LARGE = "too_large"                     # a document or the call is larger than this surface takes
TOO_MANY_DOCUMENTS = "too_many_documents"   # the call holds more documents than this surface takes
RATE = "rate"                               # too many calls too quickly: wait, then plan afresh
STORE_FULL = "store_full"                   # the artifact's store has reached its limit
NO_ACCESS = "no_access"                     # this surface may not use the artifact or its database
UNKNOWN = "unknown"                         # anything else: read the head and tell the learner plainly
REFUSAL_KINDS = (VERSION_CONFLICT, TOO_LARGE, TOO_MANY_DOCUMENTS, RATE, STORE_FULL, NO_ACCESS, UNKNOWN)

# Each kind in plain words, for the engine's messages.
REFUSAL_WORDS = {
    VERSION_CONFLICT: "another device saved first",
    TOO_LARGE: "the save was larger than this surface takes in one call",
    TOO_MANY_DOCUMENTS: "the save held more documents than this surface takes in one call",
    RATE: "the store asked for a pause between calls",
    STORE_FULL: "the store that keeps the shared record is full",
    NO_ACCESS: "this surface is not allowed to use the shared record",
    UNKNOWN: "the store refused the save for a reason Etta does not recognize",
}

# Error codes a store or a tool may start its message with, and what each means.
_CODES = {
    "version_mismatch": VERSION_CONFLICT, "version_conflict": VERSION_CONFLICT,
    "precondition_failed": VERSION_CONFLICT, "failed_precondition": VERSION_CONFLICT,
    "already_exists": VERSION_CONFLICT,
    "too_large": TOO_LARGE, "payload_too_large": TOO_LARGE, "document_too_large": TOO_LARGE,
    "request_too_large": TOO_LARGE, "file_too_large": TOO_LARGE, "entity_too_large": TOO_LARGE,
    "request_entity_too_large": TOO_LARGE, "content_too_large": TOO_LARGE,
    "too_many_documents": TOO_MANY_DOCUMENTS, "too_many_files": TOO_MANY_DOCUMENTS,
    "too_many_writes": TOO_MANY_DOCUMENTS, "too_many_items": TOO_MANY_DOCUMENTS,
    "too_many_ops": TOO_MANY_DOCUMENTS,
    "rate_limited": RATE, "rate_limit": RATE, "rate_limit_exceeded": RATE, "too_many_requests": RATE,
    "quota_exceeded": STORE_FULL, "storage_full": STORE_FULL, "database_full": STORE_FULL,
    "store_full": STORE_FULL, "storage_limit_exceeded": STORE_FULL, "insufficient_storage": STORE_FULL,
    "storage_quota_exceeded": STORE_FULL,
    "permission_denied": NO_ACCESS, "access_denied": NO_ACCESS, "not_owner": NO_ACCESS,
    "artifact_not_found": NO_ACCESS, "no_database": NO_ACCESS,
    "invalid_argument": UNKNOWN, "internal_error": UNKNOWN, "file_not_found": UNKNOWN, "not_found": UNKNOWN,
    "deadline_exceeded": UNKNOWN, "bad_request": UNKNOWN, "server_error": UNKNOWN,
}
# A code is a word joined by underscores, not part of a file's path or name.
_CODE_TOKEN = re.compile(r"(?<![a-z0-9_./\\-])[a-z]+(?:_[a-z]+)+(?![a-z0-9_/\\-]|\.[a-z0-9])")
_HTTP_STATUS = re.compile(r"\b(?:status|http|error|code)\b\D{0,10}\b([45]\d\d)\b")
_STATUS_KINDS = {"409": VERSION_CONFLICT, "412": VERSION_CONFLICT, "413": TOO_LARGE, "429": RATE,
                 "401": NO_ACCESS, "403": NO_ACCESS, "507": STORE_FULL}
# Words that give the kind away when there is no code, checked in this order. Nearly all of
# these are guesses at what a store might say (two real lines are on record), so a word that
# is common in other senses decides only with its context: "conflict" with "version", "rate"
# with "limit" or "quota", "quota" with the store it is a quota of. A line that names none of
# them is UNKNOWN, which reads the head and tells the learner plainly. A wrong guess costs
# more than that: a wrong reason given to the learner, or a smaller call limit learned.
_KEYWORDS = (
    (VERSION_CONFLICT, (r"version[ _-]?(?:mismatch|conflict)", r"\bprecondition",
                        r"\balready exists\b", r"\bexpected version\b", r"\bifversion\b")),
    (RATE, (r"rate[ _-]?limit", r"\brate quota\b", r"\btoo many requests\b", r"\bthrottl", r"\bslow down\b")),
    (STORE_FULL, (r"\b(?:storage|database|store)\b.{0,40}\bquota\b", r"\bquota\b.{0,40}\b(?:storage|database|store)\b",
                  r"\bis full\b", r"\bstorage (?:limit|full|exceeded)", r"\bout of (?:space|storage)\b",
                  r"\bno space\b", r"\binsufficient storage\b", r"\bover its limit\b",
                  r"\b(?:database|store|storage)(?:'s)? (?:limit|capacity)\b")),
    (TOO_MANY_DOCUMENTS, (r"\btoo many (?:documents|files|writes|items|ops|operations)\b",
                          r"\b(?:at most|more than|over|maximum of|max(?:imum)?)\s+\d+\s+"
                          r"(?:documents|files|writes|items|elements?|element\(s\))")),
    (TOO_LARGE, (r"\btoo (?:large|big)\b", r"\bpayload too\b", r"\bsize limit\b", r"\blarger than\b",
                 r"\bover [\d,.]+ ?(?:bytes|kib|kb|mib|mb)\b", r"\bexceeds?\b.*\b(?:size|bytes?|kib|kb|mib|mb)\b")),
    (NO_ACCESS, (r"\bpermission", r"\bforbidden\b", r"\bnot allowed\b", r"\baccess denied\b",
                 r"\b(?:do not|don't|does not|doesn't) have access\b", r"\bno access\b", r"\bunauthori[sz]ed\b",
                 r"\bunauthenticated\b", r"\bnot authori[sz]ed\b", r"\bnot the owner\b", r"\bartifact not found\b",
                 r"\bno such artifact\b", r"\bdeclares no database\b", r"\b(?:paid|pro) plan\b")),
)


def classify_refusal(first_line):
    """Which kind of refusal the first line of a store's error is: one of REFUSAL_KINDS.

    An error code in the line (such as version_mismatch or quota_exceeded) decides first, then
    an HTTP status (409, 413, 429, 403 and the like), then the words used. Anything else, an
    empty line included, is UNKNOWN: the engine then reads the head and tells the learner
    plainly."""
    line = _first_line(first_line).lower()
    if not line:
        return UNKNOWN
    code = refusal_code(line)
    if code is not None:
        return _CODES[code]
    for match in _HTTP_STATUS.finditer(line):
        if match.group(1) in _STATUS_KINDS:
            return _STATUS_KINDS[match.group(1)]
    for kind, patterns in _KEYWORDS:
        if any(re.search(pattern, line) for pattern in patterns):
            return kind
    return UNKNOWN


def refusal_code(first_line):
    """The first error code the line names that this module knows (for example
    "file_not_found", which classify_refusal counts as UNKNOWN), or None."""
    line = _first_line(first_line).lower()
    for match in _CODE_TOKEN.finditer(line):
        if match.group(0) in _CODES:
            return match.group(0)
    return None


def _first_line(text):
    """The first line of a store's error that holds anything, without quotes around it; "" when
    there is none or the error is not text."""
    if not isinstance(text, str):
        return ""
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.strip().strip("\"'`").strip()
        if line:
            return line
    return ""


# --- saved files (section 5.3) -------------------------------------------------------------------------

_UTF8_BOM = b"\xef\xbb\xbf"
# The fields of the summary line some tools put in a saved file: neither a document nor a
# reason to keep the file.
_SUMMARY_FIELDS = frozenset(("count", "nextCursor", "cursor", "notice", "exists", "version", "updatedAt"))
_UNREADABLE = object()


def read_saved(path, collection=None, allow_too_large=False):
    """The documents in a file an artifact tool saved (a listing, a query or a get).

    Returns what parse_saved returns, with "file", the file's absolute path, for remove_used.
    A file that cannot be read raises E_BAD_FILE."""
    if not isinstance(path, str) or not path:
        raise ValueError("a saved file is given by its path, not %r" % (path,))
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except OSError as exc:
        raise EttaError("E_BAD_FILE", "Cannot read the saved file %s: %s." % (path, exc.strerror or exc),
                        "Check the path the read tool gave and run the same sync next command with it; if the "
                        "file is gone, make the read again.")
    result = parse_saved(raw, name=path, collection=collection, allow_too_large=allow_too_large)
    result["file"] = os.path.abspath(path)
    return result


def parse_saved(raw, name="the saved file", collection=None, allow_too_large=False):
    """The documents in the bytes of a saved file, as both surfaces were seen to write them:
    one JSON object a line with id, data, version and updatedAt (and a notice, ignored).

    - A line counts as a document when it is an object with "id" (text; its last segment, after
      the last "/", is the document's id) and "data" (an object).
    - Other lines are skipped and counted; blank lines are not counted. A line that is only a
      tool's summary (count, nextCursor and the like) is skipped too, and counted as well in
      "summaries".
    - A file that is a single JSON object (written over several lines) is accepted, and so is
      one JSON list of such objects.
    - A byte-order mark at the start and Windows line endings are tolerated.
    - A line with tooLarge and no data is a document the store would not send back in a
      listing. That raises E_SYNC_TOO_LARGE naming every such document (the error's
      `documents` lists their paths), unless `allow_too_large`, when they are returned in
      "too_large" instead. `collection`, if given, completes a bare id into a path.

    Returns {"documents": [{"id", "path", "data", "version", "updatedAt"}], "skipped",
    "summaries", "too_large", "bytes"}, documents in the file's order. "path" is the id as the
    tool gave it when that was a path, or the collection and id, or None; "version" is the
    whole number the store gave, or None."""
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    if not isinstance(raw, (bytes, bytearray)):
        raise ValueError("a saved file's content is bytes, not %r" % (type(raw).__name__,))
    if collection is not None:
        _check_collection(collection)
    raw = bytes(raw)
    body = raw[len(_UTF8_BOM):] if raw.startswith(_UTF8_BOM) else raw
    items = _whole_file_items(body)
    if items is None:
        items = _line_items(body)
    documents, too_large, skipped, summaries = [], [], 0, 0
    for item in items:
        kind = _line_kind(item)
        if kind == "document":
            documents.append(_document(item, collection))
        elif kind == "too_large":
            too_large.append(_named(item["id"], collection))
        else:
            skipped += 1
            summaries += kind == "summary"
    if too_large and not allow_too_large:
        raise _left_out(too_large, name)
    return {"documents": documents, "skipped": skipped, "summaries": summaries, "too_large": too_large,
            "bytes": len(raw)}


def _line_items(body):
    """The JSON value of each line of a saved file that is not blank, in order; _UNREADABLE for
    a line that is not JSON. A line ending of a Windows file and a byte-order mark at the
    start of a line are passed over."""
    items = []
    for line in body.split(b"\n"):
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line.strip():
            continue
        try:
            items.append(json.loads(line.decode("utf-8").lstrip("\ufeff")))
        except ValueError:          # also catches a line that is not UTF-8
            items.append(_UNREADABLE)
    return items


def _left_out(too_large, name):
    """The E_SYNC_TOO_LARGE error for the documents a listing left out of the saved file
    `name`; its `documents` lists their paths."""
    error = EttaError(
        "E_SYNC_TOO_LARGE",
        "The store left %s out of %s: %s too large to come back in a listing."
        % (_join(too_large), name, "it is" if len(too_large) == 1 else "they are"),
        "Read %s on its own (a get of its path, saved to a file) and give that file to sync next with --saved."
        % ("that document" if len(too_large) == 1 else "each of those documents"))
    error.documents = list(too_large)
    return error


def newest_by_id(reads):
    """The documents of one or more parsed reads, by id: where an id comes back more than once
    (pages read while a save landed), the highest version wins, and of equal versions the one
    read last."""
    if isinstance(reads, dict):
        reads = [reads]
    out = {}
    for read in reads:
        for document in read.get("documents", ()):
            have = out.get(document["id"])
            if have is None or (document["version"] or 0) >= (have["version"] or 0):
                out[document["id"]] = document
    return out


def _whole_file_items(body):
    """The objects of a file that is one JSON value: a single object (perhaps written over
    several lines), or a list of them. None when the file is not one JSON value."""
    try:
        value = json.loads(body.decode("utf-8"))
    except ValueError:
        return None
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return value
    return None


def _line_kind(item):
    """What one line of a saved file is: "document" (an id, and data that is an object),
    "too_large" (tooLarge with an id and no data), "summary" (nothing but a tool's summary
    fields) or "other". A line whose data is not an object is "other", never a document."""
    if not isinstance(item, dict):
        return "other"
    if item.get("data") is not None:
        return "document" if _last_segment(item.get("id")) and isinstance(item["data"], dict) else "other"
    if item.get("tooLarge") is True and _last_segment(item.get("id")):
        return "too_large"
    if item and set(item) <= _SUMMARY_FIELDS:
        return "summary"
    return "other"


def _last_segment(raw_id):
    """The document id at the end of an id or a path (what follows the last "/"), or None when
    the id is not text or that part is blank."""
    if not isinstance(raw_id, str):
        return None
    last = raw_id.rsplit("/", 1)[-1]
    return last if last.strip() else None


def _named(raw_id, collection):
    """A document's path for a message: the id when the tool gave a path, else the collection and
    the id, else the bare id."""
    if "/" in raw_id:
        return raw_id
    return "%s/%s" % (collection, raw_id) if collection else raw_id


def _document(item, collection):
    """A document line as parse_saved returns it: {"id", "path", "data", "version", "updatedAt"}."""
    raw_id = item["id"]
    version = _whole_number(item.get("version"))
    updated = item.get("updatedAt")
    return {"id": _last_segment(raw_id),
            "path": raw_id if "/" in raw_id else ("%s/%s" % (collection, raw_id) if collection else None),
            "data": item["data"],
            "version": version if version is not None and version >= 1 else None,
            "updatedAt": updated if isinstance(updated, str) else None}


def _join(names):
    """Names joined in words: "a", "a and b", "a, b and c"."""
    if len(names) == 1:
        return names[0]
    return ", ".join(names[:-1]) + " and " + names[-1]


# --- removing saved files once used (section 5.3) -------------------------------------------------------

# The skill's own folder: nothing in it is ever removed.
_SKILL_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def remove_used(reads, rec, keep_inside=()):
    """Remove saved files that have been fully used, as best this surface allows.

    `reads` is one result of read_saved, or a list of them; call this only once everything in
    them has been used. A file is removed only when every line in it was a document of record
    `rec` (its data's "rec") or a tool's summary line, the store left nothing out of it, and it
    has not changed since it was read. Nothing inside a folder in `keep_inside` (pass the
    learner's folder) or inside the skill's own folder is ever removed.

    Never raises for a file it cannot remove (a desktop sandbox may forbid it): returns
    {"inputs_removed": [paths], "inputs_kept": [{"file", "reason"}]}, each reason in plain
    words."""
    if isinstance(reads, dict):
        reads = [reads]
    if not isinstance(reads, (list, tuple)):
        raise ValueError("remove_used takes what read_saved returned, or a list of those")
    if not syncids.is_record_id(rec):
        raise ValueError("%r is not a record id" % (rec,))
    if isinstance(keep_inside, str) or any(not isinstance(folder, str) or not folder for folder in keep_inside):
        raise ValueError("keep_inside is a list of folders, not %r" % (keep_inside,))
    protected = [_real(folder) for folder in keep_inside] + [_real(_SKILL_DIR)]
    removed, kept, seen = [], [], set()
    for read in reads:
        if not isinstance(read, dict):
            raise ValueError("remove_used takes what read_saved returned, not %r" % (read,))
        path = read.get("file")
        if not path or path in seen:
            continue
        seen.add(path)
        reason = _reason_to_keep(read, path, rec, protected)
        if reason is None:
            try:
                os.remove(path)
                removed.append(path)
                continue
            except FileNotFoundError:
                reason = "it was no longer there"
            except OSError as exc:
                reason = "this system did not allow it to be removed (%s)" % (exc.strerror or exc)
        kept.append({"file": path, "reason": reason})
    return {"inputs_removed": removed, "inputs_kept": kept}


def _reason_to_keep(read, path, rec, protected):
    """Why a saved file must stay, or None when it may be removed."""
    where = _real(path)
    for folder in protected:
        if where == folder or where.startswith(folder.rstrip(os.sep) + os.sep):
            return "it is inside %s, where Etta never removes anything" % folder
    if read.get("too_large"):
        return "the store left a document out of it, so it was not fully used"
    other = read.get("skipped", 0) - read.get("summaries", 0)
    if other:
        return "it holds %d %s that %s not %s from the store" % (
            other, "line" if other == 1 else "lines", "is" if other == 1 else "are",
            "a document" if other == 1 else "documents")
    documents = read.get("documents") or []
    if not documents:
        return "it holds no documents of this record"
    foreign = sum(1 for document in documents
                  if not isinstance(document.get("data"), dict) or document["data"].get("rec") != rec)
    if foreign:
        return "it holds %d %s of another record, or of none" % (foreign, "document" if foreign == 1 else "documents")
    try:
        if os.path.islink(path):
            return "it is a link, not a plain file"
        if not os.path.exists(path):
            return "it was no longer there"
        if not os.path.isfile(path):
            return "it is not a plain file"
        if os.path.getsize(path) != read.get("bytes"):
            return "it changed after it was read"
    except OSError as exc:
        return "it could not be checked (%s)" % (exc.strerror or exc)
    return None


def _real(path):
    """A path as the system compares paths (absolute, links followed, case folded where the system
    folds it), for telling whether one path is inside another."""
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))
