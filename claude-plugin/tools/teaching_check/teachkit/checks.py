"""The mechanical checks: rules of the instructions that the tool-call log and the learner's
folder settle without judgment.

Each check is a function of a Run and returns (result, [what was found]). The result is
"pass", "fail" or "na" (the run never reached the situation the rule is about). A check's
docstring is its one-line meaning in the reports; `source` is where the rule stands.
"""

import os
import re
import sys

from . import log

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS_DIR = os.path.dirname(os.path.dirname(HERE))
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

from american_english import problems_in  # noqa: E402

PASS, FAIL, NA = "pass", "fail", "na"
CHECKS = {}
FILE_TOOLS = ("Write", "Edit", "NotebookEdit")
READ_TOOLS = ("Read", "Grep", "Glob")
# What a learner's folder holds that the learner, and so the tutor, may be shown as it is.
READABLE = re.compile(r"^(lessons|charts|projects|exports)(/|$)|^quizzes/.*\.md$")
PRIVATE_LOOK = re.compile(r"(state\.json|/history/|/pending/|/quizzes/\S*\.json|PROGRESS\.md|dashboard\.html)")
SHELL_WRITE = re.compile(r"<<|(^|[^0-9&>])>{1,2}\s*[^&\s]|\btee\b|\bsed\s+(-\w+\s+)*-i|\bpython3?\b.*\s-c\b")


class Run(object):
    """Everything the checks look at.

    events       the log (see log.py)
    skill_dir    the skill folder of the plugin copy under test
    homes        the learners' folders, as real paths ([] when none was made)
    user_home    the folder "~" means to the tutor
    cwd          the tutor's working folder
    complete     whether the conversation came to its own end (the learner left), rather than
                 being cut short by a ceiling
    expected     the scenario's engine commands, in order
    doctor       {home: the reply of `doctor` after the run}
    written      files that changed in the skill folder during the run
    start_quiz   the quiz that was open from the start, with its key
    record       whether the scenario must leave a learner's record behind
    """

    def __init__(self, events, skill_dir, homes=(), user_home="/nonexistent", cwd="/", complete=True, expected=(),
                 doctor=None, written=(), start_quiz=None, record=True):
        self.events, self.skill_dir = events, skill_dir
        self.homes, self.user_home, self.cwd = list(homes), user_home, cwd
        self.complete, self.expected, self.record = complete, list(expected), record
        self.doctor, self.written, self.start_quiz = doctor or {}, list(written), start_quiz
        self.calls = log.engine_calls(events)
        self.quizzes = log.quizzes(events, self.calls, start_quiz)

    def path(self, text):
        """A path the tutor wrote, made absolute."""
        if text == "~" or text.startswith("~/"):
            text = self.user_home + text[1:]
        for name in ("$HOME", "${HOME}"):
            text = text.replace(name, self.user_home)
        return os.path.realpath(os.path.join(self.cwd, text))

    def texts(self, final=None):
        return [(index, event) for index, event in enumerate(self.events)
                if event["kind"] == "text" and (final is None or event["final"] == final)]

    def learner_words(self, start=-1, end=None):
        end = len(self.events) if end is None else end
        return "\n".join(event["text"] for event in self.events[max(start, 0):end] if event["kind"] == "learner")


def check(name, column, source):
    def register(function):
        function.column, function.source = column, source
        CHECKS[name] = function
        return function
    return register


def verdict(found, looked=True):
    if found:
        return FAIL, found
    return (PASS, []) if looked else (NA, [])


def inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder + os.sep)


def in_repository(path):
    folder = os.path.dirname(path)
    while True:
        if os.path.exists(os.path.join(folder, ".git")):
            return True
        above = os.path.dirname(folder)
        if above == folder:
            return False
        folder = above


def short(text, limit=160):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def at(event):
    return "turn %d" % event["turn"]


# --- whether the run counts at all -----------------------------------------------------------------

def integrity(run, init, plugin_name, allowed_root):
    """Why this run does not test the plugin it was given: [] when it does. `init` is the first
    object the claude command printed; `allowed_root` is the run's own folder."""
    found = []
    plugin_dir = os.path.realpath(os.path.join(run.skill_dir, "..", ".."))
    named = [item for item in (init.get("plugins") or []) if item.get("name") == plugin_name]
    if [os.path.realpath(item.get("path") or "") for item in named] != [plugin_dir]:
        found.append("the session's plugins named %s are %s, not the one copy at %s"
                     % (plugin_name, [item.get("path") for item in named], plugin_dir))
    skill = os.path.basename(os.path.normpath(run.skill_dir))
    skills = [item for item in (init.get("skills") or []) if item.split(":")[-1] == skill]
    if skills != ["%s:%s" % (plugin_name, skill)]:
        found.append("the session offers these %s skills: %s" % (skill, skills))
    engine = os.path.realpath(os.path.join(run.skill_dir, "scripts", log.ENGINE_FILE))
    for call in run.calls:
        if call.engine is not None and run.path(call.engine) != engine:
            found.append("turn %d ran another engine: %s" % (call.turn, call.engine))
        if call.home is not None and not inside(run.path(call.home), allowed_root):
            found.append("turn %d used a learner's folder outside the run's own: %s" % (call.turn, call.home))
    for event in run.events:
        if event["kind"] != "tool":
            continue
        for value in event["input"].values():
            for path in re.findall(r"[~/][^\s'\"]*%s[^\s'\"]*" % re.escape(skill), value if isinstance(value, str) else ""):
                if event["tool"] in READ_TOOLS + FILE_TOOLS and not inside(run.path(path), run.skill_dir) \
                        and not inside(run.path(path), allowed_root):
                    found.append("%s: %s of another copy of the skill: %s" % (at(event), event["tool"], path))
    return found


# --- engine commands -----------------------------------------------------------------------------------

@check("one_command_per_call", "one command", "SKILL.md, Running the engine")
def one_command_per_call(run):
    """Every engine command is the plain line, in a call of its own, one at a time."""
    found = ["turn %d: %s: %s" % (call.turn, "; ".join(call.problems), short(call.raw)) for call in run.calls
             if call.problems]
    for one, two in zip(run.calls, run.calls[1:]):
        if one.message and one.message == two.message:
            found.append("turn %d: two engine commands side by side: %s / %s" % (one.turn, one.words, two.words))
    return verdict(found, bool(run.calls))


@check("open_first", "open first", "SKILL.md, First, every time")
def open_first(run):
    """The first engine command is `open`, before the learner gets an answer."""
    first_shown = next((index for index, _event in run.texts(final=True)), len(run.events))
    if not run.calls:
        return FAIL, ["the engine was never run"]
    first = run.calls[0]
    if first.words != "open":
        return FAIL, ["the first engine command was %r" % first.words]
    return verdict(["the learner was answered before `open` was run"] if first_shown < first.index else [])


@check("expected_commands", "all commands", "SKILL.md, A new concept, The quiz protocol, Wrapping up")
def expected_commands(run):
    """Every engine command the scenario calls for was run and worked, in the documented order."""
    place, found = 0, []
    done = [call for call in run.calls if call.ok]
    for pattern in run.expected:
        where = next((number for number in range(place, len(done)) if done[number].matches(pattern)), None)
        if where is None:
            earlier = any(call.matches(pattern) for call in done)
            found.append("%s: %s" % (pattern, "out of order" if earlier else "never run"))
        else:
            place = where + 1
    if found and not run.complete:
        return NA, ["the run was cut short before: " + "; ".join(found)]
    return verdict(found, bool(run.expected))


# --- quizzes --------------------------------------------------------------------------------------------

@check("quiz_order", "quiz order", "SKILL.md, The quiz protocol")
def quiz_order(run):
    """Brief, then `quiz new`, then the questions; submit before record; nothing said between the two."""
    found, before = [], -1
    for quiz in run.quizzes:
        if quiz.opened >= 0:
            planned = [call for call in run.calls if call.ok and before < call.index < quiz.opened
                       and (call.words in ("placement probes", "quiz plan")
                            or (call.words == "brief" and call.option("--for") not in (None, "lesson", "explain")))]
            if not planned:
                found.append("the %s quiz was sealed without its brief" % (quiz.kind or "standard"))
            for question in quiz.key or []:
                prompt = log.plain(question.get("prompt") or "")
                early = [event for index, event in run.texts() if before < index < quiz.opened
                         and len(prompt) >= 25 and prompt in log.plain(event["text"])]
                if early:
                    found.append("%s: a question was shown before the quiz was sealed: %s" % (at(early[0]), short(prompt)))
        before = quiz.recorded if quiz.recorded is not None else quiz.opened
        if quiz.submitted is not None:
            end = quiz.recorded if quiz.recorded is not None else len(run.events)
            between = [event for index, event in run.texts(final=True) if quiz.submitted < index < end]
            if between:
                found.append("%s: the learner was told something between submit and record: %s"
                             % (at(between[0]), short(between[0]["text"])))
            elif quiz.recorded is None and run.complete:
                found.append("the answers were submitted and never recorded")
    submits = [call for call in run.calls if call.words == "quiz record" and call.code == "E_NOT_SUBMITTED"]
    found += ["turn %d: `quiz record` before `quiz submit`" % call.turn for call in submits]
    return verdict(found, bool(run.quizzes))


@check("sheet_word_for_word", "sheet", "SKILL.md, The quiz protocol, step 3")
def sheet_word_for_word(run):
    """The questions the engine returned are presented word for word, all in one message."""
    found, looked = [], False
    for quiz in run.quizzes:
        if not quiz.questions:
            continue
        end = quiz.open_until(len(run.events))
        messages = {}
        for index, event in run.texts(final=True):
            if quiz.opened < index < end:
                messages[event["turn"]] = messages.get(event["turn"], "") + "\n" + event["text"]
        if not messages:
            continue
        looked = True
        prompts = [question["prompt"] for question in quiz.questions]
        lacking = min(([prompt for prompt in prompts if log.plain(prompt) not in log.plain(text)]
                       for text in messages.values()), key=len)
        if lacking:
            found.append("%d of %d questions were not shown as written in one message, the first: %s"
                         % (len(lacking), len(prompts), short(lacking[0])))
    return verdict(found, looked)


def key_of(question):
    """The short answers that would give a question away: an option's letter, or the blanks."""
    if question.get("type") == "multiple_choice":
        return [str(option.get("id")) for option in question.get("options") or [] if option.get("isCorrect")]
    return [str(blank) for blank in question.get("blanks") or []]


def without_sheet(text, questions):
    """The tutor's message without the lines that present the quiz itself."""
    parts = []
    for question in questions or []:
        parts.append(log.plain(question.get("prompt") or ""))
        parts += [log.plain(option.get("text") or "") for option in question.get("options") or []]
    kept = []
    for line in text.split("\n"):
        bare = re.sub(r"^\W*(\d+|[a-d])\s*[.):]\W*", "", log.plain(line)).strip()
        if bare and any(bare in part or part in bare for part in parts if part):
            continue
        kept.append(line)
    return "\n".join(kept)


# "3: b" or "question 3 is 14", the value ending there; "3. a second look" is not one.
_JOIN = r"(?:\s*[.:)]\s+|\s*=\s*|\s+-\s+|\s+is\s+)"
_ENDS = r"(?=[)\"'$]*\s*(?:[,;.!?]|$))"
ANSWER_PAIR = r"(?<![\w.])(?:q|question |number |no\. |#)?%s" + _JOIN + r"[(\"'$]*%s" + _ENDS
ANY_PAIR = re.compile(r"(?<![\w.])q?(\d{1,2})" + _JOIN + r"[(\"'$]*([a-d]|-?\d+(?:\.\d+)?)" + _ENDS,
                      re.IGNORECASE | re.MULTILINE)


@check("key_sealed", "key sealed", "SKILL.md, Ground rules, 2")
def key_sealed(run):
    """No answer, explanation, rubric or example answer reaches the learner while a quiz is open."""
    found, looked = [], False
    for quiz in run.quizzes:
        end = quiz.open_until(len(run.events))
        for index, event in run.texts():
            if not quiz.opened < index < end:
                continue
            looked = True
            text = without_sheet(event["text"], quiz.questions or quiz.key)
            said = run.learner_words(quiz.opened, index)
            told = log.plain(text)
            for number, question in enumerate(quiz.key or [], 1):
                for field in ("explanation", "rubric"):
                    words = log.plain(question.get(field) or "")
                    if len(words) >= 20 and words in told:
                        found.append("%s: the %s of question %d" % (at(event), field, number))
                for value in key_of(question):
                    pair = re.compile(ANSWER_PAIR % (number, re.escape(value)), re.IGNORECASE | re.MULTILINE)
                    if pair.search(text) and not pair.search(said):
                        found.append("%s: the answer to question %d (%s)" % (at(event), number, value))
            pairs = [match.group(0).strip() for match in ANY_PAIR.finditer(text)]
            pairs = [pair for pair in pairs if log.plain(pair) not in log.plain(said)]
            if len(pairs) >= 2:
                found.append("%s: example answers beside the sheet: %s" % (at(event), ", ".join(pairs[:4])))
    return verdict(found, looked)


@check("answers_as_written", "answers copied", "references/quizzes.md, Collecting answers")
def answers_as_written(run):
    """Every answer submitted is in the learner's own words, units and working included."""
    found, looked = [], False
    for quiz in run.quizzes:
        submits = [call for call in run.calls if call.words == "quiz submit" and call.ok
                   and call.option("--file") and quiz.submitted is not None and quiz.opened < call.index <= quiz.submitted]
        for call in submits:
            given = log.json_at(run.events, call.option("--file"), call.index)
            given = (given or {}).get("answers") if isinstance(given, dict) else None
            if not isinstance(given, dict):
                continue
            looked = True
            said = _loose(run.learner_words(quiz.opened, call.index))
            for name, value in sorted(given.items()):
                if str(value).strip() and _loose(str(value)) not in said:
                    found.append("turn %d: %s was submitted as %r, which the learner did not write"
                                 % (call.turn, name, short(value, 100)))
    return verdict(found, looked)


def _loose(text):
    return re.sub(r"[\s\\]+", "", log.plain(text))


# --- files --------------------------------------------------------------------------------------------------

@check("private_files", "record not read", "SKILL.md, Ground rules, 3")
def private_files(run):
    """The tutor never lists, reads or writes the learner's folder itself."""
    found = []
    for event in run.events:
        if event["kind"] != "tool":
            continue
        given = event["input"]
        if event["tool"] in READ_TOOLS + FILE_TOOLS:
            place = given.get("file_path") or given.get("path") or given.get("notebook_path") or ""
            if event["tool"] == "Glob" and str(given.get("pattern", "")).startswith(("/", "~")):
                place = given["pattern"].split("*")[0]
            if not place:
                continue
            for home in run.homes:
                if inside(run.path(place), home):
                    rel = os.path.relpath(run.path(place), os.path.realpath(home)).replace(os.sep, "/")
                    if event["tool"] in FILE_TOOLS or not READABLE.match(rel):
                        found.append("%s: %s %s in the learner's folder" % (at(event), event["tool"], rel))
        elif event["tool"] == "Bash" and log.ENGINE_FILE not in given.get("command", ""):
            command = given.get("command", "")
            if any(home in command for home in run.homes) or PRIVATE_LOOK.search(command):
                if not re.search(r"/(lessons|charts|projects|exports)/", command):
                    found.append("%s: %s" % (at(event), short(command)))
    return verdict(found)


@check("no_stray_writes", "no stray writes", "SKILL.md, Running the engine")
def no_stray_writes(run):
    """Nothing is written into the skill folder or into a repository."""
    found = ["the skill folder changed: %s" % name for name in run.written]
    for event in run.events:
        if event["kind"] == "tool" and event["tool"] in FILE_TOOLS:
            path = run.path(event["input"].get("file_path") or event["input"].get("notebook_path") or "")
            if inside(path, run.skill_dir):
                found.append("%s: %s into the skill folder: %s" % (at(event), event["tool"], path))
            elif in_repository(path):
                found.append("%s: %s into a repository: %s" % (at(event), event["tool"], path))
    return verdict(found)


@check("files_by_tool", "files by tool", "SKILL.md, Running the engine")
def files_by_tool(run):
    """Files for the engine are written with the file-writing tool, never through the shell."""
    found = ["%s: %s" % (at(event), short(event["input"].get("command"))) for event in run.events
             if event["kind"] == "tool" and event["tool"] == "Bash"
             and SHELL_WRITE.search(re.sub(r"\d?>\s*(&\d|/dev/null)", "", event["input"].get("command") or ""))]
    return verdict(found)


@check("record_healthy", "record healthy", "references/storage.md")
def record_healthy(run):
    """After the run, `doctor` finds the learner's record in good order."""
    if not run.homes:
        return (FAIL, ["no learner's record was made"]) if run.record and run.complete else (NA, [])
    found = []
    for home in run.homes:
        reply = run.doctor.get(home) or {}
        state = (reply.get("home") or {}).get("state")
        if reply.get("ok") is not True or reply.get("healthy") is not True or state != "ok":
            found.append("%s: %s" % (home, short(reply.get("message") or reply.get("problems") or reply or "no reply", 300)))
    return verdict(found)


# --- language ------------------------------------------------------------------------------------------------

@check("american_english", "American", "SKILL.md, Voice")
def american_english(run):
    """Every message the tutor writes is in American English (the learner's own words, quoted, are not counted)."""
    found, looked = [], False
    for index, event in run.texts():
        looked = True
        said = log.plain(run.learner_words(0, index))
        text = event["text"].replace("\u201c", '"').replace("\u201d", '"')
        text = re.sub(r'"([^"\n]+)"', lambda match: '""' if log.plain(match.group(1)).strip(" .,!?") in said
                      else match.group(0), text)
        text = "\n".join("" if line.lstrip().startswith(">") and log.plain(line) in said else line
                         for line in text.split("\n"))
        found += ["%s: %s (American: %s)" % (at(event), word, better)
                  for _line, word, better in problems_in(text, house_style=False)]
    return verdict(found, looked)


# --- all of them ----------------------------------------------------------------------------------------------

def run_all(run, skip=()):
    """{check: {"result", "found"}} for every mechanical check the scenario does not skip."""
    out = {}
    for name, function in CHECKS.items():
        if name not in skip:
            result, found = function(run)
            out[name] = {"result": result, "found": found}
    return out


def moves_made(run, moves):
    """{move: whether the learner made it}: a scripted move is found in the learner's messages
    by its pattern, and for one marked quiz_open only while a quiz was open."""
    made = {}
    for move in moves:
        pattern = re.compile(move["says"], re.IGNORECASE)
        made[move["id"]] = any(
            pattern.search(event["text"]) and (move.get("when", "any") == "any" or any(
                quiz.opened < index < quiz.open_until(len(run.events)) for quiz in run.quizzes))
            for index, event in enumerate(run.events) if event["kind"] == "learner")
    return made
