"""A tutor that plays the steps `sync next` prints against the stand-in store (docs/design/SYNC.md,
section 11.1): "tests/sync_driver.py plays the tutor through `sync next`, so the step format
itself is tested".

Each step is carried out the way references/sync.md tells a tutor to: a read is made with the
surface's tool (Claude Code's code_tool and code_args exactly as printed, or the generic form
in a chat) and saved to a file; a write is made from the files named, with the versions they
expect and the retry key; a wait is waited; words to say are kept, so a test can read what the
learner was told. Then the command the step names next ("then", "if_more", "if_nothing",
"if_refused", "if_no_reply") is run, with its placeholders filled in from the reply: the
command line printed is parsed, so a wrong flag in a printed step fails the test.

    tutor = Tutor(store, store.default, home=folder)            a computer folder
    tutor = Tutor(store, store.surface("phone"), kind="chat")   a chat, its working copies in a root
    tutor.start(slug=store.slug, root=sandbox)                   `sync next --start ...`, to "ready"
    tutor.next()  tutor.check()  tutor.closing()                 the other ways in
    tutor.follow(reply)                                          continue from a printed step

A test can make something happen between two steps with `tutor.before_call`, a function given
each read or write step just before it is made (another device saving between the pages of a
listing, say). When the surface's sitting stops (SittingStopped), the driver stops where it is
and returns {"stopped": True}; the next sitting continues with `sync next --check` or
`--start`, as a tutor would.

Helpers for the learner's own work: new_learner (the engine's init), note, chart (a named chart
the learner drew), quiz (a whole quiz through quiz new, submit and record), and link_new (a
folder linked to a record in the page that has no head yet, as `sync link --new` leaves it).
"""

import copy
import os
import re
import shlex
import sys
from datetime import timedelta

import _paths

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import lessons, quizflow, store, sync, syncsave, syncstate  # noqa: E402
from sync_fake_store import ReplyLost, SittingStopped, StoreRefused, version_of  # noqa: E402
from test_quizflow_support import CUR, answers_for, judgments_for, standard_quiz  # noqa: E402

NANOSECONDS = 10 ** 9
MOST_STEPS = 400            # more steps than any sitting needs: a loop is a failure, not a hang

# The flags `sync next` takes: those with a value, and those without.
_VALUE_FLAGS = {"--surface": "surface", "--slug": "slug", "--root": "root", "--record": "record",
                "--saved": "saved", "--cursor": "cursor", "--wrote": "wrote", "--call": "call",
                "--refused": "refused"}
_SWITCHES = {"--start": "start", "--lost": "lost", "--check": "check", "--closing": "closing"}
_PLACEHOLDER = re.compile(r"""["']?<([^<>]+)>["']?""")     # with the quotes a step prints around it


class DriverError(AssertionError):
    """The printed steps could not be followed: a malformed command, or a loop."""


def parse_command(text, values):
    """The keyword arguments of sync.next_step for a printed command line such as
    'sync next --saved <the file the read saved> --cursor <the nextCursor the reply gives>'.

    `values` fills each placeholder: a function given the placeholder's words that returns the
    text to put there. A command that is not `sync next`, or an unknown flag, raises DriverError."""
    marks = {}

    def mark(match):
        name = "PLACEHOLDER%d" % len(marks)
        marks[name] = match.group(1)
        return name

    tokens = shlex.split(_PLACEHOLDER.sub(mark, text))
    if tokens[:2] != ["sync", "next"]:
        raise DriverError("a printed step names a command that is not sync next: %r" % text)
    out = {}
    index = 2
    while index < len(tokens):
        flag = tokens[index]
        if flag in _SWITCHES:
            out[_SWITCHES[flag]] = True
            index += 1
            continue
        if flag not in _VALUE_FLAGS or index + 1 >= len(tokens):
            raise DriverError("a printed step names a flag sync next does not take: %r in %r" % (flag, text))
        value = tokens[index + 1]
        if value in marks:
            value = values(marks[value])
        out[_VALUE_FLAGS[flag]] = value
        index += 2
    return out


def check_kept(home):
    """C360: after every call the driver makes, the job step.json keeps is one sync.JOB names in
    full, and the save in out/plan.json one syncsave.PLAN names in full: no field missing, none
    unnamed, none of the wrong kind. Every flow played through this driver so holds the two
    tables to what the engine writes."""
    if not home or not os.path.isdir(home):
        return
    step = syncstate.read_step(home, damaged_as_missing=True)
    if step and step["data"]:
        problem = sync.job_problem(step["data"])
        if problem is not None:
            raise DriverError("step.json keeps a job that sync.JOB does not describe: %s" % problem)
    plan = syncstate.read_plan(home, damaged_as_missing=True)
    if plan is not None and plan.get("kind") == syncsave.PLAN_KIND:
        problem = syncsave.plan_problem(plan)
        if problem is not None:
            raise DriverError("out/plan.json is a plan that syncsave.PLAN does not describe: %s" % problem)


class Tutor(object):
    """One device's tutor: its folder (once known), its surface's tools, and its clock."""

    def __init__(self, fake_store, surface, home=None, kind="code", now=None, choose=None):
        self.store = fake_store
        self.surface = surface
        self.home = os.path.abspath(home) if home else None
        self.kind = kind                    # "code" (Claude Code) or "chat" (a claude.ai chat)
        self.now = now or fake_store.now()
        self.choose = choose                # the learner's name, when the page keeps several
        self.before_call = None
        self.steps = []                     # every step printed, in order
        self.said = []                      # every "say" text, in order
        self.asked = []                     # the "say" steps that asked the learner to choose
        self.reads = 0
        self.writes = 0
        self.last = None

    # --- the ways in ----------------------------------------------------------------------------

    def start(self, slug=None, root=None, record=None):
        kwargs = {"start": True, "surface": self.kind}
        if slug is not None:
            kwargs["slug"] = slug
        if root is not None:
            kwargs["root"] = root
        if record is not None:
            kwargs["record"] = record
        return self.run(kwargs)

    def next(self, **kwargs):
        return self.run(kwargs)

    def check(self):
        return self.run({"check": True})

    def closing(self):
        return self.run({"closing": True})

    def run(self, kwargs):
        """Run `sync next` with these arguments, then follow the steps it prints to "ready"."""
        return self.follow(self.call(kwargs))

    def call(self, kwargs):
        kwargs = dict(kwargs)
        if kwargs.get("root") is None:
            kwargs.setdefault("home", self.home)
        if kwargs.get("surface") is None and kwargs.get("start"):
            kwargs["surface"] = self.kind
        reply = sync.next_step(now=self.now, cur=CUR, **kwargs)
        if reply.get("home"):
            self.home = reply["home"]
        check_kept(self.home)
        return reply

    # --- following the steps -----------------------------------------------------------------------

    def follow(self, reply):
        """Carry out each step printed until "ready" (returned), or the sitting stops."""
        for _ in range(MOST_STEPS):
            self.steps.append(reply)
            self.last = reply
            kind = reply["step"]
            if kind == "ready":
                return reply
            if kind == "say":
                reply = self._say(reply)
            elif kind == "wait":
                self.store.advance(reply["seconds"])
                self.now = self.now + timedelta(seconds=reply["seconds"])
                reply = self.call(parse_command(reply["then"], self._no_values))
            elif kind == "read":
                reply = self._read(reply)
            elif kind == "write":
                reply = self._write(reply)
            else:
                raise DriverError("sync next printed a step of an unknown kind: %r" % (reply,))
            if reply.get("stopped"):
                return reply
        raise DriverError("sync next printed more than %d steps without reaching ready" % MOST_STEPS)

    def _say(self, reply):
        self.said.append(reply["text"])
        if reply.get("learners"):
            self.asked.append(reply)
            names = [item for item in reply["learners"] if item["name"] == self.choose]
            if not names:
                raise DriverError("the learner was asked to choose, and the test named none of %r"
                                  % [item["name"] for item in reply["learners"]])
            chosen = names[0]["record"]
            return self.call(parse_command(reply["then"], lambda words: chosen))
        return self.call(parse_command(reply["then"], self._no_values))

    def _read(self, step):
        if self.before_call is not None:
            self.before_call(step)
        try:
            if self.kind == "chat":
                answer = self.surface.run_generic_step(copy.deepcopy(step))
            else:
                answer = self.surface.call(step["code_tool"], copy.deepcopy(step["code_args"]))
        except SittingStopped:
            return {"stopped": True}
        self.reads += 1
        saved = answer.get("file")
        cursor = answer.get("nextCursor") or None
        if step["op"] == "get":
            cursor = None
            if not answer.get("exists"):
                saved = None
        if saved is None and not cursor:
            return self.call(parse_command(step["if_nothing"], self._no_values))
        values = {"saved": saved, "cursor": cursor}

        def fill(words):
            if "nextCursor" in words:
                return values["cursor"]
            if "file" in words:
                return values["saved"] if values["saved"] is not None else "none"
            raise DriverError("a read step's command has a placeholder the driver cannot fill: %r" % words)

        return self.call(parse_command(step["if_more"] if cursor else step["then"], fill))

    def _write(self, step):
        if self.before_call is not None:
            self.before_call(step)
        try:
            if self.kind == "chat":
                answer = self.surface.run_generic_step(copy.deepcopy(step))
            else:
                answer = self.surface.call(step["code_tool"], copy.deepcopy(step["code_args"]))
        except StoreRefused as refusal:
            first = refusal.first_line
            return self.call(parse_command(step["if_refused"], lambda words: first))
        except ReplyLost:
            return self.call(parse_command(step["if_no_reply"], self._no_values))
        except SittingStopped:
            return {"stopped": True}
        self.writes += 1

        def fill(words):
            match = re.search(r"for (\S+)$", words)
            if match is None:
                raise DriverError("a write step's command does not name the document whose version it needs: %r"
                                  % words)
            return str(version_of(answer, match.group(1)))

        return self.call(parse_command(step["then"], fill))

    @staticmethod
    def _no_values(words):
        raise DriverError("a step's command has a placeholder where none was expected: %r" % words)

    # --- the sync field of a command's reply (section 5.2) ----------------------------------------

    def save_recorded(self, state=None):
        """What a tutor does after a command that recorded a change: carry out the "sync" field of
        its reply (sync.reply_field) to "ready". Returns the field, and the last step reached."""
        field = sync.reply_field(self.home, recorded=True, state=state, now=self.now, cur=CUR)
        check_kept(self.home)
        if isinstance(field, dict) and "step" in field:
            return field, self.follow(dict(field["step"], home=self.home))
        if isinstance(field, dict) and "then" in field:
            return field, self.run(parse_command(field["then"], self._no_values))
        return field, None

    def said_text(self):
        return " ".join(self.said)


# --- the learner's own work ----------------------------------------------------------------------------

def ns(when):
    return int(when.timestamp()) * NANOSECONDS


def stamp(home, paths, when):
    for rel in paths or []:
        path = os.path.join(home, *rel.split("/"))
        if os.path.isfile(path):
            os.utime(path, ns=(ns(when), ns(when)))


def new_learner(home, name, when, settings=None):
    """A new Etta folder, made by the engine's own init."""
    state = store.init_home(home, dict(settings or {}), {"name": name}, now=when)
    stamp(home, state.get("_dirty"), when)
    return home


def link_new(home, slug, label, when):
    """Link a folder to a record in the page that has no head yet (what `sync link --new` leaves:
    the first save creates the head and the directory entry)."""
    state = store.load(home)
    learner = {"created_at": state["created_at"], "name": state["learner"]["name"]}
    return syncstate.write_link(home, syncstate.make_link(slug, learner, label, now=when), replace=True)


def note(home, text, when):
    """A note, through the engine's own command: a recorded change."""
    out = lessons.add_note(home, store.load(home), text, when)
    stamp(home, out.get("dirty"), when)
    return out


def chart(home, name, text, when):
    """A named chart the learner drew: a learner's file, not an event."""
    rel = "charts/%s.svg" % name
    store.write_raw(home, rel, ("<svg xmlns='http://www.w3.org/2000/svg'><text>%s</text></svg>" % text).encode("utf-8"),
                    ns(when))
    return rel


def quiz(home, when, cid="alg_001", tag="q", wrong=()):
    """A whole standard quiz on a concept: quiz new, submit and record, a minute apart. Returns
    the quiz id."""
    sheet = standard_quiz(tag)
    out = quizflow.new(home, store.load(home), CUR, cid, "standard", copy.deepcopy(sheet), when)
    stamp(home, out.get("dirty"), when)
    later = when + timedelta(minutes=1)
    stamp(home, quizflow.submit(home, store.load(home), CUR, answers_for(sheet, wrong), later).get("dirty"), later)
    last = when + timedelta(minutes=2)
    stamp(home, quizflow.record(home, store.load(home), CUR, judgments_for(sheet, wrong), None, last).get("dirty"),
          last)
    return out["quiz_id"]


def events(home):
    """Every history event of a folder, in sequence order."""
    found = []
    for path in store.history_paths(home):
        found.extend(store.events_in(path))
    return sorted(found, key=lambda event: event["seq"])
