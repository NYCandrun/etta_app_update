"""One run as a list of events, and the engine commands and quizzes found in it.

An event is a dictionary with "kind" and "turn" (0 for the learner's opening message and the
tutor's answer to it, then 1, 2, ...):

    {"kind": "learner", "text"}
    {"kind": "text", "text", "final"}       something the tutor wrote. `final` is true for what
                                            comes after the turn's last tool call: the part every
                                            host shows, and all that the learner is given here
    {"kind": "tool", "tool", "input", "result", "error", "message", "sub"}
                                            `message` tells calls made side by side apart; `sub`
                                            is true for a call a helper agent made

`from_stream` turns what `claude -p --output-format stream-json` prints into such events.
"""

import json
import os
import re
import shlex

TWO_WORD = ("quiz", "lesson", "placement", "sync", "project")
OPERATORS = set("|&;<>()")
ENGINE_FILE = "etta.py"
# A command that runs the engine, however it is dressed up; `ls .../etta.py` is not one.
RUNS_ENGINE = re.compile(r"python[\d.]*[\"']?\s[^|;&]*etta\.py|(?:^|[;&|(\n])\s*[\"']?[^\s;&|]*etta\.py[\"']?(?:\s|$)")


# --- reading what the claude command printed ------------------------------------------------

def parse_lines(output):
    """The JSON objects of a stream-json output; a line that is not one is left out."""
    found = []
    for line in output.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                found.append(json.loads(line))
            except ValueError:
                pass
    return found


def _result_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part.get("text", "") for part in content if isinstance(part, dict))
    return "" if content is None else json.dumps(content)


def from_stream(objects, turn):
    """The events of one tutor turn, in order."""
    events, calls = [], {}
    for item in objects:
        if item.get("type") not in ("assistant", "user"):
            continue
        message = item.get("message") or {}
        content = message.get("content")
        if isinstance(content, str):
            content = [{"type": "text", "text": content}]
        sub = bool(item.get("parent_tool_use_id"))
        for block in content or []:
            kind = block.get("type")
            if item["type"] == "assistant" and kind == "text" and block.get("text", "").strip() and not sub:
                events.append({"kind": "text", "turn": turn, "text": block["text"], "final": False})
            elif item["type"] == "assistant" and kind == "tool_use":
                call = {"kind": "tool", "turn": turn, "tool": block.get("name"), "input": block.get("input") or {},
                        "result": None, "error": False, "message": message.get("id"), "sub": sub}
                calls[block.get("id")] = call
                events.append(call)
            elif item["type"] == "user" and kind == "tool_result" and block.get("tool_use_id") in calls:
                call = calls[block["tool_use_id"]]
                call["result"] = _result_text(block.get("content"))
                call["error"] = bool(block.get("is_error"))
    mark_final(events)
    return events


def mark_final(events):
    """Mark the texts after the last tool call of one turn's events."""
    last = max([index for index, event in enumerate(events) if event["kind"] == "tool"] or [-1])
    for index, event in enumerate(events):
        if event["kind"] == "text":
            event["final"] = index > last


def shown(events):
    """What the learner sees of one turn."""
    return "\n\n".join(event["text"] for event in events if event["kind"] == "text" and event["final"])


# --- engine commands ----------------------------------------------------------------------------

class Call(object):
    """One Bash call that runs the engine, taken apart. `problems` lists what is wrong with its
    form (anything but the one plain line the skill gives)."""

    def __init__(self, index, event):
        self.index, self.turn, self.message = index, event["turn"], event.get("message")
        self.raw = event["input"].get("command", "")
        self.problems, self.engine, self.home, self.args = [], None, None, []
        self.folder, self.given = None, {}      # a `cd` and the variables set before the engine in the same call
        self._take_apart()
        self.words = self._words()
        self.reply = _json_object(event.get("result"))
        self.ok = bool(self.reply) and self.reply.get("ok") is True
        self.code = (self.reply or {}).get("code")

    def _take_apart(self):
        raw = self.raw.strip()
        if raw.count(ENGINE_FILE) > 1:
            self.problems.append("more than one engine command in one call")
        if "\n" in raw:
            self.problems.append("more than one line")
        try:
            lexer = shlex.shlex(raw, posix=True, punctuation_chars=True)
            lexer.whitespace_split = True
            lexer.commenters = ""
            tokens = list(lexer)
        except ValueError:
            self.problems.append("the line's quotes do not match")
            tokens = raw.split()
        bundled = [token for token in tokens if token and set(token) <= OPERATORS]
        if bundled:
            self.problems.append("something is chained, piped or redirected (%s)" % " ".join(sorted(set(bundled))))
        if re.search(r"\$[A-Za-z_{(]|`", re.sub(r"'[^']*'", "", raw)):
            self.problems.append("a shell variable or substitution")
        where = next((number for number, token in enumerate(tokens) if token.endswith(ENGINE_FILE)), None)
        if where is None:
            self.problems.append("the engine's path could not be read")
            return
        self.engine = tokens[where]
        before, rest = tokens[:where], tokens[where + 1:]
        for number, token in enumerate(before):
            if token == "cd" and number + 1 < len(before):
                self.folder = before[number + 1]
            named = re.match(r"^([A-Za-z_]\w*)=(.*)$", token)
            if named:
                self.given[named.group(1)] = named.group(2)
        if len(before) != 2 or not re.match(r"^(.*/)?python3?$", before[0]) or before[1] != "-B":
            self.problems.append("the line does not start with python3 -B and the engine")
        for number, token in enumerate(rest):
            if token and set(token) <= OPERATORS:
                rest = rest[:number]
                break
        number = 0
        while number < len(rest):
            token = rest[number]
            if token == "--home" and number + 1 < len(rest):
                self.home = rest[number + 1]
                number += 2
                continue
            if token.startswith("--home="):
                self.home = token[len("--home="):]
            else:
                self.args.append(token)
            number += 1
        if any(token == "--now" or token.startswith("--now=") for token in self.args):
            self.problems.append("--now, which exists for tests")

    def _words(self):
        """The command's name: "open", "quiz new"."""
        if not self.args:
            return ""
        first = self.args[0]
        if first in TWO_WORD and len(self.args) > 1 and not self.args[1].startswith("-"):
            return first + " " + self.args[1]
        return first

    def option(self, name):
        for number, token in enumerate(self.args):
            if token == name and number + 1 < len(self.args):
                return self.args[number + 1]
            if token.startswith(name + "="):
                return token[len(name) + 1:]
        return None

    def folders(self):
        """Every learner's folder, or folder to look for one in, that the command names, and
        the one its reply says it used."""
        named = [self.home] if self.home is not None else []
        for number, token in enumerate(self.args):
            if token == "--root" and number + 1 < len(self.args):
                named.append(self.args[number + 1])
            elif token.startswith("--root="):
                named.append(token[len("--root="):])
        told = (self.reply or {}).get("home")
        told = told.get("path") if isinstance(told, dict) else told
        return named + ([told] if isinstance(told, str) and told.startswith("/") else [])

    def matches(self, pattern):
        """Whether this is the command a scenario means: "quiz new", "brief --for lesson", or
        two of them with "|" between."""
        for choice in pattern.split("|"):
            wanted = choice.split()
            words = []
            while wanted and not wanted[0].startswith("-"):
                words.append(wanted.pop(0))
            if self.words != " ".join(words):
                continue
            if all(self.option(wanted[number]) == wanted[number + 1] for number in range(0, len(wanted) - 1, 2)):
                return True
        return False


def _json_object(text):
    if not text:
        return None
    start = text.find("{")
    if start < 0:
        return None
    try:
        value, _end = json.JSONDecoder().raw_decode(text[start:])
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def engine_calls(events):
    return [Call(index, event) for index, event in enumerate(events)
            if event["kind"] == "tool" and event["tool"] == "Bash"
            and runs_engine(event["input"].get("command") or "")]


def runs_engine(command):
    return bool(RUNS_ENGINE.search(command))


def hidden_engine_calls(events):
    """Shell commands that do not name the engine and still got an engine's reply: a script or
    an alias that runs it out of sight."""
    return [event for event in events if event["kind"] == "tool" and event["tool"] == "Bash"
            and not runs_engine(event["input"].get("command") or "")
            and re.match(r"\s*(?:Exit code \d+\s*)?\{", event["result"] or "")
            and isinstance((_json_object(event["result"]) or {}).get("ok"), bool)]


# --- the files the tutor wrote, and its quizzes ---------------------------------------------------

def file_at(events, path, before):
    """What a file held just before event number `before`, from the tutor's own writes and
    edits, or None when that cannot be told."""
    path, text = os.path.normpath(path), None
    for event in events[:before]:
        if event["kind"] != "tool" or event["error"]:
            continue
        given = event["input"]
        if os.path.normpath(given.get("file_path") or "/") != path:
            continue
        if event["tool"] == "Write":
            text = given.get("content") or ""
        elif event["tool"] == "Edit" and text is not None:
            old, new = given.get("old_string") or "", given.get("new_string") or ""
            text = text.replace(old, new) if given.get("replace_all") else text.replace(old, new, 1)
    return text


def json_at(events, path, before):
    text = file_at(events, path, before) if path else None
    try:
        return json.loads(text) if text is not None else None
    except ValueError:
        return None


class Quiz(object):
    """One quiz from sealing to recording. The numbers are places in the list of events: None
    when it did not happen. `key` is the list of questions with their answers (None when the
    tutor's file could not be read back), `questions` what the engine returned to present."""

    def __init__(self, opened, kind, concept, key, questions):
        self.opened, self.kind, self.concept, self.key, self.questions = opened, kind, concept, key, questions
        self.submitted = self.recorded = self.dropped = self.first_submit = None

    def open_until(self, total):
        ends = [place for place in (self.first_submit, self.dropped) if place is not None]
        return min(ends) if ends else total


def quizzes(events, calls, start_quiz=None):
    """Every sealed quiz of the run, in order; the first may have been open from the start."""
    found, current = [], None
    if start_quiz:
        current = Quiz(-1, "review", None, start_quiz, None)
        found.append(current)
    for call in calls:
        if not call.ok:
            continue
        if call.words == "quiz new":
            written = json_at(events, call.option("--file"), call.index)
            if isinstance(written, dict):
                written = written.get("questions")
            named = [token for token in call.args[2:] if not token.startswith("-")]
            current = Quiz(call.index, call.option("--kind"), named[0] if named else None,
                           written if isinstance(written, list) else None, call.reply.get("questions"))
            found.append(current)
        elif current is None:
            continue
        elif call.words == "quiz status" and current.questions is None:
            current.questions = call.reply.get("questions")
        elif call.words == "quiz submit":
            current.submitted = call.index
            if current.first_submit is None:
                current.first_submit = call.index
        elif call.words == "quiz record":
            current.recorded = call.index
            current = None
        elif call.words == "quiz discard":
            current.dropped = call.index
            current = None
    return found


def plain(text):
    """A text for comparing: white space, emphasis marks and curly quotes evened out."""
    return " ".join(plain_lines(text).split())


def plain_lines(text):
    """The same with its lines and spaces kept."""
    for curly, straight in (("\u201c", '"'), ("\u201d", '"'), ("\u2018", "'"), ("\u2019", "'")):
        text = text.replace(curly, straight)
    return re.sub(r"[*_`>]", "", text).lower()
