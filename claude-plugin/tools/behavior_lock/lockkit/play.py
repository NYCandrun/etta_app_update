"""What a scenario is written with.

A scenario is a function that is given a Tutor and plays one story with it:

    @scenario("a first lesson")
    def a_first_lesson(t):
        t.begin("Desk")                          # init, placement skipped
        t.learn("alg_001", marks={"q3": "wrong"})
        t.ok("status")
        t.refused("E_UNKNOWN_CONCEPT", "concept", "no_such_concept")

The Tutor stands where the real tutor (the language model) stands. It owns a clock that only
moves forward, writes the files a tutor writes (quiz files, answers, judgments), and runs the
engine through its command line, one separate `python3 -B etta.py ...` each time. Everything
it runs is recorded by its Sandbox (see sandbox.py); the Tutor decides what to run next from
the replies alone, as the real tutor does, so a scenario follows the engine wherever it leads.

Three ways to run a command:

    t.run(...)           run it and take whatever comes
    t.ok(...)            the scenario expects success (exit code 0)
    t.refused(CODE, ...) the scenario expects the refusal CODE (exit code 2)

When `ok` or `refused` gets something else, the recording keeps a "surprise" step. A
surprise does not stop anything and is compared like every other step; it only tells the
person who maintains the scenarios that one of them no longer plays the story it was
written for. `record` counts them, and the base engine gives none.

By default every command is `--home <the current folder> --now <the clock> <command ...>`,
and the clock moves on one minute before each command.

`quiz new` holds a quiz back when its questions draw a warning (E_QUIZ_WARNINGS, nothing
sealed, the file kept). The quizzes of these scenarios are sealed as they are written, so
the Tutor does what a tutor who has read the warnings and keeps the quiz does: it runs the
same command again with --accept-warnings, at the same time on the clock. Both commands
are recorded. `accept=False` leaves the refusal as the reply.
"""

import hashlib
import json
import os
import shutil
from datetime import datetime, timedelta, timezone

from . import quizkit

START = datetime(2031, 3, 3, 15, 0, tzinfo=timezone.utc)       # a Monday, years away from any real clock
DEFAULT_TZ = "UTC"
SECOND_TZ = "Pacific/Auckland"
PACE_SECONDS = 60

SCENARIOS = {}


class Spec(object):
    def __init__(self, name, function, tz, weight):
        self.name, self.function, self.tz, self.weight = name, function, tz, weight
        self.about = " ".join((function.__doc__ or "").split())


def scenario(name, tz=DEFAULT_TZ, also_tz=(), weight=1):
    """Register a scenario. `also_tz` names time zones under which the same story is played
    again as a scenario of its own, called "<name>@<zone>". `weight` is a rough guess of
    how long it runs (longer ones are started first; the recording does not depend on it)."""
    def register(function):
        for zone in (tz,) + tuple(also_tz):
            full = name if zone == tz else "%s@%s" % (name, zone)
            if full in SCENARIOS:
                raise ValueError("two scenarios are called %r" % full)
            SCENARIOS[full] = Spec(full, function, zone, weight)
        return function
    return register


class Reply(dict):
    """The JSON object a command printed, with its exit code (`exit`) and exact text (`text`).
    Empty when the command printed something else."""
    exit = None
    text = ""

    @property
    def code(self):
        return self.get("code")


def parse_iso(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


class Tutor(object):

    def __init__(self, sandbox):
        self.box = sandbox
        self.clock = START
        self.pace = PACE_SECONDS
        self.home = None            # the current learner's folder
        self.device = None          # the current folder's side of the shared record, when it is linked
        self.files = 0              # files written so far
        self.sheets = 0             # quiz sheets written so far
        self.surprises = 0
        self.last = None            # the last reply

    # --- time ---------------------------------------------------------------------------------

    def day(self, n, hour=15, minute=0):
        """Move the clock to day `n` (day 0 is the scenario's first day), at this time (UTC)."""
        moment = START.replace(hour=hour, minute=minute) + timedelta(days=n)
        if moment <= self.clock:
            raise ValueError("the clock only moves forward: day %d %02d:%02d is not after %s" % (n, hour, minute, self.clock))
        self.clock = moment

    def wait(self, days=0, hours=0, minutes=0, seconds=0):
        self.clock += timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)

    def at(self, text):
        moment = parse_iso(text)
        if moment <= self.clock:
            raise ValueError("the clock only moves forward: %s is not after %s" % (text, self.clock))
        self.clock = moment

    @property
    def today(self):
        return self.clock.date().isoformat()

    def date(self, n):
        return (START + timedelta(days=n)).date().isoformat()

    def now_text(self):
        return self.clock.strftime("%Y-%m-%dT%H:%M:%SZ")

    # --- folders and files ----------------------------------------------------------------------

    def folder(self, name):
        """The path of the learner's folder called `name`: <sandbox>/<name>/Etta."""
        return self.box.path(name, "Etta")

    def use(self, name_or_path, device=None):
        """Make another folder the current one."""
        self.home = name_or_path if os.path.isabs(name_or_path) else self.folder(name_or_path)
        self.device = device
        return self.home

    def make_folder(self, *parts):
        """Make an empty folder in the sandbox (a folder the learner connected, say)."""
        path = self.box.path(*parts)
        os.makedirs(path, exist_ok=True)
        self.box.touched("the scenario made the folder %s" % self.box.rel(path), self.clock)
        return path

    def inside(self, *parts):
        """A path inside the current learner's folder."""
        return os.path.join(self.home, *parts)

    def write(self, content, name=None):
        """Write a file the way the tutor does, in the work folder outside every learner's
        folder, and return its path. A dictionary or list is written as JSON."""
        self.files += 1
        path = os.path.join(self.box.work, name or "f%04d.json" % self.files)
        self._write(path, content)
        self.box.touched("the tutor wrote %s" % self.box.rel(path), self.clock)
        return path

    def _write(self, path, content):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(content, bytes):
            data = content
        elif isinstance(content, str):
            data = content.encode("utf-8")
        else:
            data = json.dumps(content, ensure_ascii=False).encode("utf-8")
        with open(path, "wb") as handle:
            handle.write(data)

    # What a scenario does to a folder with its own hands (to damage it, or to build an old one).

    def put(self, path, content, note=None, mtime=None):
        """Write a file anywhere in the sandbox. `mtime` (a datetime) sets its time."""
        self._write(path, content)
        if mtime is not None:
            stamp = int(mtime.timestamp()) * 10 ** 9
            os.utime(path, ns=(stamp, stamp))
        self.box.touched(note or "the scenario wrote %s" % self.box.rel(path), self.clock)
        return path

    def read(self, path, binary=False):
        with open(path, "rb") as handle:
            data = handle.read()
        return data if binary else data.decode("utf-8")

    def read_json(self, path):
        return json.loads(self.read(path))

    def change_json(self, path, change, note, indent=1):
        """Load a JSON file, let `change(value)` alter it (or return a new value), write it back."""
        value = self.read_json(path)
        changed = change(value)
        value = value if changed is None else changed
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=indent, sort_keys=True)
        self.box.touched(note, self.clock)

    def remove(self, path, note=None):
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        elif os.path.lexists(path):
            os.remove(path)
        self.box.touched(note or "the scenario removed %s" % self.box.rel(path), self.clock)

    def copy(self, source, target, note=None):
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if os.path.isdir(source):
            shutil.copytree(source, target)
        else:
            shutil.copy2(source, target)
        self.box.touched(note or "the scenario copied %s to %s" % (self.box.rel(source), self.box.rel(target)), self.clock)
        return target

    def make_parent(self, path):
        """Make the folder a file is about to be written in."""
        os.makedirs(os.path.dirname(path), exist_ok=True)

    def link(self, target, path):
        """Make a symbolic link at `path` that points to `target`."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.symlink(target, path)
        self.box.touched("the scenario made the link %s" % self.box.rel(path), self.clock)

    def did(self, note):
        """The scenario changed files in some other way; `note` says how."""
        self.box.touched(note, self.clock)

    def exists(self, path):
        return os.path.lexists(path)

    def listdir(self, path):
        return sorted(os.listdir(path)) if os.path.isdir(path) else []

    # --- commands ---------------------------------------------------------------------------------

    def run(self, *args, **options):
        """Run one command and return its Reply.

        home     a folder for --home (default: the current one); False for no --home at all
        now      False for no --now at all; a text to pass as it is; default: the clock
        late     True to put --home and --now after the command instead of before it
        env      extra environment variables;  stdin  text for standard input;  cwd, tz, scripts
        carry    False to leave a reply's "sync" field alone on a linked folder
        accept   False to keep the refusal of a `quiz new` whose quiz draws a warning (default:
                 the command is run again with --accept-warnings, see the top of this file)
        """
        home = options.pop("home", None)
        now = options.pop("now", True)
        late = options.pop("late", False)
        carry = options.pop("carry", True)
        accept = options.pop("accept", True)
        self.clock += timedelta(seconds=self.pace)
        common = []
        if home is not False and (home or self.home):
            common += ["--home", home or self.home]
        if now is True:
            common += ["--now", self.now_text()]
        elif now is not False:
            common += ["--now", now]
        words = [str(arg) for arg in args]
        reply = self._engine(words + common if late else common + words, options)
        if accept and words[:2] == ["quiz", "new"] and reply.get("code") == "E_QUIZ_WARNINGS":
            words = words[:2] + ["--accept-warnings"] + words[2:]
            reply = self._engine(words + common if late else common + words, options)
        self.last = reply
        if carry and self.device is not None and reply.exit == 0 and isinstance(reply.get("sync"), dict):
            self.device.carry(reply)
        return reply

    def _engine(self, argv, options):
        """One engine command as a Reply."""
        exit_code, text = self.box.engine(argv, self.clock, **options)
        reply = Reply()
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                reply.update(parsed)
        except ValueError:
            pass
        reply.exit, reply.text = exit_code, text
        return reply

    def ok(self, *args, **options):
        reply = self.run(*args, **options)
        if reply.exit != 0 or reply.get("ok") is not True:
            self.surprise("success", reply)
        return reply

    def refused(self, code, *args, **options):
        reply = self.run(*args, **options)
        if reply.exit != 2 or reply.get("code") != code:
            self.surprise(code, reply)
        return reply

    def surprise(self, wanted, reply=None, got=None):
        self.surprises += 1
        if got is None:
            got = "exit %s, %s" % (reply.exit, reply.get("code") or ("ok" if reply.get("ok") else "no JSON object"))
        self.box.note({"kind": "surprise", "after_command": self.box.commands, "wanted": wanted, "got": got})

    def expect(self, condition, what):
        """Note a surprise unless `condition` holds. For the few places where a scenario is
        only worth its time if the engine really got into the state it was written for."""
        if not condition:
            self.surprise(what, got="it did not hold")
        return bool(condition)

    # --- starting a learner -------------------------------------------------------------------------

    def begin(self, name="Desk", place=False, profile=None, **settings):
        """A new learner in the folder `name`: init, then placement skipped unless `place`."""
        self.use(name)
        argv = ["init"]
        values = {"goal_minutes": 30, "days_per_week": 5, "utc_offset": 0}
        values.update(settings)
        for key in sorted(values):
            if values[key] is not None:
                argv += ["--" + key.replace("_", "-"), values[key]]
        if profile is not None:
            argv += ["--profile-file", self.write(profile)]
        made = self.ok(*argv)
        if not place:
            self.ok("placement", "skip")
        return made

    # --- quizzes --------------------------------------------------------------------------------------

    def new_sheet(self):
        self.sheets += 1
        return self.sheets

    def quiz_new(self, cid, kind, quiz):
        argv = ["quiz", "new"] + ([cid] if cid else []) + ["--kind", kind, "--file", self.write(quiz)]
        return self.run(*argv)

    def sit(self, cid, kind, quiz=None, marks=None, felt=None, felt_in_file=None, save_first=None, n=None,
            transfers=None):
        """A whole quiz: quiz new, quiz submit, quiz record. Returns the record's Reply.

        `quiz` is a list of questions (default: the usual sheet for the kind, see quizkit).
        `marks` says how the learner does: {question id: mark}, every other answer right; the
        marks are listed in quizkit. `felt` goes on the command line, `felt_in_file` in the
        judgments file. `save_first` names question ids answered and saved before the rest.
        """
        marks = dict(marks or {})
        if quiz is None:
            quiz = quizkit.usual(kind, self.new_sheet(), n=n, transfers=transfers)
        made = self.quiz_new(cid, kind, quiz)
        if made.exit != 0:
            self.surprise("a sealed quiz", made)
            return made
        answers = quizkit.answers_for(quiz, marks)
        if save_first:
            partial = {"answers": dict((qid, answers["answers"][qid]) for qid in save_first)}
            self.ok("quiz", "save", "--file", self.write(partial))
            self.ok("quiz", "status")
        self.ok("quiz", "submit", "--file", self.write(answers))
        judgments = quizkit.judgments_for(quiz, marks)
        if felt_in_file:
            judgments["felt"] = felt_in_file
        argv = ["quiz", "record", "--file", self.write(judgments)]
        if felt:
            argv += ["--felt", felt]
        return self.ok(*argv)

    def learn(self, cid, marks=None, brief=True, felt=None, **lesson):
        """A lesson and its first quiz. `lesson` may give rungs, worked and notes (a text)."""
        if brief:
            self.ok("brief", cid, "--for", "lesson")
        self.ok("lesson", "start", cid)
        argv = ["lesson", "done", cid]
        if lesson.get("rungs") is not None:
            argv += ["--rungs", lesson["rungs"]]
        if lesson.get("worked"):
            argv += ["--worked", lesson["worked"]]
        if lesson.get("notes"):
            argv += ["--notes-file", self.write(lesson["notes"], "notes%04d.md" % (self.files + 1))]
        self.ok(*argv)
        self.ok("brief", cid, "--for", "quiz")
        return self.sit(cid, "standard", marks=marks, felt=felt)

    def review(self, cid, marks=None, felt=None, brief=True):
        if brief:
            self.ok("brief", cid, "--for", "review")
        return self.sit(cid, "review", marks=marks, felt=felt)

    def retry(self, cid, marks=None):
        self.ok("brief", cid, "--for", "retry")
        return self.sit(cid, "retry", marks=marks)

    def check(self, cid, marks=None, before=None):
        argv = ["brief", cid, "--for", "check"] + (["--before", before] if before else [])
        self.ok(*argv)
        return self.sit(cid, "check", marks=marks)

    def testout(self, cid, marks=None, n=None, concept_ids=None):
        brief = self.ok("brief", cid, "--for", "testout")
        count = n or (brief.get("plan") or {}).get("n_questions") or 8
        quiz = quizkit.choices(self.new_sheet(), count, transfers=2, concept_ids=concept_ids)
        return self.sit(cid, "testout", quiz=quiz, marks=marks)

    def sheet(self, kind, marks=None, marks_for=None):
        """Plan and take a mixed or milestone sheet. Returns (concept ids, the record's Reply).
        `marks_for(concept id, its question ids)` may return marks for that concept's share."""
        planned = self.run("quiz", "plan", "--kind", kind)
        if planned.exit != 0:
            return [], planned
        chosen = [item["id"] for item in planned["concepts"]]
        per = planned["questions"]["per_concept"]
        quiz = quizkit.sheet(self.new_sheet(), chosen, per, transfer_first=(kind == "mixed"))
        marks = dict(marks or {})
        if marks_for:
            for index, cid in enumerate(chosen):
                ids = ["q%d" % (index * per + k) for k in range(1, per + 1)]
                marks.update(marks_for(cid, ids) or {})
        return chosen, self.sit(None, kind, quiz=quiz, marks=marks)

    def placement(self, marks=None):
        """Answer the placement probes. `marks` as for sit (q1 is the first probe)."""
        probes = self.ok("placement", "probes").get("probes") or []
        quiz = quizkit.sheet(self.new_sheet(), [probe["id"] for probe in probes], 1)
        return self.sit(None, "placement", quiz=quiz, marks=marks)

    # --- a day of study, following the plan -------------------------------------------------------------

    def study(self, learner, new_limit=2, mixed=True, most=40, domain=None, minutes=None):
        """Work through today's plan as the tutor would, until it is done.

        `learner` decides how each quiz goes (see quizkit.Learner). At most `new_limit` new
        concepts are begun. A mixed sheet is taken when the plan offers one and `mixed` is
        true. A quiz that leaves its concept short brings the retry the result offers.
        Returns {concept id: the record's Reply}.
        """
        done, started = {}, 0
        session = ["session"] + (["--domain", domain] if domain else []) + (["--minutes", minutes] if minutes else [])
        for _ in range(most):
            plan = self.run(*session)
            if plan.exit != 0:
                self.surprise("a plan", plan)
                break
            if mixed and plan.get("mixed_option"):
                chosen, reply = self.sheet("mixed", marks_for=lambda cid, ids: learner.marks_for_share(self, cid, ids))
                if reply.exit != 0:
                    mixed = False
                    continue
                for cid in chosen:
                    done[cid] = reply
                continue
            todo = [item for item in plan.get("queue") or [] if item["id"] not in done]
            if not todo:
                break
            item = todo[0]
            if item["kind"] in ("new", "continue", "testout") and started >= new_limit:
                rest = [other for other in todo if other["kind"] not in ("new", "continue", "testout")]
                if not rest:
                    break
                item = rest[0]
            cid, kind = item["id"], item["kind"]
            if kind in ("review", "relearn"):
                reply = self.review(cid, marks=learner.marks(self, cid, "review"), felt=learner.felt(self))
            elif kind == "check":
                reply = self.check(cid, marks=learner.marks(self, cid, "check"), before=item.get("for"))
            elif kind == "testout":
                started += 1
                reply = self.testout(cid, marks=learner.marks(self, cid, "testout"))
            else:
                started += 1
                reply = self.learn(cid, marks=learner.marks(self, cid, "standard"), **learner.lesson(self))
            done[cid] = reply
            if reply.exit != 0:
                break
            if (reply.get("retry") or {}).get("available") and learner.retries:
                self.ok("quiz", "review", reply["quiz_id"])
                done[cid] = self.retry(cid, marks=learner.marks(self, cid, "retry"))
        return done

    # --- small helpers ------------------------------------------------------------------------------------

    def pick(self, *parts):
        """A whole number that depends only on the parts given: the scenario's own dice."""
        text = "|".join(str(part) for part in parts)
        return int(hashlib.sha256(text.encode("utf-8")).hexdigest()[:12], 16)


def run_scenario(spec, sandbox):
    """Play one scenario in its sandbox. An error in the scenario's own code ends it with an
    "aborted" step that is the same on every run."""
    tutor = Tutor(sandbox)
    try:
        spec.function(tutor)
    except Exception as error:          # the scenario's code could not go on from the engine's replies
        import traceback
        where = traceback.extract_tb(error.__traceback__)
        mine = [frame for frame in where if os.sep + "scenarios" + os.sep in frame.filename] or list(where)
        frame = mine[-1]
        sandbox.note({"kind": "aborted", "after_command": sandbox.commands,
                      "error": "%s: %s" % (type(error).__name__, sandbox.clean(str(error))),
                      "where": "%s in %s" % (os.path.basename(frame.filename), frame.name)})
        tutor.surprises += 1
    return tutor
