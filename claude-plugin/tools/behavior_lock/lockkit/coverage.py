"""Which commands, options and error codes a recording reaches.

The list of what there is to reach is taken from the engine itself, so it cannot go stale:
the commands and options from the argument parser that etta.py builds (read in a separate
Python process), the error codes from every "E_..." written in the engine's source.
What was reached is read from the recording: the arguments of every command, and the
"code" of every refusal printed.
"""

import json
import os
import re
import subprocess
import sys

WALK_PARSER = r"""
import argparse, json, sys
sys.path.insert(0, sys.argv[1])
import etta
def walk(parser, path, out):
    options, positionals, groups = {}, [], None
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            groups = action
        elif isinstance(action, argparse._HelpAction):
            continue
        elif action.option_strings:
            options[action.option_strings[-1]] = sorted(str(c) for c in action.choices) if action.choices else None
        else:
            positionals.append(action.dest)
    if groups is None:
        out[" ".join(path)] = {"options": options, "positionals": positionals}
    else:
        for name, sub in groups.choices.items():
            walk(sub, path + [name], out)
out = {}
walk(etta.build_parser(), [], out)
json.dump(out, sys.stdout)
"""

# Values that are not choices of the argument parser but that the engine tells apart.
VALUE_SETS = {
    ("brief", "--for"): ["lesson", "quiz", "review", "retry", "explain", "testout", "check"],
    ("set", "key"): ["daily_goal_minutes", "new_concepts_per_session", "days_per_week", "quiz_style", "math_style",
                     "route", "tz", "utc_offset_minutes", "name", "goal", "target"],
}

# Why a code is not reached, for the codes the scenarios leave out on purpose.
NOT_REACHED = {
    "E_INTERNAL": "An internal error is a bug in the engine, not a behavior; its reply names the source file and "
                  "line, which any change to the code moves. No scenario looks for one.",
    "E_BAD_KIND": "The command line allows only the known kinds, so a wrong kind is refused there first (E_USAGE, "
                  "which the scenarios reach). This code is a second check behind that one.",
    "E_BAD_EXPORT": "A last check that an export just built would import again. The scenarios export folders that "
                    "are damaged, not whole and full of files in the way; none of them made the engine build an "
                    "export it would itself refuse.",
    "E_SYNC_UNKNOWN_OUTCOME": "Raised inside the engine when a save is planned while an earlier save's outcome is "
                              "unknown. The command then reads the record's head to settle it, so the code never "
                              "reaches a reply. The scenarios play that case (a lost reply, then more commands).",
    "E_SYNC_LOAD_UNFINISHED": "Needs a load of the record that stopped while its files were being moved into the "
                              "folder, which takes a command killed at one exact moment. Every command finishes "
                              "such a load before anything else.",
    "E_SYNC_KEPT_CHANGING": "Needs the documents a load reads to disagree with the record's head three rounds "
                            "running. A save writes new documents and leaves the old ones in place for a while, so "
                            "a load during which another device saves before every read (which the scenarios play) "
                            "still ends well.",
    "E_SYNC_TOO_LARGE": "Raised inside the engine and turned into a step before it reaches a reply: a document left "
                        "out of a listing is read on its own, and a head too large for a device's calls becomes a "
                        "plain message. The scenarios play both cases.",
}


def parser_tree(engine):
    """{command path: {"options": {option: choices or None}, "positionals": [...]}} from the
    engine's own parser, or None when it cannot be read."""
    try:
        done = subprocess.run([sys.executable, "-B", "-c", WALK_PARSER, engine], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=120)
        return json.loads(done.stdout.decode("utf-8"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def source_codes(engine):
    """{error code: how many places in the source name it}."""
    found = {}
    paths = [os.path.join(engine, "etta.py")]
    library = os.path.join(engine, "ettalib")
    if os.path.isdir(library):
        paths += [os.path.join(library, name) for name in sorted(os.listdir(library)) if name.endswith(".py")]
    for path in paths:
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        except OSError:
            continue
        for code in re.findall(r"[\"'](E_[A-Z][A-Z_]+)[\"']", text):
            found[code] = found.get(code, 0) + 1
    return found


def reached(recording, tree):
    """What the recording's commands used: ({command path: count}, {(path, option): count},
    {(path, option or positional, value): count}, {error code: count}, {error code: [scenarios]})."""
    commands, options, values, codes, where = {}, {}, {}, {}, {}
    paths = sorted(tree, key=lambda path: -len(path.split())) if tree else []
    for name, scenario in recording["scenarios"].items():
        for step in scenario["steps"]:
            if step.get("kind") != "command":
                continue
            argv = [arg for arg in step["argv"] if isinstance(arg, str)]
            words = _without_shared(argv)
            path = next((path for path in paths if words[:len(path.split())] == path.split()), None)
            if path is not None:
                commands[path] = commands.get(path, 0) + 1
                known = tree[path]["options"]
                rest = words[len(path.split()):]
                positional_index = 0
                index = 0
                while index < len(rest):
                    word = rest[index]
                    option = word.split("=", 1)[0]
                    if option in known:
                        options[(path, option)] = options.get((path, option), 0) + 1
                        value = word.split("=", 1)[1] if "=" in word else (rest[index + 1] if index + 1 < len(rest) else None)
                        if known[option] is not None or (path, option) in VALUE_SETS:
                            values[(path, option, value)] = values.get((path, option, value), 0) + 1
                        index += 1 if "=" in word or _is_switch(tree, path, option) else 2
                        continue
                    if positional_index < len(tree[path]["positionals"]):
                        dest = tree[path]["positionals"][positional_index]
                        if (path, dest) in VALUE_SETS:
                            values[(path, dest, word)] = values.get((path, dest, word), 0) + 1
                        positional_index += 1
                    index += 1
            out = step.get("stdout")
            if step.get("exit") in (1, 2) and isinstance(out, str):
                try:
                    code = json.loads(out).get("code")
                except (ValueError, AttributeError):
                    code = None
                if code:
                    codes[code] = codes.get(code, 0) + 1
                    where.setdefault(code, set()).add(name)
    return commands, options, values, codes, where


SWITCHES = {}


def _is_switch(tree, path, option):
    """True for an option that takes no value. The parser walk does not say, so it is learned
    once from the engine's help text conventions: a switch is an option whose choices are
    None and that is listed here."""
    return option in ("--tomorrow", "--preference", "--testout", "--clear", "--blank-rest", "--all", "--apply",
                      "--start", "--lost", "--check", "--closing", "--new")


def _without_shared(argv):
    out, index = [], 0
    while index < len(argv):
        if argv[index] in ("--home", "--now") and index + 1 < len(argv):
            index += 2
            continue
        if argv[index].startswith("--home=") or argv[index].startswith("--now="):
            index += 1
            continue
        out.append(argv[index])
        index += 1
    return out


def report(recording, engine):
    """The coverage of a recording, as Markdown."""
    tree = parser_tree(engine) if engine else None
    codes_in_source = source_codes(engine) if engine else {}
    commands, options, values, codes, where = reached(recording, tree)
    scenarios = recording["scenarios"]
    total = sum(item["commands"] for item in scenarios.values())
    lines = ["Coverage of the recording: %d scenarios, %d commands.\n" % (len(scenarios), total)]
    if tree is None:
        lines.append("(The engine's argument parser could not be read from %s, so only error codes are listed.)\n" % engine)
    else:
        lines += ["| Command | Times run | Options used (times) | Options never used |", "|---|---|---|---|"]
        for path in sorted(tree):
            used, unused = [], []
            for option in sorted(tree[path]["options"]):
                if option in ("--home", "--now"):
                    continue
                count = options.get((path, option), 0)
                choices = tree[path]["options"][option] or VALUE_SETS.get((path, option))
                text = "`%s` (%d)" % (option, count)
                if choices and count:
                    seen = [choice for choice in choices if values.get((path, option, choice))]
                    missing = [choice for choice in choices if choice not in seen]
                    text += " with %s" % ", ".join(seen)
                    if missing:
                        text += "; never with %s" % ", ".join(missing)
                (used if count else unused).append(text if count else "`%s`" % option)
            for dest in tree[path]["positionals"]:
                choices = VALUE_SETS.get((path, dest))
                if choices:
                    seen = [choice for choice in choices if values.get((path, dest, choice))]
                    missing = [choice for choice in choices if choice not in seen]
                    used.append("%s: %s%s" % (dest, ", ".join(seen), "; never %s" % ", ".join(missing) if missing else ""))
            lines.append("| `%s` | %d | %s | %s |" % (path, commands.get(path, 0), "; ".join(used) or "(none)",
                                                    "; ".join(unused) or "(none)"))
        shared = sum(1 for item in scenarios.values() for step in item["steps"]
                     if step.get("kind") == "command" and "--home" not in step["argv"])
        lines.append("")
        lines.append("`--home` and `--now` are given on nearly every command (before the command, and in some scenarios "
                     "after it); %d commands run without `--home`." % shared)
        never = [path for path in sorted(tree) if not commands.get(path)]
        lines.append("Commands never run: %s." % (", ".join("`%s`" % path for path in never) or "none"))
    lines.append("")
    every = sorted(set(codes_in_source) | set(codes))
    lines += ["| Error code | Places in the source | Times reached | Scenarios | Note |", "|---|---|---|---|---|"]
    for code in every:
        count = codes.get(code, 0)
        note = "" if count else NOT_REACHED.get(code, "NOT REACHED")
        lines.append("| `%s` | %d | %d | %d | %s |" % (code, codes_in_source.get(code, 0), count,
                                                     len(where.get(code, ())), note))
    reached_codes = [code for code in every if codes.get(code)]
    lines.append("")
    lines.append("Error codes reached: %d of %d." % (len(reached_codes), len(every)))
    return "\n".join(lines) + "\n"
