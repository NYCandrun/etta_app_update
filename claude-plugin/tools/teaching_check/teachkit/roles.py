"""The three model roles (tutor, learner, judge), each a session of its own of the claude
command line, and the canned roles that stand in for them in a dry run.

Every call is `claude -p` with the message on standard input. The sessions are kept apart from
whatever is installed on this machine: each has a new home folder and a new settings folder
(CLAUDE_CONFIG_DIR), loads no settings, no MCP server and no plugin but the one it is given,
and gets only the environment variables listed below. So the sign-in has to come from the
environment (see README.md).
"""

import json
import os
import re
import subprocess
import sys
import uuid

from . import log

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_MODEL = "opus"
CALL_TIMEOUT_SECONDS = 1500
TUTOR_TOOLS = "Bash,Read,Write,Edit,Glob,Grep,Skill,Task"
PASSED_ON = ("PATH", "LANG", "LC_ALL", "TERM", "USER", "SHELL",
             "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
             "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CLAUDE_CODE_OAUTH_TOKEN",
             "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLOUD_ML_REGION")
PASSED_ON_STARTS = ("ANTHROPIC_",)
CLOUD_STARTS = {"CLAUDE_CODE_USE_BEDROCK": "AWS_", "CLAUDE_CODE_USE_VERTEX": "GOOGLE_"}


class RoleFailed(Exception):
    """A model call did not give an answer."""


class CeilingReached(RoleFailed):
    """A call was stopped by what it was allowed to cost. `objects` is what it had printed."""

    def __init__(self, objects):
        super().__init__("the call was stopped by the cost ceiling")
        self.objects = objects


def environment(home, config, tmp, model=None):
    """The environment of one role: nothing from this session but the sign-in and the network.
    The time zone is the one the starting folders are made in; helper agents get the same model."""
    starts = PASSED_ON_STARTS + tuple(start for name, start in CLOUD_STARTS.items() if os.environ.get(name))
    env = dict((name, value) for name, value in os.environ.items() if name in PASSED_ON or name.startswith(starts))
    env.update({"HOME": home, "CLAUDE_CONFIG_DIR": config, "TMPDIR": tmp,
                "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                "DISABLE_AUTOUPDATER": "1", "PYTHONDONTWRITEBYTECODE": "1", "TZ": "UTC"})
    if model:
        env["CLAUDE_CODE_SUBAGENT_MODEL"] = model
    return env


def cost_of(result, before=0.0):
    """What one call cost, from its result. On a resumed session "total_cost_usd" counts the whole
    session so far, so the per-model figures since the last result are used where they are given,
    and otherwise what the total has grown by since `before`, the total of the call before."""
    since = result.get("model_usage_since_last_result")
    if isinstance(since, dict) and since:
        return sum(usage.get("costUSD") or 0.0 for usage in since.values())
    total = result.get("total_cost_usd") or 0.0
    return total - before if total >= before else total


class Session(object):
    """One role's conversation with the model. `spent` is what its calls have cost."""

    def __init__(self, folder, model, claude="claude", cwd=None, home=None, tmp=None):
        self.model, self.claude = model, claude
        self.session_id, self.started, self.spent, self.calls = str(uuid.uuid4()), False, 0.0, 0
        self.total = 0.0
        self.cwd = cwd or os.path.join(folder, "cwd")
        home, tmp = home or os.path.join(folder, "home"), tmp or os.path.join(folder, "tmp")
        config = os.path.join(folder, "config")
        for path in (self.cwd, home, tmp, config):
            os.makedirs(path, exist_ok=True)
        self.env = environment(home, config, tmp, model)
        self.models = set()

    def options(self):
        return []

    def say(self, message, budget):
        """Send one message. Returns the JSON objects the command printed; the last is the result."""
        command = [self.claude, "-p", "--model", self.model, "--output-format", "stream-json", "--verbose",
                   "--setting-sources", "", "--strict-mcp-config", "--max-budget-usd", "%.2f" % max(budget, 0.01)]
        command += ["--resume" if self.started else "--session-id", self.session_id] + self.options()
        self.calls += 1
        try:
            done = subprocess.run(command, input=message.encode("utf-8"), stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, cwd=self.cwd, env=self.env, timeout=CALL_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            raise RoleFailed("no answer in %d seconds" % CALL_TIMEOUT_SECONDS)
        except OSError as error:
            raise RoleFailed("the claude command could not be run (%s)" % error)
        self.started = True
        objects = log.parse_lines(done.stdout.decode("utf-8", "replace"))
        result = next((item for item in reversed(objects) if item.get("type") == "result"), None)
        if result is None:
            raise RoleFailed("the claude command ended with %s and no result: %s"
                             % (done.returncode, done.stderr.decode("utf-8", "replace").strip()[-600:]))
        self.spent += cost_of(result, self.total)
        self.total = result.get("total_cost_usd") or self.total
        self.models.update(result.get("modelUsage") or {})
        if result.get("subtype") == "error_max_budget_usd":
            raise CeilingReached(objects)
        if result.get("is_error") or result.get("subtype") != "success":
            raise RoleFailed("%s: %s" % (result.get("subtype"), str(result.get("result") or "")[:600]))
        return objects


class Tutor(Session):
    """The model under test: tools, the plugin copy, and a note on where it is running."""

    def __init__(self, place, model, claude="claude", refuse_once=None):
        super().__init__(os.path.join(place["root"], "tutor"), model, claude, cwd=place["desk"], home=place["home"],
                         tmp=place["tmp"])
        self.plugin, self.note, self.extra = place["plugin"], place["note"], []
        # Only these may run without a person to ask: the plain engine line of this copy, and files
        # in the run's own folder. Anything else is refused, as it would be with nobody at the
        # keyboard; guard.py also refuses whatever names a place outside the run's folder.
        root = "/" + place["root"]
        allowed = ["Bash(python3 -B %s *)" % os.path.join(place["skill"], "scripts", log.ENGINE_FILE), "Read(%s/**)" % root, "Glob", "Grep", "Skill", "Task",
                   "Edit(%s/**)" % ("/" + place["tmp"]), "Edit(%s/**)" % ("/" + place["desk"])]
        self.extra = ["--plugin-dir", self.plugin, "--tools", TUTOR_TOOLS, "--permission-mode", "dontAsk",
                      "--add-dir", place["tmp"], "--append-system-prompt", self.note, "--allowedTools"] + allowed
        hook = '"%s" -B "%s" "%s" "%s" %s' % (sys.executable, os.path.join(HERE, "guard.py"), place["root"],
                                              os.path.join(place["root"], "tutor", "asked"), refuse_once or "")
        self.extra += ["--settings", json.dumps({"hooks": {"PreToolUse": [
            {"matcher": "Bash|Read|Write|Edit|Glob|Grep", "hooks": [{"type": "command", "command": hook}]}]}})]

    def options(self):
        return self.extra


class Learner(Session):
    """The model that plays the learner: no tools, and nothing but the brief and the tutor's messages."""

    def __init__(self, root, brief, model, claude="claude"):
        super().__init__(os.path.join(root, "learner"), model, claude)
        self.brief = brief

    def options(self):
        return ["--tools", "", "--disable-slash-commands", "--system-prompt", self.brief]

    def answer(self, message, budget):
        return (self.say(message, budget)[-1].get("result") or "").strip()


class Judge(Session):
    """The model that scores one transcript, once, in a fixed form."""

    def __init__(self, root, model, system, schema, claude="claude"):
        super().__init__(os.path.join(root, "judge"), model, claude)
        self.system, self.schema = system, schema

    def options(self):
        return ["--tools", "", "--disable-slash-commands", "--system-prompt", self.system,
                "--json-schema", json.dumps(self.schema)]

    def score(self, message, budget):
        result = next(item for item in reversed(self.say(message, budget)) if item.get("type") == "result")
        given = result.get("structured_output")
        if given is None:
            given = log._json_object(result.get("result"))
        if not isinstance(given, dict):
            raise RoleFailed("the judge's answer was not in the form asked for")
        return given


# --- the dry run --------------------------------------------------------------------------------

class CannedTutor(object):
    """Plays written turns: each step says something, writes a file or runs one engine command
    for real, and comes back as the objects the claude command would have printed."""

    def __init__(self, place, turns, plugin_name, skill):
        self.place, self.turns, self.number, self.spent, self.models = place, turns, 0, 0.0, set()
        self.plugin_name, self.skill = plugin_name, skill
        self.env = environment(place["home"], os.path.join(place["root"], "tutor", "config"), place["tmp"])
        self.words = {"{skill}": os.path.join(place["plugin"], "skills", skill), "{desk}": place["desk"],
                      "{tmp}": place["tmp"], "{home}": os.path.join(place["desk"], "Etta")}

    def _fill(self, text):
        for name, value in self.words.items():
            text = text.replace(name, value)
        return text

    def say(self, _message, _budget):
        if self.number >= len(self.turns):
            raise RoleFailed("the canned tutor has no turn %d" % (self.number + 1))
        steps, self.number = self.turns[self.number], self.number + 1
        out = [{"type": "system", "subtype": "init", "skills": ["%s:%s" % (self.plugin_name, self.skill)],
                "plugins": [{"name": self.plugin_name, "path": self.place["plugin"]}]}]
        said = ""
        for count, step in enumerate(steps):
            message, call = "m%d-%d" % (self.number, count), "c%d-%d" % (self.number, count)
            if "say" in step:
                said = self._fill(step["say"])
                out.append(_assistant(message, {"type": "text", "text": said}))
                continue
            if "write" in step:
                path = self._fill(step["write"])
                content = step["content"] if isinstance(step["content"], str) else json.dumps(step["content"])
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(content)
                tool, given, result, error = "Write", {"file_path": path, "content": content}, "written", False
            else:
                line = self._fill(step.get("bash") or
                                  "python3 -B {skill}/scripts/etta.py --home {home} " + step.get("engine", ""))
                done = subprocess.run(line, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      cwd=self.place["desk"], env=self.env, timeout=120)
                tool, given = "Bash", {"command": line}
                result, error = done.stdout.decode("utf-8", "replace"), done.returncode != 0
            out.append(_assistant(message, {"type": "tool_use", "id": call, "name": tool, "input": given}))
            out.append({"type": "user", "message": {"content": [
                {"type": "tool_result", "tool_use_id": call, "content": result, "is_error": error}]}})
        out.append({"type": "result", "subtype": "success", "result": said, "total_cost_usd": 0})
        return out


def other_models(models, asked):
    """The models used that are not the one asked for: a family name (opus) or an exact id."""
    asked = asked.lower().split("[")[0]
    if re.match(r"^[a-z]+$", asked):
        return sorted(name for name in models if asked not in name.lower())
    return sorted(name for name in models if not name.lower().startswith(asked)) if asked.startswith("claude-") else []


def _assistant(message, block):
    return {"type": "assistant", "message": {"id": message, "content": [block]}}


class CannedLearner(object):

    def __init__(self, answers):
        self.answers, self.spent, self.models = list(answers), 0.0, set()

    def answer(self, _message, _budget):
        return self.answers.pop(0) if self.answers else "[END]"


class CannedJudge(object):

    def __init__(self, given):
        self.given, self.spent, self.models = given, 0.0, set()

    def score(self, _message, _budget):
        return self.given
