"""One learner's first ten days, driven the way the tutor drives the engine.

Every step is `python3 -B etta.py --home ... --now ... <command>` run as a
subprocess, with the clock moved forward by --now. The engine is run from a
COPY of the skill folder that has been made read-only, and at the end that
copy must be byte-for-byte and timestamp-for-timestamp what it was: the
engine never writes inside the skill.

After every command the learner's folder is checked against what the spec
promises, worked out here independently of the engine:

  - state.json carries a valid checksum and no working ("_") keys
  - the history log is contiguous: seq 0, 1, 2 ... N, and the state is at N
  - study minutes are what the log's timestamps say they should be
  - XP is exactly the sum of the grants the engine reported, none twice
  - a concept has one attempt per recorded quiz, and its mastery and review
    schedule are what the spec's formulas give (the small oracle below)
  - a concept seeded by placement stays "completed, unverified", is never
    due and never queued (except as a quick check right before a lesson that
    builds on it, SPEC-2 3.6), until the learner is really quizzed on it
  - every path a command lists under "removed" is gone
  - a concept the learner has attempted is never locked
  - the pending quiz file is open exactly when a quiz is in progress
  - every path a command lists under "dirty" exists

The story is one test on purpose: the totals above, and the check at the end that every
command and flag was used and that nothing was written outside the learner's folder, only
mean something over one unbroken run. A check that fails therefore stops the steps after
it, except a check on the wording of a reply (assertSays), which is reported while the
story goes on.

The days: 1 arrive, placement, first lesson and quiz. 2 review, retry, chart,
note. 3 a failed quiz, a failed and a passed test-out. 5 projects and a
placed concept verified. 9 back after a gap. 10 amend, export and import,
rebuild, settings, dashboard, and the health checks.
"""

import copy
import hashlib
import json
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

import _paths

SKILL = _paths.SKILL_DIR
SCRIPTS = _paths.SCRIPTS_DIR
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from ettalib import constants as C  # noqa: E402
from ettalib import curriculum, session, shape  # noqa: E402
from test_typed_support import quiz_problems  # noqa: E402

CUR = curriculum.default()
DAY_ZERO = date(2026, 12, 20)            # day 1 is Monday, December 21, 2026
NO_HOME = object()

# Every command of spec section 11, and every flag: the journey must use each at least once.
COMMANDS = ("open", "init", "status", "session", "brief", "concept", "outline", "search",
            "lesson start", "lesson done", "note", "placement probes", "placement skip",
            "quiz new", "quiz status", "quiz submit", "quiz record", "quiz discard", "quiz review",
            "quiz amend", "chart", "progress", "dashboard", "forecast", "project list",
            "project brief", "project record", "set", "export", "import",
            "rebuild", "doctor", "curriculum validate", "selfcheck",
            # part 2 (SPEC-2 6); `quiz plan` is driven in test_e2e_scenarios
            "badges")
GROUPS = ("lesson", "placement", "quiz", "project", "curriculum")
FLAGS = ("--root", "--goal-minutes", "--tz", "--utc-offset", "--days-per-week", "--profile-file",
         "--minutes", "--for", "--module", "--domain", "--rungs", "--worked", "--notes-file",
         "--kind", "--file", "--blank-rest", "--felt", "--name", "--days", "--apply", "--all", "--before")
PURPOSES = ("lesson", "quiz", "review", "retry", "explain", "testout")

# What a concept row holds before the learner has touched it (spec section 2).
ROW_DEFAULTS = {"mastery": 0.0, "ease": 2.5, "interval": 1, "due": None, "last_correct": None,
                "last_attempt": None, "attempts": 0, "streak": 0, "seeded": False, "window": [],
                "mistakes": [], "awards": ""}
SCHEDULE = ("ease", "interval", "due", "streak", "attempts", "last_attempt", "last_correct")

# Strings that exist only in an answer key. None may reach the learner's view of a quiz.
KEY_EXPLANATION = "KEY-EXPLANATION"
KEY_RUBRIC = "KEY-RUBRIC"
KEY_NUMBER = "31337"
SLIP = "adds_instead_of_subtracting"
KEY_MARKERS = (KEY_EXPLANATION, KEY_RUBRIC, KEY_NUMBER, SLIP, "isCorrect", "is_transfer", "blanks", "rubric")

# Text a learner might type: everything a shell would mangle or run, and some HTML.
TRICKY = ('I\'d "eliminate" x\\y first & `rm -rf ~` $(whoami) ${HOME} \\frac{1}{2} 100% '
          "<b>sure</b> | caf\u00e9 \u2713 \u03c0")


def day(n):
    """The local date of day `n` of the journey, as text."""
    return (DAY_ZERO + timedelta(days=n)).isoformat()


# --- the quizzes the tutor writes ------------------------------------------------------------

def mc(prompt, right, slip, transfer=False, difficulty=2):
    """Four options: "b" is right, "a" is what the misconception SLIP produces."""
    return {"type": "multiple_choice", "prompt": prompt,
            "options": [{"id": "a", "text": slip, "isCorrect": False, "misconception": SLIP},
                        {"id": "b", "text": right, "isCorrect": True},
                        {"id": "c", "text": "neither of these", "isCorrect": False},
                        {"id": "d", "text": "it cannot be determined", "isCorrect": False}],
            "explanation": KEY_EXPLANATION + ": " + right, "difficulty": difficulty, "is_transfer": transfer}


def fib(prompt, blanks, transfer=False):
    return {"type": "fill_in_blank", "prompt": prompt, "blanks": blanks,
            "explanation": KEY_EXPLANATION + ": " + blanks[0], "difficulty": 2, "is_transfer": transfer}


def free(prompt, transfer=False):
    return {"type": "free_response", "prompt": prompt,
            "rubric": KEY_RUBRIC + ". 1 point: names the method. 1 point: justifies it.",
            "explanation": KEY_EXPLANATION + ": a model answer.", "difficulty": 3, "is_transfer": transfer}


def first_quiz():
    """The day-1 quiz on Solving Systems by Elimination, written out as a tutor would write it."""
    return [
        mc("Subtract the second equation from the first: $2x + 3y = 12$ and $2x - y = 4$.",
           "$4y = 8$", "$2y = 16$", difficulty=1),
        mc("Which multiplier lines up $x$ in $x + 2y = 7$ with $3x - y = 7$?", "multiply the first by 3",
           "multiply the second by 2", difficulty=1),
        mc("Add the equations $3x + 2y = 11$ and $-3x + y = -2$.", "$3y = 9$", "$y = 13$"),
        mc("Solve $x + y = 10$, $x - y = 2$ for $x$.", "$x = 6$", "$x = 4$"),
        mc("After elimination you reach $0 = 5$. The system has:", "no solution", "infinitely many solutions"),
        fib("Solve by elimination: $x + y = 5$ and $x - y = 1$. Give $x$ as a single number.", ["3"]),
        fib("Solve by elimination: $3x + 2y = 0$ and $x - 2y = 8$. Give $y$ as a single number.",
            ["-3", "-3.0"]),
        free("Explain when you must multiply an equation before you can eliminate a variable."),
        mc("Two coffees and a bun cost 7; two coffees and three buns cost 11. What does a bun cost?",
           "2", "4.5", transfer=True, difficulty=3),
        mc("A boat covers 12 km in 1 h downstream and 8 km in 1 h upstream. The current's speed is:",
           "2 km/h", "10 km/h", transfer=True, difficulty=3),
    ]


def quiz_of(tag, n, transfers, kinds="m"):
    """`n` questions whose prompts start with `tag`; the last `transfers` are transfer questions.

    `kinds` gives the type of each question in turn (m multiple choice, f fill-in, r free
    response); a shorter string is padded with multiple choice.
    """
    out = []
    for i in range(1, n + 1):
        kind = kinds[i - 1] if i <= len(kinds) else "m"
        prompt = "%s, question %d of %d" % (tag, i, n)
        transfer = i > n - transfers
        if kind == "f":
            out.append(fib(prompt + ". Give a single number.", [KEY_NUMBER], transfer))
        elif kind == "r":
            out.append(free(prompt + ". Explain your reasoning.", transfer))
        else:
            out.append(mc(prompt, "the right answer to " + tag, "the slip on " + tag, transfer))
    return out


def answers_to(quiz, wrong=(), blank=(), override=None):
    """An answers file: right everywhere, except the ids in `wrong` and `blank`."""
    out = {}
    for number, question in enumerate(quiz, start=1):
        qid = "q%d" % number
        if qid in blank:
            continue
        if question["type"] == "multiple_choice":
            out[qid] = "a" if qid in wrong else "b"
        elif question["type"] == "fill_in_blank":
            out[qid] = "999" if qid in wrong else question["blanks"][0]
        else:
            out[qid] = "My reasoning for %s." % qid
    out.update(override or {})
    return {"answers": out}


def unblocked(why):
    """A review's reason without its "; X waits for this" part: what waits on a
    review depends on the content around it, which is revised over time."""
    return re.sub(r"; [^;]* waits for this", "", why)


# --- the spec's formulas, written out again here (SPEC-2 sections 2 and 3) -----------------

def four_places(x):
    """Half away from zero, as the spec rounds mastery before it meets the gate."""
    return math.floor(x * 10 ** C.MASTERY_DECIMALS + 0.5) / 10 ** C.MASTERY_DECIMALS


def spec_mastery(window):
    """0.75 accuracy + 0.25 transfer (plain accuracy until two transfer answers), capped under six answers."""
    window = list(window)[-C.WINDOW:]
    n = len(window)
    if n == 0:
        return 0.0
    accuracy = sum(1 for bits in window if bits & 1) / n
    transfer_rows = [bits for bits in window if bits & 2]
    transfer = accuracy
    if len(transfer_rows) >= C.MIN_TRANSFER_ROWS:
        transfer = sum(1 for bits in transfer_rows if bits & 1) / len(transfer_rows)
    value = max(0.0, min(1.0, C.W_ACCURACY_ETTA2 * accuracy + C.W_TRANSFER_ETTA2 * transfer))
    if n < C.MIN_EVIDENCE_ROWS:
        value = min(value, C.MIN_EVIDENCE_CAP)
    return four_places(value)


def spec_grow(interval, ease):
    days = C.FIRST_GROWTH_DAYS if interval <= 1 else int(math.floor(interval * ease + 0.5))
    return max(C.INTERVAL_MIN, min(C.INTERVAL_MAX, days))


def spec_schedule(row, n_correct, n_total, felt, today, mastery_after):
    """(the row's schedule fields after one quiz, the quiz's quality)."""
    fraction = n_correct / n_total
    passed = fraction >= C.PASS_FRACTION
    same_day = row["last_attempt"] == today
    # the streak counts days of spaced recall: a second pass on one day does not add to it
    streak = (max(1, row["streak"]) if same_day else row["streak"] + 1) if passed else 0
    if fraction < C.FAIL_FRACTION:
        quality = "failed"
    elif not passed or felt == "hard":
        quality = "hard"
    elif streak >= C.EASY_STREAK and fraction >= C.EASY_FRACTION:
        quality = "easy"
    else:
        quality = "good"
    ease, interval = row["ease"], row["interval"]
    early = bool(row.get("due")) and row["due"] > today
    if early and not same_day:
        # a review before its due date grows from the days really held since the last one
        started = date.fromisoformat(row["due"]) - timedelta(days=row["interval"])
        interval = max(1, min(interval, (date.fromisoformat(today) - started).days))
    lower = max(ease - C.EASE_DOWN, C.EASE_MIN)
    if quality == "failed":
        ease, interval = lower, 1
    elif quality == "hard" and not passed:
        ease, interval = lower, max(1, interval // 2)
    elif quality == "hard":
        ease, interval = lower, spec_grow(interval, lower)
    elif quality == "good":
        interval = spec_grow(interval, ease)
    else:
        ease = min(ease + C.EASE_UP, C.EASE_MAX)
        interval = spec_grow(interval, ease)
    retaught = bool(row.get("lesson_done") and row["last_attempt"]) and row["lesson_done"] > row["last_attempt"]
    if early and not same_day and passed and felt != "hard" and row["attempts"] >= 1 and not retaught:
        # a pass before the due date never brings the next review sooner than it already was
        left = (date.fromisoformat(row["due"]) - date.fromisoformat(today)).days
        interval = max(interval, min(C.INTERVAL_MAX, left))
    if mastery_after < C.GATE:
        interval = 1
    if passed and row["attempts"] >= 1 and not early and mastery_after >= C.EXPERT_MASTERY:
        interval = min(C.INTERVAL_MAX, max(interval, C.EXPERT_MIN_INTERVAL_DAYS))
    if row["last_attempt"] == today:
        interval, ease = min(interval, row["interval"]), min(ease, row["ease"])
    due = (date.fromisoformat(today) + timedelta(days=interval)).isoformat()
    return {"ease": ease, "interval": interval, "due": due, "streak": streak,
            "attempts": row["attempts"] + 1, "last_attempt": today,
            "last_correct": today if passed else row["last_correct"]}, quality


def spec_seconds(events):
    """Estimated study seconds per local day, from the log alone (store.touch_activity's rule)."""
    seconds = {}
    previous = None
    for event in events:
        if previous is not None and previous["date"] == event["date"]:
            gap = (parse_time(event["at"]) - parse_time(previous["at"])).total_seconds()
            cap = {"lesson_start": C.GAP_CAP_LESSON_MIN,
                   "quiz_new": C.GAP_CAP_QUIZ_MIN}.get(previous["type"], C.GAP_CAP_DEFAULT_MIN)
            credit = int(min(gap, cap * 60))
            if credit > 0:
                seconds[event["date"]] = seconds.get(event["date"], 0) + credit
        previous = event
    return seconds


def parse_time(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def two_places(x):
    return math.floor(x * 100 + 0.5) / 100


# --- the skill folder -------------------------------------------------------------------------

def snapshot(folder):
    """Every folder and file under `folder` with its size, modification time and content hash.

    A folder's own modification time changes when anything is created or
    deleted inside it, so even a temporary file that was cleaned up shows.
    """
    seen = {}
    for base, _, names in os.walk(folder):
        seen[os.path.relpath(base, folder) + os.sep] = os.stat(base).st_mtime_ns
        for name in names:
            path = os.path.join(base, name)
            info = os.stat(path)
            with open(path, "rb") as handle:
                digest = hashlib.sha256(handle.read()).hexdigest()
            seen[os.path.relpath(path, folder)] = (info.st_size, info.st_mtime_ns, digest)
    return seen


def set_writable(folder, writable):
    for base, _, names in os.walk(folder):
        for path in [base] + [os.path.join(base, name) for name in names]:
            mode = stat.S_IMODE(os.stat(path).st_mode)
            write_bits = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH
            os.chmod(path, (mode | stat.S_IWUSR) if writable else (mode & ~write_bits))


class Journey(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-e2e-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # The installed skill: a copy nobody may write to.
        self.skill = os.path.join(self.tmp, "installed", "etta-tutor")
        shutil.copytree(SKILL, self.skill, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        set_writable(self.skill, False)
        self.addCleanup(set_writable, self.skill, True)
        self.skill_before = snapshot(self.skill)
        self.etta_py = os.path.join(self.skill, "scripts", "etta.py")

        self.root = os.path.join(self.tmp, "Documents")        # the folder the learner connected
        self.home = os.path.join(self.root, "Etta")
        self.scratch = os.path.join(self.tmp, "scratch")       # where the tutor writes its files
        self.user_home = os.path.join(self.tmp, "userhome")    # $HOME: must stay empty
        self.tempdir = os.path.join(self.tmp, "tmpdir")        # $TMPDIR: must end empty
        for folder in (self.root, self.scratch, self.user_home, self.tempdir):
            os.makedirs(folder)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ("ETTA_NOW", "PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")}
        self.env.update({"HOME": self.user_home, "TMPDIR": self.tempdir})

        self.clock = None            # the journey's time; every command moves it on
        self.written = set()         # files the tutor wrote in its scratch folder
        self.used = set()            # commands that have succeeded
        self.flags = set()           # flags that have been part of a successful command
        self.grants = []             # every XP grant the engine reported: (reason, local date)
        self.sat = {}                # by concept id: quizzes recorded on it
        self.expected = {}           # by concept id: the row this test expects (schedule, window)
        self.before = {}             # by quiz id: what `amend` needs to work the quiz out again
        self.quiz_open = False       # whether a quiz should be in progress
        self.streak = (0, 0, None)   # (current, longest, last active day) as the spec's rule gives

    # --- running the engine ---------------------------------------------------------------

    def goto(self, n, hour=15):
        """Move the clock to day `n` of the journey."""
        moment = datetime(DAY_ZERO.year, DAY_ZERO.month, DAY_ZERO.day, hour, tzinfo=timezone.utc)
        moment += timedelta(days=n)
        self.assertTrue(self.clock is None or moment > self.clock, "the journey only moves forward")
        self.clock = moment

    @property
    def today(self):
        return self.clock.date().isoformat()

    def etta(self, *args, home=None, code=0, after=1, now=None, then=None, check=True):
        """Run one command `after` minutes on (or at `now`, without moving the clock).

        `then` is called with the reply before the folder is checked, for what
        this test can only learn from the reply (the XP it reports).
        """
        if now is None:
            self.clock += timedelta(minutes=after)
            now = self.clock.strftime("%Y-%m-%dT%H:%M:%SZ")
        command = [sys.executable, "-B", self.etta_py]
        if home is not NO_HOME:
            command += ["--home", home or self.home]
        command += ["--now", now] + [str(arg) for arg in args]
        done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              cwd=self.scratch, env=self.env, timeout=120)
        out = done.stdout.decode("utf-8")
        context = "%s\nstdout: %s\nstderr: %s" % (" ".join(command), out, done.stderr.decode("utf-8", "replace"))
        self.assertEqual(done.returncode, code, context)
        self.assertEqual(done.stderr, b"", context)
        self.assertTrue(out.endswith("\n") and out.count("\n") == 1, "exactly one line of output\n" + context)
        reply = json.loads(out)
        self.assertEqual(out.strip(), json.dumps(reply, ensure_ascii=False, separators=(",", ":")),
                         "compact JSON, not escaped\n" + context)
        folder = self.home if home in (None, NO_HOME) else home
        if code == 0:
            self.assertIs(reply["ok"], True, context)
            for relpath in reply.get("dirty", []):
                self.assertTrue(os.path.isfile(os.path.join(folder, relpath)),
                                "listed as written but missing: %s\n%s" % (relpath, context))
            self.assertEqual(len(reply.get("dirty", [])), len(set(reply.get("dirty", []))), context)
            for relpath in reply.get("removed", []):
                self.assertFalse(os.path.exists(os.path.join(folder, relpath)),
                                 "listed as removed but still there: %s\n%s" % (relpath, context))
                self.assertNotIn(relpath, reply.get("dirty", []), context)
            name = " ".join(str(arg) for arg in args[:2 if args[0] in GROUPS else 1])
            self.used.add(name)
            self.flags.update(str(arg) for arg in args if str(arg).startswith("--"))
        else:
            self.assertIs(reply["ok"], False, context)
            self.assertTrue(reply["code"].startswith("E_") and reply["message"] and reply.get("fix"), context)
        if then is not None:
            then(reply)
        if check and os.path.isfile(os.path.join(folder, C.MARKER_FILE)):
            self.check_folder(folder, context)
            if folder == self.home:
                self.check_learner(context)
        return reply

    def fails(self, expected_code, *args, **kwargs):
        reply = self.etta(*args, code=2, **kwargs)
        self.assertEqual(reply["code"], expected_code, reply)
        return reply

    def assertSays(self, words, said):
        """The sentence the engine gave (`said`) holds `words`. A sentence that has changed fails
        the test without stopping the story, so the steps after it still run and report what
        they find (C383). Only the wording of a reply is checked this way: a number, a date or
        a stored row that is wrong stops the story where it is, because later steps rest on it."""
        with self.subTest(says=words):
            self.assertIn(words, said)

    def write(self, name, content):
        """A file in the tutor's scratch folder (JSON unless `content` is text)."""
        path = os.path.join(self.scratch, name)
        with open(path, "w", encoding="utf-8") as handle:
            if isinstance(content, str):
                handle.write(content)
            else:
                json.dump(content, handle, ensure_ascii=False)
        self.written.add(name)
        return path

    # --- reading the learner's folder -----------------------------------------------------

    def read(self, relpath, home=None):
        with open(os.path.join(home or self.home, relpath), encoding="utf-8") as handle:
            return handle.read()

    def state(self, home=None):
        return json.loads(self.read("state.json", home))

    def row(self, cid, home=None):
        row = copy.deepcopy(ROW_DEFAULTS)
        row.update(self.state(home)["concepts"].get(cid, {}))
        return row

    def events(self, home=None):
        """Every history event, in the order the files hold them."""
        out = []
        history = os.path.join(home or self.home, "history")
        for month in sorted(os.listdir(history)):
            for name in sorted(os.listdir(os.path.join(history, month))):
                with open(os.path.join(history, month, name), encoding="utf-8") as handle:
                    for line in handle:
                        event = json.loads(line)
                        self.assertEqual(name, event["date"] + ".jsonl")
                        self.assertEqual(month, event["date"][:7])
                        out.append(event)
        return out

    # --- what must hold after every command ---------------------------------------------------

    def check_folder(self, home, context):
        """The promises that hold for any Etta home: checksum, log, nothing half-written."""
        state = self.state(home)
        body = {key: value for key, value in state.items() if key != "checksum"}
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        self.assertEqual(state["checksum"], hashlib.sha256(canonical.encode("utf-8")).hexdigest(), context)
        self.assertFalse([key for key in state if key.startswith("_")], context)
        self.assertEqual(state["schema_version"], C.SCHEMA_VERSION)
        # C346: the journey stores nothing the record's declared shape (ettalib/shape.py) does
        # not name, and nothing of the wrong kind. A field the engine starts to store fails
        # here until it has its line in the table.
        self.assertEqual(shape.undeclared(state), [],
                         "the state holds a field that ettalib/shape.py does not declare\n" + context)
        self.assertEqual(shape.problems(state), [], context)

        events = self.events(home)
        self.assertEqual([event["seq"] for event in events], list(range(len(events))),
                         "history seq must run 0..N with no gap or repeat\n" + context)
        self.assertEqual(state["seq"], events[-1]["seq"], context)
        self.assertEqual(state["updated_at"], events[-1]["at"], context)
        for event in events:
            # C376: "engine" (the version that wrote the event) is on every event.
            # C007: and so is "origin", the id of the action, which no other event of the
            # folder shares unless it repeats the same action in a replay.
            self.assertEqual(sorted(key for key in event if key != "full"),
                             ["at", "date", "engine", "origin", "patch", "payload", "seq", "type"])
            self.assertEqual(event["engine"], C.SKILL_VERSION)
            self.assertRegex(event["origin"], r"^[df][A-Za-z0-9]+-%d-\d{8}T\d{6}Z$" % event["seq"])
            self.assertEqual((shape.undeclared(event, shape.EVENT), shape.problems(event, shape.EVENT)), ([], []),
                             "an event holds a field that ettalib/shape.py does not declare\n" + context)
        # And what shape.py does not declare, ettalib/typed.py does: every quiz record, the quiz
        # in progress and the payload of every quiz event fit their class there.
        self.assertEqual(quiz_problems(home), [],
                         "a quiz file or a quiz event does not fit ettalib/typed.py\n" + context)
        leftovers = [os.path.join(base, name) for base, _, names in os.walk(home)
                     for name in names if name.endswith(".tmp") or name.startswith(".etta-probe")]
        self.assertEqual(leftovers, [], context)

    def check_learner(self, context):
        """The promises about this learner's record, against what the journey has done so far."""
        state = self.state()
        events = self.events()
        today = self.clock.date()
        self.assertEqual(state["activity"]["seconds"], spec_seconds(events), context)

        # XP: the total is the grants reported, and nothing was granted twice.
        self.assertEqual(state["xp"]["total"], sum(amount for amount, _, _ in self.grants), context)
        once = [(reason, when if reason.startswith("review:") else None) for _, reason, when in self.grants]
        self.assertEqual(len(once), len(set(once)), "an XP grant was given twice: %s" % (self.grants,))
        self.assertEqual((state["streak"]["current"], state["streak"]["longest"], state["streak"]["last_active"]),
                         self.streak, context)

        plan = session.build(state, CUR, today)
        queued = [item["id"] for item in plan["queue"] if item["kind"] != "check"]
        for item in plan["queue"]:
            if item["kind"] == "check":
                # SPEC-2 3.6: a placed concept comes up once, as a quick check, right before
                # the first concept that builds on it.
                self.assertTrue(state["concepts"][item["id"]].get("seeded"), context)
                self.assertIn(item["id"], CUR.prereqs(item["for"]), context)
        self.assertEqual(sorted(cid for cid, row in state["concepts"].items() if row.get("attempts")),
                         sorted(self.sat), context)
        for cid, stored in state["concepts"].items():
            row = dict(copy.deepcopy(ROW_DEFAULTS), **stored)
            info = session.status(state, CUR, cid, today)
            self.assertEqual(row["attempts"], self.sat.get(cid, 0), "one schedule update per quiz: " + cid)
            self.assertLessEqual(len(row["window"]), C.WINDOW)
            self.assertLessEqual(len(row["mistakes"]), C.MISTAKES_KEPT)
            if row["attempts"] > 0:
                self.assertNotEqual(info["status"], "locked", "a started concept never locks: " + cid)
                self.assertIs(info["unverified"], False)
                want = self.expected[cid]
                self.assertEqual(row["window"], want["window"], cid)
                self.assertAlmostEqual(row["mastery"], spec_mastery(want["window"]), places=9, msg=cid)
                for field in SCHEDULE:
                    if field == "ease":
                        self.assertAlmostEqual(row[field], want[field], places=9, msg=cid)
                    else:
                        self.assertEqual(row[field], want[field], "%s.%s\n%s" % (cid, field, context))
            elif row["seeded"]:
                self.assertEqual((info["status"], info["unverified"], info["review_due"]),
                                 ("completed", True, False), "placed, not yet verified: " + cid)
                self.assertEqual((row["mastery"], row["window"]), (C.SEED_MASTERY, []))
                self.assertNotIn(cid, queued, "a placed concept is never queued, except as a check")

        pending = os.path.join(self.home, "pending", "quiz.json")
        is_open = os.path.isfile(pending) and bool(json.loads(self.read("pending/quiz.json")).get("sealed"))
        self.assertEqual(is_open, self.quiz_open, "pending quiz file\n" + context)

    def statuses(self):
        state = self.state()
        return {cid: session.status(state, CUR, cid, self.clock.date())["status"] for cid in CUR.ids()}

    def completed(self, cid):
        row = self.row(cid)
        return bool(row["seeded"]) if row["attempts"] == 0 else row["mastery"] >= C.GATE

    def open_projects(self):
        """Projects not yet passed whose every required concept is completed, in curriculum
        order: worked out here from the rows, so the content can change under the test."""
        passed = {pid for pid, entry in self.state().get("projects", {}).items() if entry.get("status") == "passed"}
        return [pid for pid, entry in CUR.projects().items()
                if pid not in passed and all(self.completed(cid) for cid in entry["req"])]

    def assertMastery(self, reply, want):
        """The mastery fields a test names (the reply may carry more, such as `why`)."""
        self.assertEqual({key: reply["mastery"].get(key) for key in want}, want)

    def xp_total(self):
        return sum(amount for amount, _, _ in self.grants)

    def note_xp(self, reply):
        """Enter the XP a reply reports in this test's ledger."""
        for grant in reply.get("xp", []):
            self.grants.append((grant["amount"], grant["reason"], self.today))

    def opened(self, reply):
        self.quiz_open = True

    def closed(self, reply):
        self.quiz_open = False
        self.note_xp(reply)

    def studied(self, reply):
        """A reply to something that counts as study today: its XP, and the day streak."""
        self.note_xp(reply)
        self.note_study()

    def note_study(self, on=None):
        """The day streak after study on a day (gamify.touch_streak's rule)."""
        on = on or self.today
        current, longest, last = self.streak
        if last == on:
            return
        gap = None if last is None else (date.fromisoformat(on) - date.fromisoformat(last)).days
        if gap is not None and gap < 0:
            return
        current = current + 1 if gap == 1 else 1
        self.streak = (current, max(longest, current), on)

    # --- a whole quiz -------------------------------------------------------------------------

    def assertLearnerSafe(self, value):
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        for marker in KEY_MARKERS:
            self.assertNotIn(marker, text)

    SAME_PLACE = ("the right option is the second in all %d multiple-choice questions: vary its place, so that "
                  "the pattern cannot be answered instead of the questions")

    def sit(self, cid, kind, quiz, answers, judgments=None, wrong=(), felt=None, blank_rest=False,
            unjudged_first=False):
        """new, submit, record - and check the result against the spec's arithmetic.

        `wrong` names the questions that must end up marked incorrect. Returns the record reply.
        `unjudged_first` first tries to record with no judgments (refused), and to discard
        the quiz once its answers are in (refused too).
        """
        name = kind + ".json"
        # C325: the warning this quiz draws is accepted.
        sheet = self.etta("quiz", "new", "--accept-warnings",
                          cid, "--kind", kind, "--file", self.write(name, quiz), after=2,
                          then=self.opened)
        # C398: with four or more multiple-choice questions, a sheet built here has every right
        # option at "b", which draws that warning and no other.
        choices = sum(question["type"] == "multiple_choice" for question in quiz)
        self.assertEqual((sheet["n"], sheet["warnings"]), (len(quiz), [self.SAME_PLACE % choices] if choices >= 4 else []))
        for question in sheet["questions"]:
            self.assertLessEqual(set(question), {"id", "type", "prompt", "options"})
            for option in question.get("options", []):
                self.assertEqual(sorted(option), ["id", "text"])
        self.assertLearnerSafe(sheet)
        self.assertLearnerSafe(self.read("pending/quiz.json"))
        waiting = self.etta("quiz", "status")
        self.assertEqual((waiting["phase"], waiting["questions"]), ("awaiting_answers", sheet["questions"]))
        self.fails("E_QUIZ_PENDING", "quiz", "new", cid, "--kind", kind, "--file", self.write(name, quiz))

        extra = ["--blank-rest"] if blank_rest else []
        submitted = self.etta("quiz", "submit", "--file", self.write("answers.json", answers), *extra, after=12)
        self.assertEqual(self.etta("quiz", "status")["phase"], "awaiting_judgment")
        self.assertLearnerSafe(self.etta("quiz", "status"))
        self.assertLearnerSafe(self.etta("status")["pending_quiz"])
        if unjudged_first:
            self.fails("E_MISSING_JUDGMENT", "quiz", "record")
            self.assertSays("quiz record", self.fails("E_ANSWERS_IN", "quiz", "discard")["fix"])

        row_before = self.row(cid)
        statuses_before = self.statuses()
        concepts_before = self.state()["concepts"]
        record_args = ["quiz", "record"]
        if judgments is not None:
            record_args += ["--file", self.write("judgments.json", {"judgments": judgments})]
        if felt:
            record_args += ["--felt", felt]
        # What the result must be is settled before the engine is asked for it.
        right = [("q%d" % number) not in wrong for number in range(1, len(quiz) + 1)]
        passed = sum(right) / len(quiz) >= C.PASS_FRACTION
        counted = passed or kind != "testout"
        seeds = []
        if kind == "testout" and passed:
            seeds = [aid for aid in CUR.ancestors(cid)
                     if self.row(aid)["attempts"] == 0 and not self.row(aid)["seeded"]]
        if counted:
            window = list(row_before["window"])
            for question, correct in zip(quiz, right):
                window.append((1 if correct else 0) + (2 if question["is_transfer"] else 0))
            window = window[-C.WINDOW:]
            fields, quality = spec_schedule(row_before, sum(right), len(quiz), felt, self.today,
                                            spec_mastery(window))
            self.expected[cid] = dict(fields, window=window)
            self.sat[cid] = self.sat.get(cid, 0) + 1
        self.note_study()
        xp_before = self.state()["xp"]["total"]

        reply = self.etta(*record_args, after=3, then=self.closed)
        self.assertEqual(self.events()[-1]["type"], "quiz_record" if counted else "testout_failed")
        quiz_id = reply["quiz_id"]
        self.before[quiz_id] = {"cid": cid, "kind": kind, "quiz": quiz, "row": row_before, "day": self.today,
                                "felt": felt}

        self.assertEqual(submitted["quiz_id"], quiz_id)
        self.assertEqual(reply["score"]["correct"], sum(right))
        self.assertEqual(reply["score"]["total"], len(quiz))
        self.assertIs(reply["passed"], passed)
        self.assertEqual([entry["verdict"] == "correct" for entry in reply["review"]], right)
        for entry, question in zip(reply["review"], quiz):
            wrong_objective = entry["verdict"] != "correct" and question["type"] != "free_response"
            self.assertEqual("correct_answer" in entry, wrong_objective, entry)
        self.assertEqual(reply["concept"], {"id": cid, "title": CUR.meta(cid)["title"]})
        self.assertSays("%d of %d" % (sum(right), len(quiz)), reply["say"])
        self.assertEqual(reply["removed"], ["pending/quiz.json"])
        self.assertEqual(self.etta("quiz", "status"), {"ok": True, "pending": False})
        self.assertIsNone(self.etta("status")["pending_quiz"])
        self.fails("E_NO_PENDING_QUIZ", "quiz", "record")

        row_after = self.row(cid)
        if not counted:
            self.assertNotIn("schedule", reply)
            self.assertEqual(reply["xp"], [])
            after = self.state()["concepts"]
            tested = after.pop(cid)
            before = dict(concepts_before)
            untouched = before.pop(cid, None)
            self.assertEqual(after, before, "a failed test-out changes no other concept")
            # the tested concept keeps only the record of the attempt: no schedule, no mastery
            self.assertEqual(tested["last_testout"], reply["quiz_id"])
            self.assertEqual(tested["testouts"]["date"], self.today)
            for field in ("mastery", "due", "interval", "streak", "attempts", "window", "last_quiz"):
                self.assertEqual(tested.get(field), (untouched or {}).get(field), field)
            return reply
        self.assertEqual(reply["schedule"], {"quality": quality, "interval_days": fields["interval"],
                                             "next_review": fields["due"]})
        self.assertEqual(reply["mastery"]["before"], two_places(row_before["mastery"]))
        self.assertEqual(reply["mastery"]["after"], two_places(spec_mastery(window)))
        self.assertEqual(reply["mastery"]["status_before"], statuses_before[cid])
        self.assertEqual(row_after["last_quiz"], quiz_id)
        self.assertEqual(reply.get("seeded", 0), len(seeds))
        for aid in seeds:
            seeded = self.row(aid)
            self.assertEqual((seeded["seeded"], seeded["mastery"], seeded["attempts"], seeded["last_correct"]),
                             (True, C.SEED_MASTERY, 0, self.today))
            self.assertEqual(seeded["due"], (self.clock.date() + timedelta(days=C.SEED_REVIEW_DAYS)).isoformat())
        untouched = {key: value for key, value in self.state()["concepts"].items()
                     if key != cid and key not in seeds}
        self.assertEqual(untouched, {key: value for key, value in concepts_before.items() if key != cid},
                         "a quiz changes its own concept (and a test-out's seeds) only")

        # XP: first quiz, review (once a day), first time mastered, then module and domain.
        earlier = self.grants[:len(self.grants) - len(reply["xp"])]
        want = []
        if kind != "check" and not any(reason == "quiz:" + cid for _, reason, _ in earlier):
            want.append({"amount": C.QUIZ_XP, "reason": "quiz:" + cid})
        if kind in ("review", "check") and passed \
                and ("review:" + cid, self.today) not in [(r, d) for _, r, d in earlier]:
            # SPEC-2 4: a bonus for how long the concept was held since its last quiz.
            held = 0
            if row_before["attempts"]:
                held = (self.clock.date() - date.fromisoformat(row_before["last_attempt"])).days
            bonus = C.REVIEW_BONUS_30_XP if held >= 30 else C.REVIEW_BONUS_7_XP if held >= 7 else 0
            want.append({"amount": C.REVIEW_XP + bonus, "reason": "review:" + cid})
        if spec_mastery(window) >= C.GATE:
            if not any(reason == "mastered:" + cid for _, reason, _ in earlier):
                want.append({"amount": C.MASTERED_XP, "reason": "mastered:" + cid})
            meta = CUR.meta(cid)
            for key, amount, members in (
                    ("module:" + meta["module"], C.MODULE_XP, CUR.module_concepts(meta["module"])),
                    ("domain:" + meta["domain"], C.DOMAIN_XP, CUR.domain_concepts(meta["domain"]))):
                if all(self.completed(member) for member in members) \
                        and not any(reason == key for _, reason, _ in earlier):
                    want.append({"amount": amount, "reason": key})
        got = [{"amount": grant["amount"], "reason": grant["reason"]} for grant in reply["xp"]]
        self.assertEqual(got, want)
        self.assertEqual(self.state()["xp"]["total"], xp_before + sum(grant["amount"] for grant in want))

        statuses_after = self.statuses()
        self.assertEqual(reply["mastery"]["status_after"], statuses_after[cid])
        self.assertEqual(sorted(item["id"] for item in reply["unlocked"]),
                         sorted(other for other in CUR.ids()
                                if statuses_before[other] == "locked" and statuses_after[other] == "available"))
        queue = self.etta("session")["queue"]
        planned = next((item for item in queue if item["id"] != cid), None)
        if planned is not None:
            self.assertEqual(reply["next_up"], planned)
        elif (reply.get("retry") or {}).get("available"):
            # today's plan is used up: next_up names the open retry rather than nothing
            self.assertEqual((reply["next_up"]["id"], reply["next_up"]["kind"]), (cid, "retry"))
        elif reply["next_up"] is not None:
            # or another started concept not yet held: its open retry, else the one that comes back soonest
            self.assertIn(reply["next_up"]["kind"], ("retry", "relearn", "review"))
            self.assertNotEqual(statuses_after[reply["next_up"]["id"]], "completed")
            self.assertGreater(self.state()["concepts"][reply["next_up"]["id"]]["attempts"], 0)
            if reply["next_up"]["kind"] != "retry":
                self.assertIn("on", reply["next_up"])
        # the reply's review is compact (a right objective answer is just its verdict);
        # quiz review holds every entry in full, agreeing with it
        full = self.etta("quiz", "review", quiz_id)["review"]
        self.assertEqual(len(full), len(reply["review"]))
        for short, entry in zip(reply["review"], full):
            self.assertEqual({key: entry[key] for key in short}, short)
        report = self.read([path for path in reply["dirty"] if path.endswith(".md")][0])
        self.assertEqual(report.count("\n## Question "), len(quiz))
        self.assertEqual(report.count(" - Incorrect\n"), len(wrong))
        self.assertEqual(report.count(" - Correct\n"), len(quiz) - len(wrong))
        return reply

    # --- the journey --------------------------------------------------------------------------

    def test_ten_days(self):
        self.day_1_arrive_and_place()
        self.day_1_first_lesson_and_quiz()
        self.day_2_review_retry_chart_note()
        self.day_3_a_failed_quiz_and_two_test_outs()
        self.day_5_projects_and_a_placed_concept_verified()
        self.day_9_back_after_a_gap()
        self.day_10_amend()
        self.day_10_export_import_rebuild()
        self.day_10_settings()
        self.day_10_views_and_health()
        self.other_homes()
        self.afterward()

    def day_1_arrive_and_place(self):
        self.goto(1)
        arrived = self.etta("open", "--root", self.root, home=NO_HOME)
        self.assertEqual((arrived["found"], arrived["suggest_home"]), (0, self.home))
        self.assertIs(arrived["probe"]["writable"], True)
        self.assertEqual(os.listdir(self.root), [], "looking leaves nothing behind")
        self.fails("E_NO_HOME", "status")

        profile = self.write("profile.json", {"name": "Zo\u00eb", "goal": "understand how stars work",
                                              "target": "astrophysics", "interests": ["cycling", "sourdough"]})
        created = self.etta("init", "--goal-minutes", 30, "--utc-offset", 0, "--days-per-week", 4,
                            "--profile-file", profile)
        self.assertEqual(sorted(created["dirty"]), ["PROGRESS.md", "dashboard.html", "etta.json",
                                                    "history/2026-12/2026-12-21.jsonl", "state.json"])
        self.assertEqual((created["first_run"], created["today"]), (True, day(1)))
        self.assertEqual(created["learner"], {"name": "Zo\u00eb", "goal": "understand how stars work",
                                              "target": "astrophysics", "interests": ["cycling", "sourdough"]})
        self.assertSays("Etta. Open dashboard.html there", created["say"])
        self.assertEqual(created["pace"]["target"], "astrophysics")
        self.assertIs(created["first_quiz"], True)
        self.assertEqual(created["session"]["mode"], "first_run")
        self.fails("E_ALREADY_INITIALIZED", "init", "--goal-minutes", 30)
        found = self.etta("open", "--root", self.root, home=NO_HOME)
        self.assertEqual((found["found"], found["home"], found["first_run"]), (1, self.home, True))
        self.assertEqual(self.etta("open")["home"], self.home)

        probes = self.etta("placement", "probes")["probes"]
        self.assertEqual([probe["id"] for probe in probes],
                         ["alg_010", "alg_025", "alg_042", "alg_051", "precalc_001", "trig_007"])
        self.assertNotIn("placement_probes", self.etta("status"), "the probes come from their own command")
        # Until placement vouches for what it builds on, this concept is locked.
        self.fails("E_LOCKED", "lesson", "start", "alg_026")

        # The placement sheet: right on the first two rungs and on trigonometry; the question
        # on functions is right too, but does not count once the third and fourth rungs are missed.
        quiz = [dict(mc("Placement: " + probe["title"], "right", "slip"), concept_id=probe["id"])
                for probe in probes]
        # C325: the warning this quiz draws is accepted.
        sheet = self.etta("quiz", "new", "--accept-warnings",
                          "--kind", "placement", "--file", self.write("placement.json", quiz),
                          then=self.opened)
        self.assertEqual(sheet["n"], 6)
        self.assertLearnerSafe(sheet)
        answers = {"q1": "b", "q2": "B.", "q3": "a", "q5": "(b)", "q6": "right"}
        self.assertSays("q4", self.fails("E_INCOMPLETE", "quiz", "submit", "--file",
                                          self.write("answers.json", {"answers": answers}))["message"])
        submitted = self.etta("quiz", "submit", "--file", self.write("answers.json", answers), "--blank-rest")
        self.assertEqual((submitted["auto_correct"], submitted["blank"]), (["q1", "q2", "q5", "q6"], ["q4"]))
        self.assertEqual([item["id"] for item in submitted["to_verify"]], ["q3"])
        placed = self.etta("quiz", "record", then=self.closed)
        self.assertEqual((placed["correct"], placed["total"], placed["rung"]), (4, 6, 2))

        # Exactly what two rungs and the trigonometry probe vouch for (spec section 7).
        seeds = set(CUR.module_concepts("alg_m01") + CUR.module_concepts("alg_m02")
                    + CUR.module_concepts("alg_m03") + CUR.module_concepts("alg_m04")
                    + CUR.module_concepts("alg_m05"))
        for probe in ("alg_010", "alg_025", "trig_007"):
            seeds.update(CUR.ancestors(probe) + [probe])
        state = self.state()
        self.assertEqual(set(state["concepts"]), seeds)
        self.assertEqual(placed["seeded"], len(seeds))
        due = (DAY_ZERO + timedelta(days=1 + C.SEED_REVIEW_DAYS)).isoformat()
        for row in state["concepts"].values():
            self.assertEqual(row, {"seeded": True, "seeded_by": "placement", "mastery": C.SEED_MASTERY,
                                   "last_correct": day(1), "due": due})
        self.assertEqual(state["onboarding"], {"complete": True, "placement": {
            "date": day(1), "correct": 4, "total": 6,
            "passed": ["alg_010", "alg_025", "precalc_001", "trig_007"],
            "rung": 2, "seeded": len(seeds), "skipped": False}})
        self.assertEqual(placed["start"]["id"], "alg_026")
        self.assertSays("4 of 6", placed["say"])
        self.fails("E_ALREADY_PLACED", "placement", "skip")
        self.fails("E_ALREADY_PLACED", "quiz", "new", "--kind", "placement", "--file",
                   self.write("placement.json", quiz))

        status = self.etta("status")
        self.assertEqual((status["first_run"], status["pending_quiz"]), (False, None))
        self.assertNotIn("placement_probes", status)
        self.assertNotIn("next_review", status, "placed concepts are not reviews waiting to happen")
        self.assertEqual(status["gamification"]["streak"], {"current": 0, "longest": 0, "last_study_day": None})
        self.assertNotIn("first_quiz", status, "the placement quiz was the first quiz")
        plan = status["session"]
        # SPEC-2 3.6: before the first concept that builds on a placed one, a quick check of it.
        self.assertEqual((plan["mode"], plan["n_review"], plan["n_due_total"]), ("normal", 1, 0))
        self.assertEqual([(item["id"], item["kind"], item.get("for")) for item in plan["queue"]],
                         [("alg_025", "check", "alg_026"), ("alg_026", "new", None)])
        self.assertEqual(placed["check"]["id"], "alg_025")
        self.assertSays("check of Solving Systems by Substitution", placed["say"])
        counts = self.etta("progress")["counts"]
        self.assertEqual((counts["completed"], counts["unverified"], counts["held"], counts["total"]),
                         (len(seeds), len(seeds), len(seeds), len(CUR.ids())))
        placed_marks = [concept["status"] for concept in
                        self.etta("outline", "algebra", "--module", 1)["modules"][0]["concepts"]]
        self.assertEqual(placed_marks, ["\u2713 Placed (unverified)"] * 5)
        self.assertEqual(sum(item["due"] for item in self.etta("forecast", "--days", 90)["forecast"]), 0,
                         "a placed concept is never due")

    def day_1_first_lesson_and_quiz(self):
        cid, title = "alg_026", "Solving Systems by Elimination"
        # The plan offers a quick check of the placed prerequisite first (SPEC-2 3.6). The
        # tutor reads its brief; the learner would rather go straight to the lesson, which
        # is allowed: the concept stays placed.
        check = self.etta("brief", "alg_025", "--for", "check", "--before", cid)
        self.assertEqual((check["plan"]["kind"], check["plan"]["n_questions"], check["plan"]["for"]["id"]),
                         ("check", C.QUIZ_KINDS["check"][0], cid))
        self.assertTrue(any("without teaching" in note for note in check["plan"]["notes"]))
        brief = self.etta("brief", cid, "--for", "lesson")
        self.assertEqual((brief["concept"]["title"], brief["learner"]["status"]), (title, "available"))
        self.assertEqual(brief["shaky_prerequisites"],
                         [{"id": "alg_025", "title": "Solving Systems by Substitution",
                           "reason": "unverified placement"}])
        self.assertEqual(brief["profile"]["interests"], ["cycling", "sourdough"])
        self.fails("E_LOCKED", "lesson", "start", "alg_027")

        self.assertEqual(self.etta("lesson", "start", cid)["concept"], {"id": cid, "title": title})
        # The begun lesson continues, and the skipped check is offered again just before it.
        queue = self.etta("session")["queue"]
        self.assertEqual([(item["kind"], item["id"]) for item in queue[:2]],
                         [("check", "alg_025"), ("continue", cid)])
        notes = self.write("notes.md", "## Key idea\n\nLine the equations up so one variable cancels.\n\n" + TRICKY)
        done = self.etta("lesson", "done", "Solving", "Systems", "by", "Elimination", "--rungs", 2,
                         "--worked", "analogy", "--notes-file", notes, after=11, then=self.studied)
        self.assertEqual(done["xp"], [{"amount": C.LESSON_XP, "reason": "lesson:" + cid,
                                       "what": "%s lesson finished" % title}])
        self.assertEqual(done["notes_path"], "lessons/algebra/alg_026-solving-systems-by-elimination.md")
        self.assertIn(TRICKY, self.read(done["notes_path"]))
        again = self.etta("lesson", "done", cid, then=self.studied)
        self.assertEqual(again["xp"], [], "lesson XP is given once")

        plan = self.etta("brief", title, "--for", "quiz")["plan"]
        self.assertEqual((plan["kind"], plan["n_questions"]), ("standard", 10))
        self.assertEqual(sum(plan["mix"].values()), 10)

        # Eight of ten: q8 is a free response that earns half credit, q10 a transfer
        # question missed with a slip the key can name. q5 is answered with the
        # option's text (in its own letter case: another case is not matched, and goes
        # to the tutor to verify), q2/q3/q4 in the other spellings a learner uses for a letter.
        quiz = first_quiz()
        answers = answers_to(quiz, wrong=("q10",), override={
            "q2": "B.", "q3": "b)", "q4": "(b)", "q5": "no solution", "q7": " -3.0 ", "q8": TRICKY})
        self.fails("E_BAD_QUIZ", "quiz", "new", cid, "--kind", "standard",
                   "--file", self.write("standard.json", quiz[:8]))
        # A quiz opened by mistake can be discarded before any answer is in.
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  cid, "--kind", "standard", "--file", self.write("standard.json", quiz),
                  then=self.opened)
        self.etta("quiz", "discard", then=self.closed)
        judgments = {"q8": {"score": 0.5, "feedback": "Half of it: you named the method.",
                             "error_pattern": "skips the <check>", "note": "did not say why the LCM matters"}}
        result = self.sit(cid, "standard", quiz, answers, judgments, wrong=("q8", "q10"), unjudged_first=True)

        # half credit on a written answer are listed, never added in: it counts as wrong
        self.assertEqual(result["score"], {"correct": 8, "total": 10, "percent": 80,
                                           "partial_credit": [{"question": 8, "score": 0.5, "counted": "wrong"}]})
        self.assertMastery(result, {"before": 0.0, "after": 0.73, "status_before": "in_progress",
                                             "status_after": "in_progress"})
        self.assertEqual(result["schedule"], {"quality": "good", "interval_days": 1, "next_review": day(2)})
        self.assertEqual(result["unlocked"], [])
        # SPEC-2: a pass that does not complete says so, and offers the short retry now.
        self.assertSays("8 of 10 right", result["say"][:len("8 of 10 right")])     # the sentence opens with the score
        self.assertSays("a pass, but Solving Systems by Elimination is not complete yet.", result["say"])
        self.assertSays("retry", result["say"])
        self.assertEqual(result["gate"]["cleared"], False)
        self.assertEqual((result["retry"]["available"], result["retry"]["needs_transfer"]), (True, True))
        review = {entry["id"]: entry for entry in result["review"]}
        self.assertEqual((review["q10"]["your_answer"], review["q10"]["correct_answer"], review["q10"]["pattern"]),
                         ("10 km/h", "2 km/h", SLIP))
        self.assertEqual(review["q5"], {"id": "q5", "verdict": "correct"}, "the reply's review is compact")
        full = {entry["id"]: entry for entry in self.etta("quiz", "review", result["quiz_id"])["review"]}
        self.assertEqual(full["q5"]["your_answer"], "no solution")
        self.assertEqual((review["q8"]["your_answer"], review["q8"]["pattern"]), (TRICKY, "skips the check"))
        mistakes = self.row(cid)["mistakes"]
        # the transfer miss (q10) is kept first: it shows most about what the learner holds
        self.assertEqual([(m["date"], m["pattern"]) for m in mistakes],
                         [(day(1), SLIP), (day(1), "skips the check")])
        self.assertEqual((mistakes[0]["a"], mistakes[0]["correct"]), ("10 km/h", "2 km/h"))
        self.assertEqual((mistakes[1]["correct"], mistakes[1]["note"]),
                         ("(see rubric)", "did not say why the LCM matters"))
        self.assertEqual(self.row(cid)["awards"], "lq")
        self.assertEqual(self.row(cid)["explain"], {"rungs": 2, "worked": "analogy"})
        self.assertEqual(self.etta("status")["next_review"], day(2))
        self.assertEqual(self.state()["xp"]["total"], C.LESSON_XP + C.QUIZ_XP)
        self.assertIs(self.etta("rebuild")["identical"], True)

    def day_2_review_retry_chart_note(self):
        self.goto(2)
        cid = "alg_026"
        status = self.etta("status")
        self.assertEqual(status["gamification"]["streak"], {"current": 1, "longest": 1, "last_study_day": day(1)})
        first = status["session"]["queue"][0]
        self.assertEqual((first["id"], first["kind"], first["why"]),
                         (cid, "review", "due today; Applications of Systems waits for this"))
        self.assertEqual(self.etta("forecast", "--days", 3)["forecast"][0],
                         {"date": day(2), "due": 1, "ids": [cid], "titles": [CUR.meta(cid)["title"]]})

        brief = self.etta("brief", cid, "--for", "review")
        self.assertEqual((brief["plan"]["kind"], brief["plan"]["n_questions"]), ("review", 5))
        self.assertEqual(brief["learner"]["last_quiz"], {"date": day(1), "percent": 80})
        self.assertEqual([m["pattern"] for m in brief["mistakes"]], [SLIP, "skips the check"])
        self.assertEqual(brief["what_worked"], {"this_concept": "analogy", "recent": ["analogy"]})
        self.fails("E_STALE_QUIZ", "quiz", "new", cid, "--kind", "standard",
                   "--file", self.write("standard.json", first_quiz()))

        quiz = quiz_of("Day 2 review of elimination", 5, 1, "mmfmm")
        reviewed = self.sit(cid, "review", quiz, answers_to(quiz), felt="ok")
        self.assertEqual(reviewed["schedule"], {"quality": "good", "interval_days": 6, "next_review": day(8)})
        self.assertEqual((reviewed["mastery"]["after"], reviewed["mastery"]["status_after"]), (0.82, "completed"))
        self.assertEqual([grant["reason"] for grant in reviewed["xp"]], ["review:" + cid, "mastered:" + cid])
        self.assertEqual(sorted(item["id"] for item in reviewed["unlocked"]), ["alg_027", "linalg_001"])
        self.assertSays("5 of 5 right - a pass, and Solving Systems by Elimination is now complete.", reviewed["say"])
        # C440: the two were once named under "Badge earned".
        self.assertSays("Badges earned: First Mastery and Perfect Score.", reviewed["say"])

        # A short practice on yesterday's two mistakes, the same day: it may not push
        # the next review further out than the review just did.
        plan = self.etta("brief", cid, "--for", "retry")["plan"]
        self.assertEqual((plan["kind"], plan["n_questions"]), ("retry", 4))
        quiz = quiz_of("Day 2 retry on elimination", 4, 0)
        retried = self.sit(cid, "retry", quiz, answers_to(quiz))
        # nor raise the streak: same-day practice is not spaced recall, so it is "good", not "easy"
        self.assertEqual(retried["schedule"], {"quality": "good", "interval_days": 6, "next_review": day(8)})
        self.assertEqual(retried["xp"], [])
        self.assertEqual(self.row(cid)["ease"], 2.5)

        spec = {"title": "Two lines, one solution", "xlabel": "x", "ylabel": "y", "domain": [-2, 6],
                "funcs": [{"expr": "5 - x", "label": "x + y = 5"}, {"expr": "x - 1", "label": "x - y = 1"}]}
        chart = self.etta("chart", "--file", self.write("chart.json", spec), "--name", "elimination")
        self.assertEqual((chart["path"], chart["dirty"]), ("charts/elimination.svg", ["charts/elimination.svg"]))
        svg = self.read(chart["path"])
        self.assertTrue(svg.startswith("<svg") and "<script" not in svg)
        self.assertIn(">Two lines, one solution</title>", svg)
        self.assertIn("<desc", svg)
        self.assertIn("|", chart["table"])
        self.fails("E_BAD_CHART", "chart", "--file", self.write("chart.json", {"funcs": [{"expr": "import os"}]}))

        note = self.etta("note", "--file", self.write("note.json", {"text": "Cycling examples land well. " + TRICKY}))
        self.assertEqual(note["note"]["date"], day(2))
        self.assertEqual(self.state()["learner"]["notes"][0]["text"], "Cycling examples land well. " + TRICKY)

        # With the review done the plan moves on through the course in order (the "full"
        # route, the default). On the "direct" route it would go straight along the path
        # to astrophysics; the learner looks, and keeps the full route.
        upcoming = self.etta("session")["queue"][0]
        self.assertEqual((upcoming["id"], upcoming["kind"], upcoming["why"]), ("alg_027", "new", "next in Algebra"))
        self.assertEqual(self.etta("set", "route", "direct")["value"], "direct")
        queue = self.etta("session")["queue"]
        direct = [item for item in queue if item["kind"] == "new"][0]
        self.assertNotEqual(direct["id"], "alg_027")
        self.assertIn(direct["id"], CUR.closure("astrophysics"))
        self.assertEqual(direct["why"], "next in Algebra, needed for Astrophysics")
        self.assertEqual(self.etta("set", "route", "full")["value"], "full")
        self.etta("lesson", "start", "Applications", "of", "Systems")
        status = self.etta("status")
        self.assertEqual(status["gamification"]["streak"], {"current": 2, "longest": 2, "last_study_day": day(2)})
        self.assertEqual(status["gamification"]["xp"], C.LESSON_XP + C.QUIZ_XP + C.REVIEW_XP + C.MASTERED_XP)
        self.assertEqual(status["next_review"], day(8))
        self.assertIs(self.etta("rebuild")["identical"], True)

    def day_3_a_failed_quiz_and_two_test_outs(self):
        self.goto(3)
        cid = "alg_027"
        plan = self.etta("session", "--minutes", 10)
        self.assertEqual([(item["id"], item["kind"]) for item in plan["queue"]], [(cid, "continue")])
        done = self.etta("lesson", "done", cid, after=10, then=self.studied)
        self.assertEqual(done["xp"], [{"amount": C.LESSON_XP, "reason": "lesson:" + cid,
                                       "what": "%s lesson finished" % CUR.meta(cid)["title"]}])

        # Five of ten, and it felt hard. q6 is a wrong number; q7 is written in a
        # form the checker cannot read, which the tutor accepts; q8 earns 0.9.
        quiz = quiz_of("Day 3 applications of systems", 10, 2, "mmmmmffr")
        answers = answers_to(quiz, wrong=("q1", "q2", "q6", "q9", "q10"), override={"q7": "about 31,337 units"})
        judgments = {"q7": {"verdict": "correct"}, "q8": {"score": 0.9},
                      "q1": {"error_pattern": "misreads_the_story", "note": "swapped price and quantity"}}
        failed = self.sit(cid, "standard", quiz, answers, judgments,
                          wrong=("q1", "q2", "q6", "q9", "q10"), felt="hard")
        self.assertEqual(failed["schedule"], {"quality": "failed", "interval_days": 1, "next_review": day(4)})
        self.assertMastery(failed, {"before": 0.0, "after": 0.38, "status_before": "in_progress",
                                             "status_after": "in_progress"})
        self.assertSays("under the 80% passing score", failed["say"])
        row = self.row(cid)
        self.assertEqual((row["ease"], row["last_correct"]), (C.EASE_DEFAULT - C.EASE_DOWN, None))
        # five wrong answers, three distinct mistakes: the slip made on q2, q9 and q10 is kept
        # once with its count, its transfer example first; then the named pattern; then q6
        self.assertEqual([(m.get("pattern"), m.get("count", 1)) for m in row["mistakes"]],
                         [(SLIP, 3), ("misreads_the_story", 1), (None, 1)])
        self.assertIn("question 9 of 10", row["mistakes"][0]["q"])
        self.assertNotIn("struggle", failed, "one bad quiz is not yet a struggle")

        # "I already know right-triangle applications": not quite. Five right, three left blank.
        quiz = quiz_of("Day 3 test-out of triangle applications", 8, 2)
        self.assertIn("plan", self.etta("brief", "trig_008", "--for", "testout"))
        xp = self.state()["xp"]["total"]
        missed = self.sit("trig_008", "testout", quiz, answers_to(quiz, blank=("q6", "q7", "q8")),
                          wrong=("q6", "q7", "q8"), blank_rest=True)
        self.assertEqual((missed["passed"], missed["score"]["percent"]), (False, 63))
        self.assertSays("Nothing has changed", missed["say"])
        self.assertEqual(self.row("trig_008")["attempts"], 0, "a failed test-out is not an attempt")
        self.assertEqual(self.state()["xp"]["total"], xp)

        # "...but I do know quadratic word problems": seven of eight. The pass vouches
        # for every prerequisite never started.
        quiz = quiz_of("Day 3 test-out of quadratic applications", 8, 2)
        seeded_before = set(self.state()["concepts"])
        passed = self.sit("alg_051", "testout", quiz, answers_to(quiz, wrong=("q4",)), wrong=("q4",))
        self.assertEqual(passed["seeded"], len(CUR.ancestors("alg_051")) - len(
            [aid for aid in CUR.ancestors("alg_051") if aid in seeded_before]))
        self.assertEqual(passed["schedule"], {"quality": "good", "interval_days": 6, "next_review": day(9)})
        self.assertEqual((passed["mastery"]["after"], passed["mastery"]["status_after"]), (0.91, "completed"))
        self.assertEqual([grant["reason"] for grant in passed["xp"]][:2], ["quiz:alg_051", "mastered:alg_051"])
        self.assertSays("%d earlier concepts are now marked as placed" % passed["seeded"], passed["say"])
        self.fails("E_ALREADY_ATTEMPTED", "quiz", "new", "alg_051", "--kind", "testout",
                   "--file", self.write("testout.json", quiz_of("Again", 8, 2)))
        status = self.etta("status")
        self.assertEqual(status["gamification"]["streak"], {"current": 3, "longest": 3, "last_study_day": day(3)})
        self.assertEqual(status["gamification"]["xp"], self.xp_total())
        self.assertEqual([item["id"] for item in status["projects_available"]], self.open_projects())
        self.assertIn("alg_proj_02", self.open_projects(), "break-even analysis rests on what was just placed")
        self.assertIs(self.etta("rebuild")["identical"], True)

    def day_5_projects_and_a_placed_concept_verified(self):
        self.goto(5)
        status = self.etta("status")
        self.assertEqual(status["gamification"]["streak"], {"current": 0, "longest": 3, "last_study_day": day(3)}, "day 4 was missed")
        self.assertEqual(status["session"]["days_away"], 2)
        first = status["session"]["queue"][0]
        self.assertEqual((first["id"], first["kind"]), ("alg_027", "review"))
        self.assertEqual(unblocked(first["why"]), "due since Thursday, December 24; last quiz was under the passing score")

        pid = "alg_proj_02"
        listing = self.etta("project", "list")
        self.assertEqual([(item["id"], item["status"]) for item in listing["projects"]],
                         [(other, "available") for other in self.open_projects()])
        self.assertEqual(len(self.etta("project", "list", "--all")["projects"]), len(CUR.projects()))
        locked = next(other for other in CUR.projects() if other not in self.open_projects())
        self.fails("E_PROJECT_LOCKED", "project", "brief", locked)
        brief = self.etta("project", "brief", pid)
        self.assertEqual(brief["dirty"], ["projects/alg_proj_02/BRIEF.md"])
        self.assertIn("Break-Even Analysis", self.read("projects/alg_proj_02/BRIEF.md"))
        with open(os.path.join(self.home, "projects", pid, "break-even.txt"), "w", encoding="utf-8") as handle:
            handle.write("The learner's own work.\n")

        concepts = self.state()["concepts"]
        result = {"score": 55, "summary": "A start. " + TRICKY, "strengths": ["sets up the cost line"],
                  "improvements": ["solve the system"], "files": ["C:\\Users\\zoe\\break-even.txt"],
                  "patterns": [{"concept_id": "alg_026", "pattern": "stops_before_back_substituting",
                                "note": "found x and stopped"}]}
        first = self.etta("project", "record", pid, "--file", self.write("project.json", result),
                          then=self.studied)
        self.assertEqual((first["passed"], first["status"], first["xp"]), (False, "submitted", []))
        self.assertEqual(first["feedback_path"], "projects/alg_proj_02/feedback-%s.md" % day(5))
        self.assertIn(TRICKY, self.read(first["feedback_path"]))
        self.assertNotIn("Users", self.read(first["feedback_path"]), "file names only, never paths")
        second = self.etta("project", "record", pid, "--file", self.write("project.json", dict(result, score=82)),
                           then=self.studied)
        self.assertEqual((second["passed"], second["status"], second["attempts"]), (True, "passed", 2))
        self.assertEqual([grant["amount"] for grant in second["xp"]], [C.PROJECT_XP])
        self.assertEqual(second["feedback_path"], "projects/alg_proj_02/feedback-%s-2.md" % day(5))
        third = self.etta("project", "record", pid, "--file", self.write("project.json", dict(result, score=90)),
                          then=self.studied)
        self.assertEqual(third["xp"], [], "project XP is given once")
        projects = self.state()["projects"]
        journal = projects[pid].pop("submissions")
        self.assertEqual(projects, {pid: {"status": "passed", "score": 90, "date": day(5), "attempts": 3}})
        # SPEC-2 4: every submission kept, newest first, headed by the first strength.
        self.assertEqual([(entry["score"], entry["status"], entry["feedback"]) for entry in journal],
                         [(90, "pass", "feedback-%s-3.md" % day(5)), (82, "pass", "feedback-%s-2.md" % day(5)),
                          (55, "revise", "feedback-%s.md" % day(5))])
        self.assertEqual({entry["headline"] for entry in journal}, {"sets up the cost line"})
        self.assertEqual(self.state()["xp"]["projects"], [pid])
        # A project adds patterns to watch and nothing else: no mastery, window or schedule moves.
        after = self.state()["concepts"]
        mistakes = after["alg_026"].pop("mistakes")
        before_mistakes = concepts["alg_026"].pop("mistakes")
        self.assertEqual(after, concepts)
        # three submissions with the same pattern: one entry with its count, newest first
        self.assertEqual((mistakes[0]["pattern"], mistakes[0]["count"]), ("stops_before_back_substituting", 3))
        self.assertEqual(mistakes[1:], before_mistakes[:C.MISTAKES_KEPT - 1])
        self.assertTrue(os.path.isfile(os.path.join(self.home, "projects", pid, "break-even.txt")))
        self.assertEqual([item["id"] for item in self.etta("status")["projects_available"]], self.open_projects())
        self.assertNotIn(pid, self.open_projects())

        # A quiz opened and dropped costs nothing.
        cid = "alg_025"
        quiz = quiz_of("Day 5 substitution, first draft", 10, 2, "mmmmmffm")
        # C325: the warning this quiz draws is accepted.
        self.etta("quiz", "new", "--accept-warnings",
                  cid, "--kind", "standard", "--file", self.write("standard.json", quiz),
                  then=self.opened)
        dropped = self.etta("quiz", "discard", then=self.closed)
        self.assertEqual(dropped["removed"], ["pending/quiz.json"])
        self.assertEqual(self.row(cid)["attempts"], 0)
        self.fails("E_NO_PENDING_QUIZ", "quiz", "discard")

        # alg_025 was placed, never tested. A real quiz verifies it.
        self.assertIs(self.etta("brief", cid, "--for", "quiz")["learner"]["unverified"], True)
        quiz = quiz_of("Day 5 substitution", 10, 2, "mmmmmffm")
        verified = self.sit(cid, "standard", quiz, answers_to(quiz))
        self.assertMastery(verified, {"before": 0.85, "after": 1.0, "status_before": "completed",
                                               "status_after": "completed"})
        self.assertEqual(verified["schedule"], {"quality": "good", "interval_days": 6, "next_review": day(11)})
        self.assertEqual([grant["reason"] for grant in verified["xp"]], ["quiz:" + cid, "mastered:" + cid])
        self.assertNotIn("unverified", self.etta("brief", cid, "--for", "review")["learner"])
        marks = {concept["id"]: concept["status"] for concept in
                 self.etta("outline", "algebra", "--module", "alg_m06")["modules"][0]["concepts"]}
        # SPEC-2 5: mastery % beside every started concept.
        self.assertEqual(marks, {"alg_024": "\u2713 Placed (unverified)", "alg_025": "\u2713 Completed \u00b7 100%",
                                 "alg_026": "\u2713 Completed \u00b7 84%",
                                 "alg_027": "\u2022 In progress \u00b7 38%, review due",
                                 "alg_028": "\u25cb Available"})
        self.assertEqual(self.state()["xp"]["total"], self.xp_total())
        self.assertEqual(self.etta("status")["gamification"]["streak"], {"current": 1, "longest": 3, "last_study_day": day(5)})
        self.assertIs(self.etta("rebuild")["identical"], True)

    def day_9_back_after_a_gap(self):
        self.goto(9)
        cid = "alg_026"
        status = self.etta("status")
        game = status["gamification"]
        self.assertEqual(game["streak"], {"current": 0, "longest": 3, "last_study_day": day(5)}, "the streak lapsed over the gap")
        self.assertEqual((game["week"]["active_days_this_week"], game["week"]["week_streak"]), (0, 1))
        # three reviews have waited since day 4; next_review is the first date still ahead
        self.assertEqual(status["due_now"], 3)
        self.assertGreater(status["next_review"], day(9))
        self.assertEqual(status["next_review"], min(row["due"] for row in self.state()["concepts"].values()
                                                    if row.get("attempts") and row["due"] > day(9)))
        plan = status["session"]
        # C091: this pinned a plan that consolidated (three reviews, nothing new). The one failed
        # concept is a 10-minute refresh at each sitting, not over half of 30 minutes; it was
        # counted 7 / 4 times over (17.5). So something new is offered, the reviews keep to
        # half the goal, and the failed concept is still re-taught (a refresh) before it is tested.
        self.assertEqual((plan["mode"], plan["days_away"], plan["n_due_total"], plan["n_review"], plan["n_new"]),
                         ("normal", 4, 3, 2, 1))
        self.assertNotIn("consolidate", plan)
        self.assertNotIn("held_back", plan)
        self.assertNotIn("mixed_option", plan, "a refresh is not a plain review, so two are not enough")
        self.assertEqual([(item["id"], item["kind"], unblocked(item["why"]), item.get("refresh")) for item in plan["queue"]],
                         [("alg_027", "review", "due since Thursday, December 24; last quiz was under the passing score",
                           True),
                          ("alg_015", "check", "placed, not yet checked; a quick check before Systems of Linear "
                           "Inequalities, which follows at the next sitting", None),
                          ("linalg_001", "new", "next in Linear Algebra; Systems of Linear Inequalities waits for "
                           "its check", None)])
        self.assertEqual([item["id"] for item in plan["reviews_left_out"]], [cid, "alg_051"])
        self.assertEqual(self.etta("forecast")["forecast"][0],
                         {"date": day(9), "due": 3, "ids": ["alg_026", "alg_027", "alg_051"],
                          "titles": [CUR.meta(each)["title"] for each in ("alg_026", "alg_027", "alg_051")]})

        # Had the learner stayed away longer, the plan would be reviews only. (Looking changes nothing.)
        later = self.etta("session", now="2027-01-09T15:00:00Z")
        self.assertEqual((later["mode"], later["n_new"], later["days_away"]), ("catch_up", 0, 15))
        self.assertEqual(later["n_due_total"], 4)
        self.assertTrue(all(item["kind"] == "review" for item in later["queue"]))
        # By then alg_026's review is more than OVERDUE_GRACE_DAYS late, so it no
        # longer opens what depends on it - except what the learner already started.
        marks = {concept["id"]: concept["status"] for concept in
                 self.etta("outline", "algebra", "--module", "alg_m06",
                           now="2027-01-09T15:00:00Z")["modules"][0]["concepts"]}
        self.assertEqual(marks["alg_027"], "\u2022 In progress \u00b7 38%, review due")
        first_linear_algebra = self.etta("outline", "linear_algebra", "--module", 1,
                                         now="2027-01-09T15:00:00Z")["modules"][0]["concepts"][0]
        self.assertEqual((first_linear_algebra["id"], first_linear_algebra["status"]),
                         ("linalg_001", "\U0001f512 Locked"))
        self.assertEqual(self.etta("outline", "linear_algebra", "--module", 1)["modules"][0]["concepts"][0]["status"],
                         "\u25cb Available")

        # The review: four of five. The learner says q2 was right; that is settled tomorrow.
        quiz = quiz_of("Day 9 review of elimination", 5, 1)
        reviewed = self.sit(cid, "review", quiz, answers_to(quiz, wrong=("q2",)), wrong=("q2",))
        self.assertEqual(reviewed["schedule"], {"quality": "good", "interval_days": 15, "next_review": day(24)})
        self.assertEqual(reviewed["mastery"]["after"], 0.83)
        # Held seven days since the last quiz on day 2: the review earns its bonus.
        self.assertEqual(reviewed["xp"], [{"amount": C.REVIEW_XP + C.REVIEW_BONUS_7_XP, "reason": "review:" + cid,
                                           "what": "%s review passed" % CUR.meta(cid)["title"]}])
        self.day_9_quiz = reviewed["quiz_id"]
        status = self.etta("status")
        self.assertEqual(status["gamification"]["streak"], {"current": 1, "longest": 3, "last_study_day": day(9)})
        self.assertEqual(status["gamification"]["week"]["active_days_this_week"], 1)
        self.assertEqual(status["gamification"]["xp"], self.xp_total())

    def day_10_amend(self):
        self.goto(10)
        cid, quiz_id = "alg_026", self.day_9_quiz
        sat = self.before[quiz_id]
        streak, xp = self.streak, self.state()["xp"]["total"]
        self.fails("E_BAD_AMEND", "quiz", "amend", quiz_id, "--file",
                   self.write("changes.json", {"q2": {"verdict": "incorrect", "basis": "regrade"}}))
        self.fails("E_AMEND_TOO_LATE", "quiz", "amend", [q for q in self.before if q != quiz_id
                                                         and self.before[q]["cid"] == cid][0],
                   "--file", self.write("changes.json", {"q3": {"verdict": "correct", "basis": "key_error"}}))

        # The quiz is worked out again from where the concept stood before it, on the
        # day it was sat: still one attempt, one schedule update.
        window = list(sat["row"]["window"])
        for question in sat["quiz"]:
            window.append(1 + (2 if question["is_transfer"] else 0))
        window = window[-C.WINDOW:]
        fields, quality = spec_schedule(sat["row"], 5, 5, sat["felt"], sat["day"], spec_mastery(window))
        self.expected[cid] = dict(fields, window=window)
        changes = self.write("changes.json", {"q2": {"verdict": "correct", "basis": "key_error",
                                                     "feedback": "You were right: the key was wrong."}})
        amended = self.etta("quiz", "amend", quiz_id, "--file", changes, then=self.note_xp)
        self.assertEqual(amended["score"], {"correct": 5, "total": 5, "percent": 100})
        self.assertEqual(amended["schedule"], {"quality": "easy", "interval_days": 16, "next_review": day(25)})
        self.assertEqual((quality, fields["due"]), ("easy", day(25)))
        self.assertEqual(amended["mastery"]["after"], 0.86)
        self.assertEqual(amended["xp"], [], "XP for this quiz was given yesterday; none is given twice")
        self.assertEqual(self.state()["xp"]["total"], xp)
        self.assertEqual(self.streak, streak, "amending is not studying")
        self.assertEqual(self.row(cid)["attempts"], 4)
        self.assertEqual(self.row(cid)["ease"], 2.6)
        review = self.etta("quiz", "review", quiz_id)
        self.assertEqual((review["score"]["correct"], review["review"][1]["verdict"]), (5, "correct"))
        self.assertIn("**Amended:**", self.read("quizzes/2026-12/%s.md" % quiz_id))
        self.fails("E_ALREADY_AMENDED", "quiz", "amend", quiz_id, "--file", changes)
        self.assertEqual([event["type"] for event in self.events()].count("quiz_amend"), 1)

    def day_10_export_import_rebuild(self):
        exported = self.etta("export")
        self.assertEqual((exported["path"], exported["dirty"]),
                         ("exports/etta-export-%s.zip" % day(10), ["exports/etta-export-%s.zip" % day(10)]))
        bundle = os.path.join(self.home, exported["path"])
        state = self.state()
        carried = ("settings", "learner", "onboarding", "concepts", "xp", "streak", "projects")

        # A second, fresh home on another machine.
        self.laptop = os.path.join(self.tmp, "Laptop", "Etta")
        self.fails("E_HOME_NOT_EMPTY", "import", bundle, "--apply")
        self.etta("init", "--goal-minutes", 15, home=self.laptop)
        dry = self.etta("import", bundle, home=self.laptop)
        self.assertEqual((dry["applied"], dry["can_apply"], dry["unknown_count"]), (False, True, 0))
        self.assertEqual(dry["would_import"]["attempted"], len(self.sat))
        self.assertEqual(self.state(self.laptop)["concepts"], {}, "a dry run changes nothing")
        applied = self.etta("import", bundle, "--apply", home=self.laptop)
        self.assertIs(applied["applied"], True)
        moved = self.state(self.laptop)
        for section in carried:
            self.assertEqual(moved[section], state[section], section)
        self.assertEqual(moved["activity"]["seconds"], state["activity"]["seconds"])
        self.assertEqual(moved["created_at"], state["created_at"])
        self.fails("E_HOME_NOT_EMPTY", "import", bundle, "--apply", home=self.laptop)
        here, there = self.etta("status"), self.etta("status", home=self.laptop, now=self.clock.strftime(
            "%Y-%m-%dT%H:%M:%SZ"))
        for key in ("first_run", "learner", "settings", "session", "projects_available", "next_review"):
            self.assertEqual(there[key], here[key], key)
        self.assertEqual(there["gamification"]["xp"], here["gamification"]["xp"])
        self.assertIs(self.etta("rebuild", home=self.laptop)["identical"], True)

        # The log alone gives back the state, section for section.
        self.assertEqual(self.etta("rebuild"), {"ok": True, "identical": True, "sections_that_differ": [],
                                                "concepts_that_differ": 0, "concept_ids": [], "applied": False})
        self.assertNotIn("dirty", self.etta("rebuild", "--apply"))

        # A copy whose snapshot has drifted from its log (as hand-editing would do):
        # rebuild --apply brings it back to exactly the state the real folder holds.
        drifted = os.path.join(self.tmp, "Drifted", "Etta")
        shutil.copytree(self.home, drifted)
        state = self.state()
        wrong = copy.deepcopy(state)
        wrong["xp"]["total"] = 5000
        wrong["concepts"]["alg_026"]["mastery"] = 0.1
        del wrong["concepts"]["alg_025"]
        del wrong["checksum"]
        canonical = json.dumps(wrong, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        wrong["checksum"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        with open(os.path.join(drifted, "state.json"), "w", encoding="utf-8") as handle:
            json.dump(wrong, handle, ensure_ascii=False)
        now = self.clock.strftime("%Y-%m-%dT%H:%M:%SZ")
        report = self.etta("rebuild", home=drifted, now=now)
        self.assertEqual((report["identical"], report["sections_that_differ"], report["concept_ids"]),
                         (False, ["xp"], ["alg_025", "alg_026"]))
        repaired = self.etta("rebuild", "--apply", home=drifted, now=now)
        self.assertIs(repaired["applied"], True)
        mended = self.state(drifted)
        for section in carried + ("created_at", "curriculum", "schema_version", "skill_version"):
            self.assertEqual(mended[section], state[section], section)
        self.assertIs(self.etta("rebuild", home=drifted, now=now)["identical"], True)

        # A copy that has lost its snapshot and every safety copy: the log is enough.
        lost = os.path.join(self.tmp, "Lost", "Etta")
        shutil.copytree(self.home, lost)
        for name in ("state.json", "state.json.bak"):
            os.remove(os.path.join(lost, name))
        shutil.rmtree(os.path.join(lost, "backups"))
        doctor = self.etta("doctor", home=lost, now=now, check=False)
        self.assertEqual(doctor["home"]["state"], "recovered from history")
        found = self.etta("status", home=lost, now=now, check=False)
        self.assertEqual(found["recovered_from"], "history")
        self.assertEqual({key: found[key] for key in ("session", "gamification", "learner")},
                         {key: here[key] for key in ("session", "gamification", "learner")})

    def day_10_settings(self):
        zones = self.etta("doctor", home=NO_HOME)["time_zones_known"]
        events_before = len([event for event in self.events() if event["type"] == "setting"])
        changes = [("daily_goal_minutes", "45", 45), ("new_concepts_per_session", "2", 2),
                   ("days_per_week", "5", 5), ("quiz_style", "one", "one"), ("math_style", "plain", "plain"),
                   ("utc_offset_minutes", "60", 60), ("utc_offset_minutes", "0", 0),
                   ("goal", "none", None), ("target", "Quantum Mechanics", "quantum_mechanics"),
                   ("target", "astrophysics", "astrophysics")]
        for key, value, stored in changes:
            if key in ("name", "goal"):
                # the learner's own words: never on the command line, only from a file
                self.fails("E_USAGE", "set", key, value)
                reply = self.etta("set", key, "--file", self.write(key + ".txt", value))
            else:
                reply = self.etta("set", key, value)
            self.assertEqual((reply["key"], reply["value"]), (key, stored))
            self.assertEqual(sorted(reply["dirty"]), ["history/2026-12/%s.jsonl" % day(10), "state.json"])
            section = "learner" if key in ("name", "goal", "target") else "settings"
            self.assertEqual(self.state()[section][key], stored)
        self.assertIn("counts", self.etta("progress"))
        made = len(changes)

        if zones:
            self.assertEqual(self.etta("set", "tz", "Europe/London")["value"], "Europe/London")
            self.assertEqual(self.state()["settings"]["utc_offset_minutes"], 0)
            made += 1
        else:
            self.fails("E_BAD_SETTING", "set", "tz", "Europe/London")
        self.assertIsNone(self.etta("set", "tz", "none")["value"])
        # Text the learner typed goes in a file, whatever it holds.
        name = "<b>Zo\u00eb</b> & \"co\""
        self.assertEqual(self.etta("set", "name", "--file", self.write("name.json", {"value": name}))["value"], name)
        self.assertEqual(self.etta("set", "goal", "--file", self.write("goal.txt", TRICKY))["value"], TRICKY)
        made += 3
        for key, value in (("daily_goal_minutes", "20"), ("new_concepts_per_session", "0"),
                           ("days_per_week", "8"), ("quiz_style", "essay"), ("math_style", "mathml"),
                           ("engine_profile", "exact"), ("tz", "Mars/Olympus"), ("utc_offset_minutes", "9000"),
                           ("target", "alchemy"), ("color", "blue")):
            self.fails("E_UNKNOWN_DOMAIN" if key == "target" else "E_BAD_SETTING", "set", key, value)
        self.assertEqual(len([event for event in self.events() if event["type"] == "setting"]) - events_before, made)
        settings = self.state()["settings"]
        self.assertEqual(settings, {"daily_goal_minutes": 45, "route": "full",
                                    "new_concepts_per_session": 2, "days_per_week": 5, "tz": None,
                                    "utc_offset_minutes": 0, "quiz_style": "one", "math_style": "plain"})
        status = self.etta("status")
        self.assertEqual(status["settings"], settings)
        self.assertEqual(status["gamification"]["goal_minutes"], 45)
        self.assertEqual(status["gamification"]["week"]["days_per_week"], 5)

    def day_10_views_and_health(self):
        cid = "alg_026"
        # Badges (SPEC-2 4): the list holds every badge, earned ones with the day they were earned.
        listed = self.etta("badges")
        earned = {badge["id"]: badge["earned"] for badge in listed["badges"] if badge["earned"]}
        self.assertEqual(earned, self.state()["badges"])
        self.assertEqual((listed["earned"], listed["total"]), (len(earned), len(listed["badges"])))
        self.assertEqual((earned["mastery_1"], earned["first_project"]), (day(2), day(5)))
        self.assertTrue(all(badge["requirement"] for badge in listed["badges"]))
        for purpose in PURPOSES:
            brief = self.etta("brief", cid, "--for", purpose)
            self.assertEqual((brief["purpose"], brief["concept"]["id"]), (purpose, cid))
            self.assertLess(len(json.dumps(brief, ensure_ascii=False).encode("utf-8")), 6 * 1024)
        brief = self.etta("brief", cid, "--for", "review")
        self.assertEqual(brief["learner"]["last_quiz"], {"date": day(9), "percent": 100})
        self.assertEqual(brief["recurring_patterns"], ["stops_before_back_substituting"])
        self.assertEqual(brief["profile"]["notes"], ["Cycling examples land well. " + TRICKY])
        self.fails("E_BAD_PURPOSE", "brief", cid, "--for", "fun")

        progress = self.etta("progress")
        counts = progress["counts"]
        placed = sum(1 for row in self.state()["concepts"].values() if row.get("seeded") and not row.get("attempts"))
        self.assertEqual((counts["unverified"], counts["completed"], counts["in_progress"]),
                         (placed, placed + 3, 1))
        self.assertEqual(sum(counts[key] for key in ("completed", "in_progress", "available", "locked")),
                         len(CUR.ids()))
        self.assertEqual(progress["gamification"]["xp"], self.xp_total())
        # C352: four, not five. The slip recorded on alg_026 on day 0 has three passed quizzes on
        # that concept after it, so it is settled and no longer a pattern to watch; the three on
        # alg_027 and the one on alg_051 are still live.
        self.assertEqual([(entry["pattern"], entry["count"]) for entry in progress["patterns_to_watch"][:2]],
                         [("adds instead of subtracting", 4), ("stops before back substituting", 3)])
        self.assertEqual(len(progress["forecast"]), 7)

        dashboard = self.etta("dashboard")
        self.assertEqual(sorted(dashboard["dirty"]), ["PROGRESS.md", "dashboard.html"])
        page = self.read("dashboard.html")
        self.assertIn("&lt;b&gt;Zo\u00eb&lt;/b&gt; &amp; &quot;co&quot;", page)
        for unsafe in ("<b>Zo", "<script", "<link", "<img", "<iframe", "javascript:", "@import", "url("):
            self.assertNotIn(unsafe, page)
        for word in ("Placed (unverified)", "Completed", "In progress", "Available", "Locked", "review due",
                     "prefers-color-scheme", "estimated", "Solving Systems by Elimination", "<svg"):
            self.assertIn(word, page)
        self.assertIn("Solving Systems by Elimination", self.read("PROGRESS.md"))

        forecast = self.etta("forecast", "--days", 30)["forecast"]
        self.assertEqual(len(forecast), 30)
        due = {item["date"]: item["ids"] for item in forecast if item["due"]}
        self.assertEqual(due, {day(10): ["alg_027", "alg_051"], day(11): ["alg_025"], day(25): ["alg_026"]})

        outline = self.etta("outline", "Algebra")
        self.assertEqual(sum(len(module["concepts"]) for module in outline["modules"]),
                         len(CUR.domain_concepts("algebra")))
        self.assertEqual(self.etta("outline", "algebra", home=NO_HOME)["modules"][0]["concepts"][0],
                         {"id": "alg_001", "title": "Real Number System", "tier": 1})
        hits = self.etta("search", "elimination", "--domain", "algebra")["results"]
        self.assertIn({"id": cid, "title": "Solving Systems by Elimination", "domain": "algebra"}, hits)
        concept = self.etta("concept", "Solving", "Systems", "by", "Elimination")["concept"]
        self.assertEqual((concept["id"], concept["prerequisites"]),
                         (cid, [{"id": "alg_025", "title": "Solving Systems by Substitution"}]))
        self.assertTrue(concept["learning_objectives"] and concept["error_patterns"] and concept["leads_to"])
        self.assertNotIn("unlocks", concept)
        self.assertNotIn("mastery", json.dumps(concept), "the curriculum record holds no learner data")
        self.fails("E_UNKNOWN_CONCEPT", "concept", "alg_999")

        doctor = self.etta("doctor")
        self.assertIs(doctor["python_ok"], True)
        kinds = [CUR.kind(concept_id) for concept_id in CUR.ids()]
        self.assertEqual(doctor["curriculum"], {
            "id": C.CURRICULUM_ID, "version": C.CURRICULUM_VERSION, "subjects": len(CUR.domains()),
            "concepts": len(CUR.ids()), "bridges": kinds.count("bridge"), "capstones": kinds.count("capstone"),
            "projects": len(CUR.projects()), "problems": [], "matches_engine": True})
        self.assertEqual(doctor["curriculum"]["capstones"], len(CUR.domains()), "a capstone closes every subject")
        self.assertIs(doctor["healthy"], True)
        report = doctor["home"]
        self.assertEqual((report["state"], report["writable"], report["pending_quiz"]),
                         ("ok", True, {"pending": False}))
        self.assertEqual((report["seq"], report["history_events"]), (self.state()["seq"], self.state()["seq"] + 1))
        valid = self.etta("curriculum", "validate", home=NO_HOME)
        self.assertEqual((valid["valid"], valid["problems"], valid["concepts"], valid["projects"]),
                         (True, [], len(CUR.ids()), len(CUR.projects())))
        self.assertIs(self.etta("selfcheck", home=NO_HOME)["passed"], True)
        self.assertIs(self.etta("rebuild")["identical"], True)

    def other_homes(self):
        """A learner who skips placement starts from the first concept."""
        home = os.path.join(self.tmp, "Sam", "Etta")
        created = self.etta("init", "--goal-minutes", 15, "--tz", "Europe/London", "--utc-offset", 0, home=home)
        self.assertEqual(created["settings"]["utc_offset_minutes"], 0)
        skipped = self.etta("placement", "skip", home=home)
        self.assertEqual((skipped["seeded"], skipped["start"]["id"]), (0, "alg_001"))
        self.assertEqual(self.state(home)["concepts"], {})

        # Nothing is placed, so the first session starts at the first concept.
        self.assertEqual(self.etta("session", home=home)["queue"][0]["id"], CUR.ids()[0])

    def afterward(self):
        """Every command and flag was used, and nothing was written outside the learner's folders."""
        self.assertEqual(sorted(set(COMMANDS) - self.used), [], "commands of spec section 11 never run")
        self.assertEqual(sorted(set(FLAGS) - self.flags), [], "flags never used")
        self.assertEqual(sorted(os.listdir(self.scratch)), sorted(self.written),
                         "the engine writes nothing beside the files the tutor gave it")
        self.assertEqual(os.listdir(self.user_home), [])
        self.assertEqual(os.listdir(self.tempdir), [])
        self.assertEqual(sorted(os.listdir(self.home)),
                         ["PROGRESS.md", "backups", "charts", "dashboard.html", "etta.json", "exports", "history",
                          "lessons", "pending", "projects", "quizzes", "state.json", "state.json.bak"])
        self.assertEqual(sorted(os.listdir(os.path.join(self.home, "backups"))),
                         ["state-%s.json" % day(n) for n in (1, 2, 3, 5, 9, 10)])

        # The installed skill is exactly as it was: nothing added, removed, rewritten or touched.
        # C146: os.geteuid is not there on Windows, where this line stopped the whole journey.
        if hasattr(os, "geteuid") and os.geteuid() != 0:
            self.assertFalse(os.access(os.path.join(self.skill, "scripts"), os.W_OK))
        after = snapshot(self.skill)
        self.assertEqual(sorted(after), sorted(self.skill_before), "files appeared in or vanished from the skill")
        self.assertEqual(after, self.skill_before, "something inside the skill folder was written or touched")
        self.assertFalse([name for name in after if "__pycache__" in name or name.endswith(".pyc")])


class AChangedSentence(unittest.TestCase):
    """C383: the journey is one story on purpose, so a check that fails stops every later step.
    A check on the wording of a sentence (Journey.assertSays) is the exception: it is reported
    and the story goes on."""

    def told(self, words, said):
        reached = []

        class Story(Journey):
            def setUp(self):                # the helper alone: no copy of the skill is needed
                pass

            def test_ten_days(self):
                self.assertSays(words, said)
                reached.append("the next step")

        result = unittest.TestResult()
        Story("test_ten_days").run(result)
        return reached, result

    def test_a_sentence_that_changed_is_reported_and_does_not_stop_the_story(self):
        reached, result = self.told("is not complete yet", "8 of 10 right - a pass, with more to do.")
        self.assertEqual(reached, ["the next step"])
        self.assertFalse(result.wasSuccessful())
        self.assertEqual((len(result.failures), len(result.errors)), (1, 0))
        self.assertIn("'is not complete yet' not found in '8 of 10 right - a pass, with more to do.'",
                      result.failures[0][1])

    def test_a_sentence_that_holds_is_no_failure(self):
        reached, result = self.told("is not complete yet", "A pass, but it is not complete yet.")
        self.assertEqual(reached, ["the next step"])
        self.assertTrue(result.wasSuccessful())
        self.assertEqual(result.testsRun, 1)


if __name__ == "__main__":
    unittest.main()
