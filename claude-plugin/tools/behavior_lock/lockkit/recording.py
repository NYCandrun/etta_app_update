"""The recording: how it is written to a file, and how two recordings are compared.

A recording is one JSON object, written with one scenario on a line so that the file can be
searched with ordinary tools:

    {"format": 1,
     "header": {...},                 what was pinned, masked and replaced; compared
     "information": {...},            the machine, the engine's folder; shown, never compared
     "scenarios": {
      "<name>": {"tz": ..., "commands": n, "steps": [...], "final_listing": {...}},
      ...}}

A step is one of:

    {"kind": "command", "n": 12, "argv": [...], "now": "...", "exit": 0,
     "stdout": "...", "stderr": "", "files": {"changed": {path: entry}, "removed": [path]}}
    {"kind": "setup", "what": ["the tutor wrote work/f012.json"], "files": {...}}
    {"kind": "store", ...}            one call the tutor made to the simulated store
    {"kind": "surprise", ...}         the scenario expected another outcome than it got
    {"kind": "aborted", ...}          the scenario could not go on

A file's entry is {"sha256", "size", "mtime"} with "mode" when it is not 0644, "zip" (its
members) for a zip file, and "text" for a text file: {"new": [lines]}, {"delta": [...]} against
the same path's text one listing earlier (see textdelta), or {"copy_of": path} when the text
is exactly what another file held one listing earlier. A folder's entry is {}.

`compare` needs the two files to be equal in everything except "information". When they are
not, it finds for each scenario the first step that differs and shows that difference in a
form a person can read: the reply as indented JSON, a changed file as a line by line
difference.
"""

import difflib
import json

from . import textdelta

FORMAT = 1
SHOWN_LINES = 80            # of one difference
SHOWN_WIDTH = 600           # characters of one line of a difference


def dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write(path, header, information, scenarios):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write('{"format":%d,\n"header":%s,\n"information":%s,\n"scenarios":{\n'
                     % (FORMAT, dumps(header), dumps(information)))
        names = sorted(scenarios)
        for index, name in enumerate(names):
            handle.write("%s:%s%s\n" % (dumps(name), dumps(scenarios[name]), "," if index + 1 < len(names) else ""))
        handle.write("}}\n")


def read(path):
    with open(path, encoding="utf-8") as handle:
        found = json.load(handle)
    if not isinstance(found, dict) or found.get("format") != FORMAT or "scenarios" not in found:
        raise ValueError("%s is not a recording this version of the behavior lock wrote" % path)
    return found


def totals(recording):
    scenarios = recording["scenarios"]
    return len(scenarios), sum(item.get("commands", 0) for item in scenarios.values())


# --- comparing ------------------------------------------------------------------------------------

def compare(before, after):
    """(identical, lines to print). `before` and `after` are recordings as `read` returns them."""
    lines = []
    if before["header"] != after["header"]:
        lines.append("The two recordings were not made the same way (their headers differ):")
        lines.extend(_indent(_diff_values(before["header"], after["header"])))
        lines.append("")
    old, new = before["scenarios"], after["scenarios"]
    for name in sorted(set(old) - set(new)):
        lines.append("scenario %s: only in the first recording" % name)
    for name in sorted(set(new) - set(old)):
        lines.append("scenario %s: only in the second recording" % name)
    differing = 0
    for name in sorted(set(old) & set(new)):
        if old[name] == new[name]:
            continue
        differing += 1
        lines.append("=" * 100)
        lines.append("scenario %s" % name)
        lines.extend(_scenario_difference(old[name], new[name]))
        lines.append("")
    if not lines:
        return True, ["identical: %d scenarios, %d commands" % totals(before)]
    n_old, c_old = totals(before)
    n_new, c_new = totals(after)
    summary = ["DIFFERENT: %d of %d scenarios differ (first recording: %d scenarios, %d commands; second: %d scenarios, "
               "%d commands)" % (differing, len(set(old) | set(new)), n_old, c_old, n_new, c_new)]
    if before.get("information") != after.get("information"):
        summary.append("Note: the recordings were made in different surroundings (not compared, for information):")
        summary.extend(_indent(_diff_values(before.get("information"), after.get("information"))))
    return False, lines + summary


def _scenario_difference(old, new):
    out = []
    if old.get("tz") != new.get("tz"):
        out.append("  time zone: %r against %r" % (old.get("tz"), new.get("tz")))
    a, b = old["steps"], new["steps"]
    first = next((index for index in range(min(len(a), len(b))) if a[index] != b[index]), None)
    if first is None and len(a) != len(b):
        first = min(len(a), len(b))
        longer, which = (a, "first") if len(a) > len(b) else (b, "second")
        out.append("  the %s recording goes on after step %d of %d, with: %s"
                   % (which, first, len(longer), describe_step(longer[first])))
        return out
    if first is None:
        out.append("  every step is the same; the final listing of files differs: %s against %s"
                   % (dumps(old.get("final_listing")), dumps(new.get("final_listing"))))
        return out
    later = sum(1 for index in range(first + 1, min(len(a), len(b))) if a[index] != b[index])
    out.append("  first difference at step %d of %d (%d later steps differ too%s)"
               % (first + 1, len(a), later, "" if len(a) == len(b) else "; the number of steps differs: %d against %d"
                  % (len(a), len(b))))
    before_it = [describe_step(step) for step in a[max(0, first - 3):first] if step.get("kind") == "command"]
    for text in before_it:
        out.append("    earlier, the same in both: %s" % text)
    out.extend(_step_difference(a, b, first))
    return out


def describe_step(step):
    kind = step.get("kind")
    if kind == "command":
        return "command %d at %s: etta.py %s" % (step["n"], step["now"], " ".join(_shown_arg(arg) for arg in step["argv"]))
    if kind == "setup":
        return "set-up by the scenario: %s" % "; ".join(step.get("what") or ["(files changed)"])
    return "%s: %s" % (kind, _clip(dumps(dict((key, value) for key, value in step.items() if key != "kind"))))


def _shown_arg(arg):
    if isinstance(arg, dict):
        return "<bytes>"
    return arg if arg and all(ch.isalnum() or ch in "-_./:<>=@+," for ch in arg) else repr(arg)


def _step_difference(a, b, index):
    old, new = a[index], b[index]
    out = []
    if old.get("kind") != new.get("kind") or old.get("kind") not in ("command", "setup"):
        out.append("  first : %s" % describe_step(old))
        out.append("  second: %s" % describe_step(new))
        return out
    if old["kind"] == "command" and (old["argv"] != new["argv"] or old["now"] != new["now"]):
        out.append("  the scenario ran another command (an earlier reply led it another way):")
        out.append("  first : %s" % describe_step(old))
        out.append("  second: %s" % describe_step(new))
        return out
    out.append("  %s" % describe_step(old))
    for key in sorted(set(old) | set(new)):
        if key in ("files", "kind") or old.get(key) == new.get(key):
            continue
        if key in ("stdout", "stderr"):
            out.append("  %s differs:" % ("the reply (standard output)" if key == "stdout" else "the error output"))
            out.extend(_indent(_diff_output(old.get(key), new.get(key))))
        else:
            out.append("  %s: %s against %s" % (key, _clip(dumps(old.get(key))), _clip(dumps(new.get(key)))))
    if old.get("files") != new.get("files"):
        out.extend(_files_difference(a, b, index))
    return out


def _files_difference(a, b, index):
    old, new = a[index]["files"], b[index]["files"]
    out = []
    if old["removed"] != new["removed"]:
        out.append("  files removed: %s against %s" % (dumps(old["removed"]), dumps(new["removed"])))
    paths = sorted(set(old["changed"]) | set(new["changed"]))
    for path in paths:
        mine, theirs = old["changed"].get(path), new["changed"].get(path)
        if mine == theirs:
            continue
        if mine is None or theirs is None:
            which = "second" if mine is None else "first"
            entry = theirs if mine is None else mine
            out.append("  %s: written or changed only in the %s recording (%s)"
                       % (path, which, _entry_summary(entry)))
            if path.endswith("/"):
                continue
            text = text_at(b if mine is None else a, index, path)
            if text is not None:
                out.extend(_indent(_clip_lines(["  | " + line for line in text[:20]])))
            continue
        out.append("  %s differs: %s against %s" % (path, _entry_summary(mine), _entry_summary(theirs)))
        if mine.get("zip") != theirs.get("zip"):
            out.extend(_indent(_diff_lines([dumps(item) for item in mine.get("zip") or []],
                                           [dumps(item) for item in theirs.get("zip") or []])))
        first, second = text_at(a, index, path), text_at(b, index, path)
        if first is not None and second is not None and first != second:
            out.extend(_indent(_diff_lines(_pretty_lines(first), _pretty_lines(second))))
    return out


def _entry_summary(entry):
    if not entry:
        return "a folder"
    if "link" in entry:
        return "a link to %s" % entry["link"]
    parts = ["%s bytes" % entry.get("size"), "sha256 %s" % str(entry.get("sha256"))[:12], "time %s" % entry.get("mtime")]
    if "mode" in entry:
        parts.append("mode %s" % entry["mode"])
    return ", ".join(parts)


def text_at(steps, index, path):
    """The lines of the text file `path` as it stood after step `index`, or None when its
    text was not kept."""
    texts = {}                  # path -> lines, for every path followed so far
    for step in steps[:index + 1]:
        files = step.get("files")
        if not files:
            continue
        before = dict(texts)
        for gone in files["removed"]:
            texts.pop(gone, None)
        for name, entry in files["changed"].items():
            text = entry.get("text")
            if text is None:
                texts.pop(name, None)
            elif "new" in text:
                texts[name] = text["new"]
            elif "copy_of" in text:
                texts[name] = before.get(text["copy_of"])
            else:
                texts[name] = textdelta.apply(before.get(name) or [], text["delta"])
    return texts.get(path)


def _pretty_lines(lines):
    """A file that is one JSON object on one line, spread over lines so that a difference in
    it can be read; any other text as it is."""
    text = "\n".join(lines)
    stripped = text.strip()
    if stripped[:1] in "{[" and len(lines) <= 2:
        try:
            return json.dumps(json.loads(stripped), ensure_ascii=False, indent=1).split("\n")
        except ValueError:
            pass
    return lines


def _diff_output(old, new):
    if isinstance(old, dict) or isinstance(new, dict):
        return ["first : %s" % _clip(dumps(old)), "second: %s" % _clip(dumps(new))]
    a, b = _pretty_lines(old.split("\n")), _pretty_lines(new.split("\n"))
    if a == b:      # the same JSON value, written differently (spacing, escapes, a final newline)
        return ["the same JSON value, written differently:", "first : %s" % _clip(repr(old)), "second: %s" % _clip(repr(new))]
    return _diff_lines(a, b)


def _diff_values(old, new):
    return _diff_lines(json.dumps(old, ensure_ascii=False, indent=1, sort_keys=True).split("\n"),
                       json.dumps(new, ensure_ascii=False, indent=1, sort_keys=True).split("\n"))


def _diff_lines(a, b):
    """A unified difference, `-` for the first recording and `+` for the second."""
    found = [line.rstrip("\n") for line in difflib.unified_diff(a, b, "first", "second", n=2, lineterm="")][2:]
    return _clip_lines(found)


def _clip_lines(lines):
    shown = [_clip(line) for line in lines[:SHOWN_LINES]]
    if len(lines) > SHOWN_LINES:
        shown.append("... and %d more lines" % (len(lines) - SHOWN_LINES))
    return shown


def _clip(text):
    return text if len(text) <= SHOWN_WIDTH else "%s ... (%d characters)" % (text[:SHOWN_WIDTH], len(text))


def _indent(lines):
    return ["      " + line for line in lines]
