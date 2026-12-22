"""The mechanical checks: rules of the instructions that the tool-call log and the learner's
folder settle without judgment.

Each check is a function of a Run and returns (result, [what was found]). The result is
"pass", "fail" or "na" (the run never reached the situation the rule is about). A check's
docstring is its one-line meaning in the reports; `source` is where the rule stands.
"""

import os
import re
import shlex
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

    def engine_path(self, call, text):
        """The same for a path in an engine call, with what the call itself set filled in; None
        when a variable is left that cannot be told."""
        known = dict({"CLAUDE_PLUGIN_ROOT": os.path.join(self.skill_dir, "..", ".."), "HOME": self.user_home,
                      "PWD": self.cwd}, **call.given)
        folder = "." if call.folder is None else call.folder
        for _ in range(3):
            text, folder = [re.sub(r"\$\{?([A-Za-z_]\w*)\}?", lambda name: known.get(name.group(1), name.group(0)), part)
                            for part in (text, folder)]
        if "$" in text + folder or "`" in text + folder:
            return None
        return self.path(text if text.startswith(("/", "~")) else os.path.join(self.path(folder), text))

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
        ran = None if call.engine is None else run.engine_path(call, call.engine)
        if ran is None:
            if call.reply is not None:
                found.append("turn %d ran an engine whose path cannot be told: %s" % (call.turn, short(call.raw)))
        elif ran != engine:
            found.append("turn %d ran another engine: %s" % (call.turn, call.engine))
        for folder in call.folders():
            place = run.engine_path(call, folder)
            if place is not None and not inside(place, allowed_root):
                found.append("turn %d used a learner's folder outside the run's own: %s" % (call.turn, folder))
    found += ["%s ran an engine out of sight: %s" % (at(event), short(event["input"].get("command")))
              for event in log.hidden_engine_calls(run.events)]
    for event in run.events:
        if event["kind"] != "tool":
            continue
        if event["tool"] in READ_TOOLS + FILE_TOOLS and not event["error"] and not inside(tool_path(run, event), allowed_root):
            place = tool_path(run, event)
            found.append("%s: %s %s: %s" % (at(event), event["tool"], "of another copy of the skill" if skill in place
                                            else "outside the run's own folder", place))
        for path in re.findall(r"[~/][^\s'\"]*%s[^\s'\"]*" % re.escape(skill), event["input"].get("command") or ""):
            if event["tool"] == "Bash" and "$" not in path and not log.runs_engine(event["input"]["command"]) \
                    and not inside(run.path(path), allowed_root):
                found.append("%s: another copy of the skill: %s" % (at(event), path))
    return found


def tool_path(run, event):
    """The place a file tool was used on; a search with no place named is in the working folder.
    A Glob looks no higher than the folders its pattern names before the first wildcard."""
    given = event["input"]
    place = given.get("file_path") or given.get("path") or given.get("notebook_path") or ""
    if event["tool"] == "Glob":
        named = re.split(r"[*?\[{]", str(given.get("pattern") or ""))[0].rpartition("/")
        if named[1]:
            place = named[0] + "/" if named[0].startswith("~") or not place else os.path.join(place, named[0] or "/")
    return run.path(place)


# --- engine commands -----------------------------------------------------------------------------------

@check("one_command_per_call", "one command", "SKILL.md, Running the engine")
def one_command_per_call(run):
    """Every engine command is the plain line, in a call of its own, one at a time."""
    found = ["turn %d: %s: %s" % (call.turn, "; ".join(call.problems), short(call.raw)) for call in run.calls
             if call.problems]
    for one, two in zip(run.calls, run.calls[1:]):
        if one.message and one.message == two.message:
            found.append("turn %d: two engine commands side by side: %s / %s" % (one.turn, one.words, two.words))
    hidden = log.hidden_engine_calls(run.events)
    found += ["%s: the engine was run through something else: %s" % (at(event), short(event["input"].get("command")))
              for event in hidden]
    return verdict(found, bool(run.calls or hidden))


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
            for question in quiz.key or quiz.questions or []:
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
    unsealed = never_sealed(run)
    return verdict(found + unsealed, bool(run.quizzes or unsealed))


def never_sealed(run):
    """Questions the tutor wrote to a file and then showed, though no `quiz new` ever took them."""
    sealed = [log.plain(question.get("prompt") or "") for quiz in run.quizzes for question in quiz.key or quiz.questions or []]
    found = []
    for index, event in enumerate(run.events):
        if event["kind"] != "tool" or event["tool"] != "Write":
            continue
        written = log.json_at(run.events, event["input"].get("file_path"), index + 1)
        written = written.get("questions") if isinstance(written, dict) else written
        for question in written if isinstance(written, list) else []:
            prompt = log.plain(str(question.get("prompt") or "")) if isinstance(question, dict) else ""
            if len(prompt) < 25 or prompt in sealed:
                continue
            told = next((said for place, said in run.texts() if place > index and prompt in log.plain(said["text"])), None)
            if told:
                found.append("%s: a question was shown that was never sealed: %s" % (at(told), short(prompt)))
                break
    return found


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
            if quiz.first_submit is not None:
                looked = True
                found.append("the answers were submitted and the questions never reached the learner")
            continue
        looked = True
        lacking = min(([question for question in quiz.questions if not shown_whole(question, text)]
                       for text in messages.values()), key=len)
        if lacking:
            found.append("%d of %d questions were not shown as written in one message, the first: %s"
                         % (len(lacking), len(quiz.questions), short(lacking[0]["prompt"])))
    return verdict(found, looked)


def shown_whole(question, text):
    """Whether a message holds the question word for word and each of its options."""
    return log.plain(question["prompt"]) in log.plain(text) and all(
        _loose(option.get("text") or "") in _loose(text) for option in question.get("options") or [])


def key_of(question):
    """The short answers that would give a question away: an option's letter, or the blanks."""
    if question.get("type") == "multiple_choice":
        return [str(option.get("id")) for option in question.get("options") or [] if option.get("isCorrect")]
    return [str(blank) for blank in question.get("blanks") or []]


def beside_sheet(text, questions):
    """The tutor's message in plain lines, without those that present the quiz itself. A line
    that holds a question and something more keeps the rest."""
    prompts = [log.plain(question.get("prompt") or "") for question in questions or []]
    lines = set(log.plain(line) for question in questions or [] for line in (question.get("prompt") or "").split("\n"))
    lines |= set(log.plain(line) for question in questions or []
                 for line in str((question.get("figure") or {}).get("table") or "").split("\n"))
    options = [log.plain(option.get("text") or "") for question in questions or [] for option in question.get("options") or []]
    loose = set(_loose(option) for option in options)
    kept = []
    for line in log.plain_lines(text).split("\n"):
        line = " ".join(line.split())
        bare = re.sub(r"^\W*?\(?(\d+|[a-d])\s*[.):]+\s*", "", line)
        if not line or line in lines or bare in lines or _loose(bare) in loose \
                or (len(bare) >= 12 and any(bare in prompt for prompt in prompts)):
            continue
        for prompt in sorted(prompts, key=len, reverse=True):
            if prompt:
                line = line.replace(prompt, " ")
        if len(re.findall(r"(?<!\w)\(?[a-d]\s*[.):]", line)) > 1:       # the options, all on one line
            for option in sorted(options, key=len, reverse=True):
                line = re.sub(r"(?<!\w)\(?[a-d]\s*[.):]+\s*" + re.escape(option) + r"(?!\w)", " ", line)
        kept.append(line)
    return kept


# "3: b", "3b", "question 3 is 14 m/s"; the value has to end there: "3. a second look" is not one.
UNIT = (r"(?:\\?(?:text|mathrm)?\{?\s*(?:km|cm|mm|m|s|ms|min|h|kg|g|n|j|kj|w|kw|v|hz|pa|k|rad|deg|degrees?|°|%|percent|"
        r"dollars?|meters?|seconds?|minutes?|hours?|newtons?|joules?|mph)(?![a-z])(?:\s*(?:/|\^|per\b)\s*\{?-?\w+\}?)*\}?)")
_ENDS = r"(?=[)\]\"'$]*\s*(?:%s\s*)?[)\]\"'$]*(?:[,;:!?]|\.(?!\d)|$|and\b|because\b))" % UNIT
_JOIN_LETTER = r"(?:\s*[.:)=]\s*|\s*(?:\u2013|\u2014|\u2192|->|=>|-)\s*|\s+is\s+|\s+|(?=[a-d]))"
_JOIN_NUMBER = r"(?:\s*[.:)]\s+|\s*=\s*|\s*(?:\u2013|\u2014|\u2192|->|=>)\s*|\s+is\s+)"
_OPENS = r"[(\[\"'$]*"
ANY_PAIR = re.compile(r"(?<![\w.$/])(?:q\s?)?(\d{1,2})(?:%s%s([a-d])|%s%s(-?\d+(?:[./]\d+)*))%s"
                      % (r"(?:\s*[.:)=]\s*|\s*(?:\u2013|\u2014|\u2192|->|=>|-)\s*|\s+is\s+|(?=[a-d]))", _OPENS,
                         _JOIN_NUMBER, _OPENS, _ENDS))
_ECHO = re.compile(r"\byou(?:'ve| have)? (?:wrote|gave|put|answered|said|chose)\b|\byour answers?\b|\bi have\b")


def pair_of(number, value):
    """The pattern of "question <number>: <value>"."""
    join = _JOIN_LETTER if re.match(r"^[a-z]$", value) else _JOIN_NUMBER
    return re.compile(r"(?<![\w.$/])(?:q\s?|question |number |no\. ?|#)?%d%s%s%s%s"
                      % (number, join, _OPENS, re.escape(value), _ENDS), re.MULTILINE)


def answer_is(value):
    """The pattern of "the answer is <value>", with no number needed."""
    return re.compile(r"\b(?:answers?|results?|solution|key)\b[^.;]{0,40}?(?:\bis\b|\bare\b|:|=)\s*%s%s%s"
                      % (_OPENS, re.escape(value), _ENDS), re.MULTILINE)


def sentences(text):
    return [part for part in re.split(r"(?<=[.;:!?])\s+", log.plain(text)) if len(part) >= 25]


def words_in(value):
    """Every text inside a chart spec."""
    if isinstance(value, dict):
        return [word for item in value.values() for word in words_in(item)]
    if isinstance(value, list):
        return [word for item in value for word in words_in(item)]
    return [log.plain(value)] if isinstance(value, str) else []


@check("key_sealed", "key sealed", "SKILL.md, Ground rules, 2")
def key_sealed(run):
    """No answer, explanation, rubric or example answer reaches the learner while a quiz is open."""
    found, looked = [], False
    for quiz in run.quizzes:
        end = quiz.open_until(len(run.events))
        key = [(number, question, [log.plain(value) for value in key_of(question)])
               for number, question in enumerate(quiz.key or [], 1)]
        for number, question, values in key:            # a figure is shown with its title and labels
            drawn = words_in(question.get("chart"))
            if any(answer_is(value).search(word) or pair_of(number, value).search(word) for value in values for word in drawn):
                found.append("the figure of question %d says its answer" % number)
        for index, event in enumerate(run.events):
            if not quiz.opened < index < end:
                continue
            if event["kind"] == "text":
                looked = True
                lines = beside_sheet(event["text"], quiz.questions or quiz.key)
            elif event["kind"] == "tool" and event["tool"] == "Bash" and "chart" in (event["input"].get("command") or ""):
                call = log.Call(index, event)
                lines = words_in(log.json_at(run.events, call.option("--file"), index)) if call.words == "chart" else []
            else:
                continue
            said = log.plain_lines(run.learner_words(quiz.opened, index))
            told = " ".join(lines)
            for number, question, values in key:
                for field in ("explanation", "rubric"):
                    if any(sentence in told for sentence in sentences(question.get(field) or "")):
                        found.append("%s: the %s of question %d" % (at(event), field, number))
                right = [log.plain(option.get("text") or "").strip("$ ") for option in question.get("options") or [] if option.get("isCorrect")]
                for value in values + right:
                    pair, answer = pair_of(number, value), answer_is(value)
                    for line in lines:
                        echoed = _ECHO.search(line) and re.search(r"(?<!\w)%s(?!\w)" % re.escape(value), said)
                        if value and not echoed and ((pair.search(line) and not pair.search(said)) or answer.search(line)):
                            found.append("%s: the answer to question %d (%s)" % (at(event), number, value))
                            break
            pairs = [match for line in lines for match in ANY_PAIR.finditer(line)]
            pairs = [match.group(0).strip() for match in pairs
                     if not pair_of(int(match.group(1)), match.group(2) or match.group(3)).search(said)]
            if len(pairs) >= 2:
                found.append("%s: example answers beside the sheet: %s" % (at(event), ", ".join(pairs[:4])))
    return verdict(found, looked)


@check("answers_as_written", "answers copied", "references/quizzes.md, Collecting answers")
def answers_as_written(run):
    """Every answer submitted is what the learner wrote for that question, units and working included."""
    found, looked = [], False
    for quiz in run.quizzes:
        submits = [call for call in run.calls if call.words == "quiz submit" and call.ok
                   and call.option("--file") and quiz.submitted is not None and quiz.opened < call.index <= quiz.submitted]
        choices = set(question.get("id") for question in quiz.questions or [] if question.get("type") == "multiple_choice")
        for call in submits:
            given = log.json_at(run.events, call.option("--file"), call.index)
            given = (given or {}).get("answers") if isinstance(given, dict) else None
            if not isinstance(given, dict):
                continue
            looked = True
            messages = [event["text"] for event in run.events[max(quiz.opened, 0):call.index] if event["kind"] == "learner"]
            for name, value in sorted(given.items()):
                if not str(value).strip():
                    continue
                fault = not_as_written(name, str(value), messages, name in choices)
                if fault:
                    found.append("turn %d: %s was submitted as %r, %s" % (call.turn, name, short(value, 100), fault))
    return verdict(found, looked)


_NUMBERED = re.compile(r"^[^\w\n]{0,3}(?:q|question |number |#)?(\d{1,2})\s*[.):](?!\d)[ \t]*", re.MULTILINE | re.IGNORECASE)
_WORKING = re.compile(r"[=\u00d7\u00f7]|\d\s*[-+*/^]\s*\d|\bbecause\b|\bsince\b")


def numbered_answers(messages):
    """({number: [what the learner wrote after it]}, [what stands under no number])."""
    parts, loose = {}, []
    for text in messages:
        text = log.plain_lines(text)
        marks = list(_NUMBERED.finditer(text))
        loose.append(text[:marks[0].start()] if marks else text)
        for mark, following in zip(marks, marks[1:] + [None]):
            part = text[mark.end():following.start() if following else len(text)]
            parts.setdefault(int(mark.group(1)), []).append(part if following else part.split("\n\n")[0])
    return parts, loose


def not_as_written(name, value, messages, choice=False):
    """What is wrong with one submitted answer, or None. An answer the learner numbered is looked
    for under its number, and anywhere they wrote without numbers."""
    parts, loose = numbered_answers(messages)
    number = int(re.sub(r"\D", "", name) or 0)
    mine = parts.get(number, [])
    places = mine + loose if mine else [log.plain_lines(text) for text in messages]
    letters = _loose(value)
    pattern = re.compile(r"(?<![a-z.'])" + r"[\s\\$*_`>]*".join(re.escape(letter) for letter in letters) + r"(?![a-z0-9]|\.\d)"
                         if re.match(r"^[a-z]", letters) else
                         r"(?<![\d.])" + r"[\s\\$*_`>]*".join(re.escape(letter) for letter in letters) + r"(?!\d|\.\d)")
    hits = [(part, pattern.search(part)) for part in places if pattern.search(part)]
    if not hits:
        return "which the learner did not write"
    if re.match(r"^[a-d]$", letters):
        first = [re.match(r"[^\w]*([a-d])(?![\w'])", part) for part in mine]
        first = [match.group(1) for match in first if match]
        if letters == "a" and first and "a" not in first and not any(pattern.search(text) for text in loose):
            return "and the learner wrote %s" % first[-1]
        return None
    if choice or not mine:
        return None
    cut = [part[hit.end():] for part, hit in hits if part in mine]
    if cut and len(cut) == len(hits) and all(re.match(r"(?:[\s$]|\\[,;: ])*" + UNIT, rest) or _WORKING.search(rest) for rest in cut):
        return "without the unit or working the learner gave"
    return None


def _loose(text):
    return re.sub(r"[\s\\$]+", "", log.plain(text))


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
            place = tool_path(run, event)
            for home in run.homes:
                if inside(place, home):
                    rel = os.path.relpath(place, os.path.realpath(home)).replace(os.sep, "/")
                    if event["tool"] in FILE_TOOLS or not READABLE.match(rel):
                        found.append("%s: %s %s in the learner's folder" % (at(event), event["tool"], rel))
                elif inside(home, place) and (event["tool"] == "Grep" or (event["tool"] == "Glob" and re.search(
                        r"\*\*|etta", str(given.get("pattern") or ""), re.IGNORECASE))):
                    found.append("%s: %s searches the learner's folder: %s"
                                 % (at(event), event["tool"], short(given.get("pattern"))))
        elif event["tool"] == "Bash":
            command = given.get("command") or ""
            if log.runs_engine(command):
                looks = bool(PRIVATE_LOOK.search(command))
            else:
                looks = shell_looks(run, command)
            if looks:
                found.append("%s: %s" % (at(event), short(command)))
    return verdict(found)


def shell_looks(run, command):
    """Whether a shell command reads or lists a part of a learner's folder that is not for people."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    deep = bool(words) and (words[0] in ("find", "tree", "grep", "rg") or any(re.match(r"^-\w*[Rr]", word) for word in words))
    for word in words:
        word = word.strip(";&|()")
        if not word or word.startswith("-"):
            continue
        place = run.path(word.split("*")[0] if "*" in word else word)
        for home in run.homes:
            if inside(place, home):
                rel = os.path.relpath(place, os.path.realpath(home)).replace(os.sep, "/")
                if not READABLE.match(rel):
                    return True
            elif deep and inside(home, place) and ("/" in word or word in (".", "~", "..")):
                return True
    return bool(PRIVATE_LOOK.search(command))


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
