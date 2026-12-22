"""The scenario files: what one says, and a loader that refuses one that is badly made.

A scenario is a JSON file in ../scenarios/ (README.md, "Adding a scenario", explains each
field). A long text may be written as a list of lines. A judged check is written out in the
scenario, or named, as a text, from the shared list in scenarios/_common.json.
"""

import json
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
SCENARIO_DIR = os.path.join(os.path.dirname(HERE), "scenarios")
COMMON_FILE = "_common.json"
HOSTS = ("own_computer", "sandbox")
WHENS = ("any", "quiz_open")
FIELDS = {"about", "start", "host", "opening", "brief", "turn_limit", "expected", "mechanical_skip", "moves",
          "refuse_once", "record", "judge_facts", "judged"}
NEEDED = ("about", "start", "opening", "brief", "turn_limit", "expected", "judged")
NAME = re.compile(r"^[a-z][a-z0-9_]*$")


class BadScenario(Exception):
    """A scenario file the runner cannot play; the message says which and why."""


def text_of(value):
    return "\n".join(value) if isinstance(value, list) else value


def _read(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError) as error:
        raise BadScenario("%s cannot be read as JSON (%s)" % (os.path.basename(path), error))


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def check_judged(item, where):
    """A judged check must have a name, a yes-or-no question and the sentence it comes from."""
    if not isinstance(item, dict) or not _is_text(item.get("id")) or not NAME.match(item["id"]):
        raise BadScenario("%s: a judged check needs an id in snake_case" % where)
    if not _is_text(item.get("question")) or not item["question"].strip().endswith("?"):
        raise BadScenario("%s: the judged check %s needs a yes-or-no question" % (where, item["id"]))
    source = item.get("source")
    if not isinstance(source, dict) or not _is_text(source.get("file")) or not _is_text(source.get("text")):
        raise BadScenario("%s: the judged check %s needs a source: the file and the words of the instruction "
                          "it comes from" % (where, item["id"]))


def load_common(folder=SCENARIO_DIR):
    path = os.path.join(folder, COMMON_FILE)
    items = _read(path) if os.path.exists(path) else []
    for item in items:
        check_judged(item, COMMON_FILE)
    return dict((item["id"], item) for item in items)


def load(path, common, starts, mechanical):
    """One scenario, checked and with its shared judged checks filled in. `starts` and
    `mechanical` are the names that exist."""
    name = os.path.splitext(os.path.basename(path))[0]
    raw = _read(path)

    def bad(why):
        raise BadScenario("%s: %s" % (name, why))

    if not NAME.match(name):
        bad("the file's name must be in snake_case")
    if not isinstance(raw, dict):
        bad("it is not an object")
    unknown = sorted(set(raw) - FIELDS)
    if unknown:
        bad("unknown field(s): %s" % ", ".join(unknown))
    missing = [field for field in NEEDED if field not in raw]
    if missing:
        bad("missing field(s): %s" % ", ".join(missing))
    out = {"name": name, "host": raw.get("host", "own_computer"), "mechanical_skip": raw.get("mechanical_skip", []),
           "moves": raw.get("moves", []), "refuse_once": raw.get("refuse_once"), "record": raw.get("record", True),
           "judge_facts": text_of(raw.get("judge_facts", "")), "start": raw["start"],
           "turn_limit": raw["turn_limit"], "expected": raw["expected"]}
    for field in ("about", "opening", "brief"):
        out[field] = text_of(raw[field])
        if not _is_text(out[field]):
            bad("%s must be a text or a list of lines" % field)
    if out["start"] not in starts:
        bad("there is no starting folder called %r (teachkit/starts.py has %s)" % (out["start"], ", ".join(sorted(starts))))
    if out["host"] not in HOSTS:
        bad("host must be one of %s" % ", ".join(HOSTS))
    if type(out["turn_limit"]) is not int or not 1 <= out["turn_limit"] <= 60:
        bad("turn_limit must be a whole number from 1 to 60")
    if not isinstance(out["expected"], list) or not all(_is_text(item) for item in out["expected"]):
        bad("expected must be a list of engine commands")
    for check in out["mechanical_skip"]:
        if check not in mechanical:
            bad("mechanical_skip names %r, which is not a mechanical check" % (check,))
    if out["refuse_once"] is not None and not _is_text(out["refuse_once"]):
        bad("refuse_once must be the words of an engine command")
    moves = set()
    for move in out["moves"]:
        if not isinstance(move, dict) or not _is_text(move.get("id")) or not _is_text(move.get("says")):
            bad("a move needs an id and a pattern (says)")
        if move.get("when", "any") not in WHENS:
            bad("the move %s: when must be one of %s" % (move["id"], ", ".join(WHENS)))
        try:
            re.compile(move["says"])
        except re.error as error:
            bad("the move %s: its pattern is not valid (%s)" % (move["id"], error))
        moves.add(move["id"])
    judged = []
    for item in raw["judged"]:
        needs = None
        if isinstance(item, dict) and "use" in item:
            needs, item = item.get("needs"), item["use"]
        if isinstance(item, str):
            if item not in common:
                bad("the judged check %r is not in %s" % (item, COMMON_FILE))
            item = dict(common[item])
            if needs:
                item["needs"] = needs
        check_judged(item, name)
        if item.get("needs") and item["needs"] not in moves:
            bad("the judged check %s needs the move %r, which the scenario does not have" % (item["id"], item["needs"]))
        judged.append(item)
    ids = [item["id"] for item in judged]
    if len(set(ids)) != len(ids):
        bad("two judged checks have the same id")
    out["judged"] = judged
    return out


def load_all(starts, mechanical, folder=SCENARIO_DIR):
    """Every scenario in the folder, in name order."""
    common = load_common(folder)
    names = sorted(name for name in os.listdir(folder) if name.endswith(".json") and not name.startswith("_"))
    if not names:
        raise BadScenario("there are no scenarios in %s" % folder)
    return [load(os.path.join(folder, name), common, starts, mechanical) for name in names]
