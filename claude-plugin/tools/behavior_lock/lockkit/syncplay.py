"""The tutor's side of the shared record, played against the simulated store.

The engine never talks to the store that keeps a learner's shared record. It prints steps
(read this, write these files, wait, say this to the learner), and the tutor carries each
one out with the store's tools and then runs the command the step names next. Here a Device
does what the tutor does, exactly as references/sync.md tells it to:

    read    made with the surface's tool (Claude Code's code_tool and code_args as printed, or
            the generic form in a chat) and saved to a file; then the step's "then" command
            with the file's path, "if_more" with the next page's cursor, or "if_nothing"
    write   made from the files named, with the versions they expect and the retry key; then
            "then" with the version the store gave, "if_refused" with the first line of the
            store's error, or "if_no_reply" when the reply was lost
    wait    waited (the clocks move on); then "then"
    say     the words are for the learner; when they ask which learner's record to use, the
            Device answers with the name it was given (`choose`); then "then"
    ready   done

Every command a step names is run as printed, through the engine's real command line, with
the placeholders (<the file the read saved>, <the nextCursor the reply gives>, ...) filled
in. Every call to the store is written into the recording as a "store" step, so a change in
what the engine asks of the store shows up there even before it shows in a later reply.

    page = Page(t)                                   one record page in the simulated store
    desk = page.device("computer")                   a computer's tools (Claude Code)
    phone = page.device("phone", kind="chat")        a chat's tools
    t.use("Desk", device=desk)                       from now on every recorded change is saved
    desk.begin(t.ok("sync", "link", "--slug", page.slug, "--new", "--surface", "code"))
    phone.start(slug=page.slug, root=t.make_folder("phone-files"))
"""

import copy
import json
import re
import shlex
from datetime import timedelta

from . import sim_store

MOST_STEPS = 400            # more steps than any sitting needs: a loop is a failure, not a hang
PLACEHOLDER = re.compile(r'"?<([^<>]+)>"?')


class Page(object):
    """One record page: a simulated store, and the devices that use it."""

    def __init__(self, tutor, **store_options):
        self.tutor = tutor
        store_options.setdefault("start", tutor.now_text())
        self.store = sim_store.FakeStore(saved_dir=tutor.box.path("store", "computer"), **store_options)
        self.slug = self.store.slug
        self.devices = {}

    def device(self, name="computer", kind="code", home=None, choose=None, **surface_options):
        if name == "computer":
            surface = self.store.default
        else:
            surface = self.store.surface(name, saved_dir=self.tutor.box.path("store", name), **surface_options)
        made = Device(self.tutor, self.store, surface, kind, home, choose)
        self.devices[name] = made
        return made

    def note(self, what):
        """Something the scenario did to the store itself (a document damaged, say)."""
        self.tutor.box.note({"kind": "store", "surface": "(the scenario)", "what": what})


class Device(object):
    """One device's tutor: its folder (once known), its surface's tools, and how it answers."""

    def __init__(self, tutor, store, surface, kind="code", home=None, choose=None):
        self.tutor = tutor
        self.store = store
        self.surface = surface
        self.kind = kind                # "code" (Claude Code) or "chat" (a claude.ai chat)
        self.home = home
        self.choose = choose            # the learner's name, when the page keeps several
        self.said = []
        self.last = None
        self.choice = None              # the answer when the engine asks which copy to keep
        self.env = None                 # extra environment variables for this device's commands
        self.before_call = None         # a function given each read or write step just before it is made

    # --- the ways in --------------------------------------------------------------------------

    def start(self, slug=None, root=None, record=None):
        argv = ["sync", "next", "--start", "--surface", self.kind]
        if slug is not None:
            argv += ["--slug", slug]
        if root is not None:
            argv += ["--root", root]
        if record is not None:
            argv += ["--record", record]
        return self.follow(self.call(argv))

    def next(self, *flags):
        return self.follow(self.call(["sync", "next"] + list(flags)))

    def check(self):
        return self.next("--check")

    def closing(self):
        return self.next("--closing")

    def begin(self, reply):
        """Follow the steps a sync command's own reply starts with. When that first reply
        names a command to run once the steps are done ("after_ready"), run it and follow its
        steps too; when the engine then asks which copy to keep and this device was given an
        answer (`choice`), give it."""
        if reply.get("home"):
            self._moved(reply["home"])
        after = reply.get("after_ready")
        last = self.follow(reply)
        if after and last.get("step") == "ready" and getattr(last, "exit", 0) == 0:
            last = self.follow(self.call(self.argv_of(after, self._no_values)))
        return self.answer(last, after)

    def answer(self, last, command=None):
        """Answer a question the last reply asks (its "join" or "adopt" part has "ask": true)
        with this device's `choice`, when it has one."""
        asked = last if last.get("ask") and last.get("choices") else None
        for part in ("join", "adopt"):
            if asked is None and isinstance(last.get(part), dict) and last[part].get("ask"):
                asked = last[part]
        if asked is None or self.choice is None:
            return last
        chosen = [item for item in asked.get("choices") or [] if item.get("choice") == self.choice]
        if chosen and chosen[0].get("then"):
            argv = self.argv_of(chosen[0]["then"], self._no_values)
        elif command:
            argv = self.argv_of(command, self._no_values) + ["--choose", self.choice]
        else:
            return last
        return self.follow(self.call(argv))

    def carry(self, reply):
        """What the tutor does with the "sync" field of a reply to a command that recorded a
        change: carry out the save it holds, or run the command it names."""
        field = reply.get("sync")
        if isinstance(field, dict) and "step" in field:
            return self.follow(dict(field["step"], home=self.home))
        if isinstance(field, dict) and "then" in field:
            return self.follow(self.call(self.argv_of(field["then"], self._no_values)))
        return None

    def call(self, argv):
        """Run a command a step named, on this device's folder (or with no folder when the
        command carries --root)."""
        home = False if "--root" in argv else (self.home or False)
        reply = self.tutor.run(*argv, home=home, carry=False, env=self.env)
        if reply.exit == 0 and reply.get("home"):
            self._moved(reply["home"])
        return reply

    def _moved(self, home):
        if self.tutor.device is self:
            self.tutor.home = home
        self.home = home

    # --- following the steps ----------------------------------------------------------------------

    def follow(self, reply):
        """Carry out each step printed until "ready", until a command fails, or until the
        sitting stops. Returns the last reply."""
        for _ in range(MOST_STEPS):
            self.last = reply
            kind = reply.get("step")
            if reply.get("stopped") or getattr(reply, "exit", 0) != 0 or kind in (None, "ready"):
                return reply
            if kind == "say":
                reply = self._say(reply)
            elif kind == "wait":
                self.store.advance(reply["seconds"])
                self.tutor.clock += timedelta(seconds=reply["seconds"])
                reply = self.call(self.argv_of(reply["then"], self._no_values))
            elif kind == "read":
                reply = self._read(reply)
            elif kind == "write":
                reply = self._write(reply)
            else:
                self.tutor.surprise("a step the tutor knows", got="a step of kind %r" % (kind,))
                return reply
        self.tutor.surprise("ready within %d steps" % MOST_STEPS, got="still going")
        return reply

    def _say(self, reply):
        self.said.append(reply.get("text"))
        if reply.get("learners"):
            names = [item for item in reply["learners"] if item.get("name") == self.choose]
            if not names:
                return dict(reply, stopped=True)        # the learner has to choose: the scenario goes on from here
            chosen = names[0]["record"]
            return self.call(self.argv_of(reply["then"], lambda words: chosen))
        if not reply.get("then"):
            return dict(reply, stopped=True)
        return self.call(self.argv_of(reply["then"], self._no_values))

    def _store_call(self, step):
        """Make the call a read or write step asks for. Returns (outcome, answer or error)."""
        if self.before_call is not None:
            self.before_call(step)
        behind = (self.tutor.clock - self.store.now()).total_seconds()
        if behind > 0:
            self.store.advance(behind)
        box = self.tutor.box
        entry = {"kind": "store", "surface": self.surface.name, "step": step.get("step"), "op": step.get("op")}
        try:
            if self.kind == "chat":
                entry["asked"] = self._clean(dict((key, value) for key, value in step.items()
                                                  if key not in ("code_tool", "code_args", "then", "if_more", "if_nothing",
                                                                 "if_refused", "if_no_reply", "ok", "home")))
                answer = self.surface.run_generic_step(copy.deepcopy(step))
            else:
                entry["tool"], entry["args"] = step["code_tool"], self._clean(step["code_args"])
                answer = self.surface.call(step["code_tool"], copy.deepcopy(step["code_args"]))
            outcome, result = "answered", answer
            entry["answer"] = self._clean(answer)
        except sim_store.StoreRefused as refusal:
            outcome, result = "refused", refusal
            entry["refused"] = self._clean(refusal.first_line)
        except sim_store.ReplyLost as lost:
            outcome, result = "lost", lost
            entry["reply_lost"] = {"the_store_made_the_call": bool(lost.applied)}
        except sim_store.SittingStopped:
            outcome, result = "stopped", None
            entry["sitting_stopped"] = True
        box.note(entry)
        box.touched("the store's tool saved its reply for the tutor", self.tutor.clock)
        return outcome, result

    def _clean(self, value):
        return json.loads(self.tutor.box.clean(json.dumps(value, ensure_ascii=False, sort_keys=True)))

    def _read(self, step):
        outcome, answer = self._store_call(step)
        if outcome == "stopped":
            return {"stopped": True}
        if outcome != "answered":
            # "If a read itself fails (the tool is missing, or refuses), stop the loop."
            return {"stopped": True, "read_failed": outcome}
        saved = answer.get("file")
        cursor = answer.get("nextCursor") or None
        if step.get("op") == "get":
            cursor = None
            if not answer.get("exists"):
                saved = None
        if saved is None and not cursor:
            return self.call(self.argv_of(step["if_nothing"], self._no_values))
        values = {"saved": saved, "cursor": cursor}

        def fill(words):
            if "nextCursor" in words:
                return values["cursor"]
            if "file" in words:
                return values["saved"] if values["saved"] is not None else "none"
            raise ValueError("a read step's command has a placeholder the tutor cannot fill: %r" % words)

        return self.call(self.argv_of(step["if_more"] if cursor else step["then"], fill))

    def _write(self, step):
        outcome, answer = self._store_call(step)
        if outcome == "stopped":
            return {"stopped": True}
        if outcome == "refused":
            first = answer.first_line
            return self.call(self.argv_of(step["if_refused"], lambda words: first))
        if outcome == "lost":
            return self.call(self.argv_of(step["if_no_reply"], self._no_values))

        def fill(words):
            match = re.search(r"for (\S+)$", words)
            if match is None:
                raise ValueError("a write step's command does not name the document whose version it needs: %r" % words)
            return str(sim_store.version_of(answer, match.group(1)))

        return self.call(self.argv_of(step["then"], fill))

    @staticmethod
    def _no_values(words):
        raise ValueError("a step's command has a placeholder where none was expected: %r" % words)

    @staticmethod
    def argv_of(text, values):
        """A command a step printed ("sync next --saved <the file the read saved>", say) as the
        argument list the command line takes, its placeholders filled in by `values`."""
        marks = {}

        def mark(match):
            name = "PLACEHOLDER%d" % len(marks)
            marks[name] = match.group(1)
            return name

        tokens = shlex.split(PLACEHOLDER.sub(mark, text))
        return [values(marks[token]) if token in marks else token for token in tokens]

    # --- things that go wrong on this device -----------------------------------------------------------

    def fault(self, name, *args, **kwargs):
        """Inject a failure into this device's tools (see sim_store.Surface): stop_after,
        resume, lose_reply, stale_reads, refuse, reset_sandbox, clear_faults."""
        getattr(self.surface, name)(*args, **kwargs)
        self.tutor.box.note({"kind": "store", "surface": self.surface.name, "fault": name,
                             "with": self._clean({"args": list(args), "kwargs": kwargs})})
        if name == "reset_sandbox":
            self.tutor.box.touched("the device's saved files were removed", self.tutor.clock)
