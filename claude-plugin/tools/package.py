#!/usr/bin/env python3
"""Build the files a learner or an organization installs Etta from.

    python3 -B tools/package.py [--out DIR] [--plugin-dir DIR] [--validator PATH|none]

Writes, into --out (default: dist/ beside tools/):

    etta.plugin        the plugin: a zip whose root holds the plugin folder's contents
                       (.claude-plugin/plugin.json, commands/, agents/, skills/, README.md)
    etta-plugin.zip    the same bytes under a .zip name, for upload forms that want one
    etta-tutor.skill   the skill alone: a zip whose root is the etta-tutor folder, the
                       layout skill-creator's package_skill.py produces
    .gitignore         ignores everything in the folder but itself

The same input always gives the same bytes: entries sorted by path, one fixed
timestamp, fixed permissions (644, and 755 for scripts/etta.py), fixed compression.
__pycache__, node_modules, *.pyc, *.pyo and .DS_Store are left out (and evals/ at the
skill root, as package_skill.py does). Only files under the plugin folder go in.

Nothing is written unless every check passes; the build then exits 1 and says why:
  - the plugin has a top-level bin/ (Cowork refuses such a plugin);
  - .claude-plugin/plugin.json is missing, is not JSON or has no "name";
  - SKILL.md fails the skill validator: a built-in check always runs, and skill-creator's
    quick_validate.py runs after it when --validator or $ETTA_SKILL_VALIDATOR names its
    path. With neither, or with --validator none, the built-in check runs alone and the
    build says so;
  - the front matter of SKILL.md, a command or an agent is not plain YAML a strict parser
    reads (an unquoted value holding ": " or " #", or starting with a YAML indicator):
    Claude Code tolerates it, but a stricter host may drop the description or the file;
  - development files would be included (a tests/, tools/, docs/ or dist/ folder, a
    test_*.py file, a symbolic link, or an output folder inside the plugin);
  - the curriculum data is missing or differs from a fresh build of tools/curriculum_src
    (tools/build_curriculum.py, run into a temporary folder; the shipped data is never
    rebuilt here).

Standard library only; run as python3 -B.
"""

import argparse
import fnmatch
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(TOOLS_DIR)
DEFAULT_PLUGIN_DIR = os.path.join(BASE_DIR, "etta")
DEFAULT_OUT = os.path.join(BASE_DIR, "dist")
BUILD_TOOL = os.path.join(TOOLS_DIR, "build_curriculum.py")
CURRICULUM_SRC = os.path.join(TOOLS_DIR, "curriculum_src")

SKILL_NAME = "etta-tutor"
SKILL_REL = "skills/" + SKILL_NAME                   # inside the plugin
ENGINE_REL = "scripts/etta.py"                       # inside the skill
PLUGIN_FILE = "etta.plugin"
PLUGIN_ZIP = "etta-plugin.zip"
SKILL_FILE = SKILL_NAME + ".skill"
OUTPUTS = (PLUGIN_FILE, PLUGIN_ZIP, SKILL_FILE)
GITIGNORE = "*\n!.gitignore\n"

ZIP_TIME = (2026, 1, 1, 0, 0, 0)
FILE_MODE = 0o644
EXEC_MODE = 0o755
COMPRESS_LEVEL = 9

EXCLUDE_DIRS = {"__pycache__", "node_modules"}
EXCLUDE_FILES = {".DS_Store"}
EXCLUDE_GLOBS = ("*.pyc", "*.pyo")
SKILL_ROOT_EXCLUDE_DIRS = {"evals"}                  # as package_skill.py
DEV_DIRS = {"tests", "tools", "docs", "dist"}        # never shipped, at any depth
DEV_FILE_GLOBS = ("test_*.py",)
REQUIRED = (".claude-plugin/plugin.json", "README.md", SKILL_REL + "/SKILL.md",
            SKILL_REL + "/" + ENGINE_REL, SKILL_REL + "/data/placement.json",
            SKILL_REL + "/data/curriculum/index.json")
REQUIRED_DIRS = ("commands", "agents", SKILL_REL + "/references", SKILL_REL + "/scripts/ettalib")

# The rules skill-creator's quick_validate.py applies (one SKILL.md in the skill, and the
# front matter below), plus two from the platform notes
# (docs/design/research/slice_cowork-platform.md): the name equals the folder's name and
# contains neither "anthropic" nor "claude".
ALLOWED_KEYS = {"name", "description", "license", "allowed-tools", "metadata", "compatibility"}
NAME_MAX, DESCRIPTION_MAX, COMPATIBILITY_MAX = 64, 1024, 500


class Refused(Exception):
    """The build cannot go ahead. `problems` lists every reason found."""

    def __init__(self, problems):
        super().__init__("; ".join(problems))
        self.problems = list(problems)


# --- what goes in ------------------------------------------------------------------------

def excluded(rel):
    """Left out of every package (build leftovers), given a path relative to the plugin."""
    parts = rel.split("/")
    if any(part in EXCLUDE_DIRS for part in parts[:-1]):
        return True
    skill_parts = SKILL_REL.split("/")
    if parts[:len(skill_parts)] == skill_parts and len(parts) > len(skill_parts) + 1 \
            and parts[len(skill_parts)] in SKILL_ROOT_EXCLUDE_DIRS:
        return True
    name = parts[-1]
    return name in EXCLUDE_FILES or any(fnmatch.fnmatch(name, pat) for pat in EXCLUDE_GLOBS)


def collect(plugin_dir, out_dir):
    """[(path relative to the plugin, absolute path)] sorted by path, after the layout checks."""
    problems = []
    plugin_dir = os.path.realpath(plugin_dir)
    if not os.path.isdir(plugin_dir):
        raise Refused(["the plugin folder %s does not exist" % plugin_dir])
    out_real = os.path.realpath(out_dir)
    if out_real == plugin_dir or out_real.startswith(plugin_dir + os.sep):
        problems.append("the output folder %s is inside the plugin folder; it would package itself"
                        % out_dir)
    if os.path.isdir(os.path.join(plugin_dir, "bin")):
        problems.append("the plugin has a top-level bin/ folder, and Cowork refuses a plugin with "
                        "one; remove %s" % os.path.join(plugin_dir, "bin"))
    files = []
    for folder, dirs, names in os.walk(plugin_dir):
        rel_folder = os.path.relpath(folder, plugin_dir).replace(os.sep, "/")
        rel_folder = "" if rel_folder == "." else rel_folder + "/"
        for name in sorted(dirs):
            rel = rel_folder + name
            if os.path.islink(os.path.join(folder, name)):
                problems.append("%s is a symbolic link; packages hold plain files only" % rel)
            elif name in DEV_DIRS:
                problems.append("%s/ is a development folder (tests, tools, docs or dist) and "
                                "would be included; it belongs outside the plugin folder" % rel)
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS
                         and not os.path.islink(os.path.join(folder, d)))
        for name in sorted(names):
            path = os.path.join(folder, name)
            rel = rel_folder + name
            if excluded(rel):
                continue
            if os.path.islink(path) or not os.path.isfile(path):
                problems.append("%s is not a plain file (a link or a device); packages hold plain "
                                "files only" % rel)
                continue
            if any(fnmatch.fnmatch(name, pat) for pat in DEV_FILE_GLOBS):
                problems.append("%s is a test file and would be included; tests live in "
                                "claude-plugin/tests" % rel)
                continue
            real = os.path.realpath(path)
            if not real.startswith(plugin_dir + os.sep):
                problems.append("%s resolves outside the plugin folder" % rel)
                continue
            files.append((rel, path))
    names = {rel for rel, _ in files}
    for rel in REQUIRED:
        if rel not in names:
            problems.append("%s is missing from the plugin" % rel)
    for rel in REQUIRED_DIRS:
        if not any(name.startswith(rel + "/") for name in names):
            problems.append("%s/ is missing or empty" % rel)
    if problems:
        raise Refused(problems)
    return sorted(files)


def check_manifest(plugin_dir):
    path = os.path.join(plugin_dir, ".claude-plugin", "plugin.json")
    try:
        with open(path, "rb") as handle:
            manifest = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise Refused(["%s cannot be read as JSON (%s)" % (path, exc)])
    name = manifest.get("name") if isinstance(manifest, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise Refused(['%s has no "name"; the plugin cannot be installed without one' % path])
    engine = engine_version(plugin_dir)
    if engine is not None and manifest.get("version") != engine:
        raise Refused(['%s says version %r but the engine says %r (SKILL_VERSION in ettalib/constants.py); '
                       'the two must be the same, so that a record names the build that wrote it'
                       % (path, manifest.get("version"), engine)])
    return manifest


def engine_version(plugin_dir):
    """The engine's own version (SKILL_VERSION in ettalib/constants.py), or None when the
    file is not there to read (the layout check reports a missing engine itself)."""
    path = os.path.join(plugin_dir, *(SKILL_REL + "/scripts/ettalib/constants.py").split("/"))
    try:
        with open(path, encoding="utf-8") as handle:
            found = re.search(r'^SKILL_VERSION = "([^"]+)"$', handle.read(), re.MULTILINE)
    except OSError:
        return None
    return found.group(1) if found else None


# --- the skill validator -------------------------------------------------------------------

def frontmatter(text):
    """Top-level keys of a SKILL.md frontmatter as {key: text}, or None if there is none."""
    match = re.match(r"^---\n(.*?)\n---", text, re.DOTALL)
    if not match:
        return None
    fields, key = {}, None
    for line in match.group(1).split("\n"):
        top = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if top:
            key = top.group(1)
            fields[key] = top.group(2).strip()
        elif key is not None and line.strip():
            fields[key] = (fields[key] + " " + line.strip()).strip()
        elif line.strip():
            return None
    for key, value in fields.items():
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            fields[key] = value[1:-1]
    return fields


FRONTMATTER_FILES = (SKILL_REL + "/SKILL.md", "commands/*.md", "agents/*.md")
YAML_INDICATORS = "[]{}&*!|>%@`,#?:-'\""     # a plain YAML scalar may not start with these


def frontmatter_problems(plugin_dir):
    """Front-matter lines a strict YAML parser would refuse or misread ([] when all are plain).

    Every line between the --- markers must be `key: value`, where the value is either
    quoted (matching quotes at both ends) or a plain scalar: not starting with an
    indicator character, and holding no ": " or " #" and no ":" at its end. That is the
    subset Etta's files need; it is checked here because PyYAML is not standard library.
    """
    problems = []
    for pattern in FRONTMATTER_FILES:
        for path in sorted(glob.glob(os.path.join(plugin_dir, *pattern.split("/")))):
            rel = os.path.relpath(path, plugin_dir).replace(os.sep, "/")
            try:
                with open(path, "rb") as handle:
                    text = handle.read().decode("utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                problems.append("%s cannot be read (%s)" % (rel, exc))
                continue
            match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
            if not match:
                problems.append("%s has no front matter between --- lines at the top" % rel)
                continue
            for line in match.group(1).split("\n"):
                field = re.match(r"^([A-Za-z0-9_-]+): (.+)$", line)
                if not field:
                    problems.append("%s front matter line %r is not `key: value` on one line" % (rel, line))
                    continue
                key, value = field.group(1), field.group(2).strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                    continue
                if value[0] in YAML_INDICATORS or ": " in value or " #" in value or value.endswith(":"):
                    problems.append("%s front matter %s is not plain YAML (it starts with an indicator "
                                    "or holds ': ' or ' #'); reword it or quote the value" % (rel, key))
    return problems


def extra_skill_files(skill_dir):
    """Every SKILL.md the skill package would hold besides the one at its root, as sorted
    paths relative to the skill. An upload is refused for a skill with more than one."""
    extra = []
    for folder, dirs, names in os.walk(skill_dir):
        at_root = os.path.samefile(folder, skill_dir)
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS
                         and not (at_root and d in SKILL_ROOT_EXCLUDE_DIRS))
        if "SKILL.md" in names and not at_root:
            extra.append(os.path.relpath(os.path.join(folder, "SKILL.md"), skill_dir)
                         .replace(os.sep, "/"))
    return sorted(extra)


def builtin_validate(skill_dir):
    """Problems with SKILL.md under the validator's rules ([] when it passes)."""
    path = os.path.join(skill_dir, "SKILL.md")
    try:
        with open(path, "rb") as handle:
            text = handle.read().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return ["SKILL.md cannot be read (%s)" % exc]
    fields = frontmatter(text)
    if fields is None:
        return ["SKILL.md has no frontmatter between --- lines at the top"]
    problems = []
    extra = sorted(set(fields) - ALLOWED_KEYS)
    if extra:
        problems.append("SKILL.md frontmatter has key(s) the validator refuses: %s" % ", ".join(extra))
    name, description = fields.get("name", ""), fields.get("description", "")
    folder = os.path.basename(os.path.normpath(skill_dir))
    if not name:
        problems.append("SKILL.md frontmatter has no name")
    elif not re.match(r"^[a-z0-9]+(-[a-z0-9]+)*$", name) or len(name) > NAME_MAX:
        problems.append("the skill name %r must be kebab-case, at most %d characters" % (name, NAME_MAX))
    elif name != folder:
        problems.append("the skill name %r must equal its folder's name %r" % (name, folder))
    elif "anthropic" in name or "claude" in name:
        problems.append("the skill name %r must not contain anthropic or claude" % name)
    if not description:
        problems.append("SKILL.md frontmatter has no description")
    elif "<" in description or ">" in description or len(description) > DESCRIPTION_MAX:
        problems.append("the description must have no angle brackets and at most %d characters"
                        % DESCRIPTION_MAX)
    if len(fields.get("compatibility", "")) > COMPATIBILITY_MAX:
        problems.append("compatibility must be at most %d characters" % COMPATIBILITY_MAX)
    extra = extra_skill_files(skill_dir)
    if extra:
        problems.append("a skill must hold exactly one SKILL.md, at its root, or an upload is "
                        "refused; rename or remove %s" % ", ".join(extra))
    return problems


def validate_skill(skill_dir, validator, by_option=True):
    """Run the built-in check, then the outside validator when one is named (`validator`
    is its path, "none", or None when nothing was named; `by_option` is False when the
    environment named it). Returns a line for the report; raises Refused on failure."""
    problems = builtin_validate(skill_dir)
    if problems:
        raise Refused(["SKILL.md fails validation: " + p for p in problems])
    if validator is None:
        return ("built-in check only; no outside validator was named (--validator PATH or "
                "ETTA_SKILL_VALIDATOR), so quick_validate.py was not run")
    if validator == "none":
        return ("built-in check only (%s); quick_validate.py was not run"
                % ("--validator none" if by_option else "ETTA_SKILL_VALIDATOR is none"))
    if not os.path.isfile(validator):
        raise Refused(["the skill validator %s was not found; pass --validator PATH to "
                       "skill-creator's scripts/quick_validate.py (or set ETTA_SKILL_VALIDATOR), or "
                       "--validator none to rely on the built-in check alone" % validator])
    done = subprocess.run([sys.executable, "-B", validator, skill_dir],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    said = done.stdout.decode("utf-8", "replace").strip()
    if done.returncode != 0:
        raise Refused(["SKILL.md fails %s: %s" % (os.path.basename(validator), said or "no output")])
    return "%s: %s" % (os.path.basename(validator), said)


# --- the curriculum is the build of its source ----------------------------------------------

def check_curriculum(skill_dir):
    """(number of data files, the build's notes) when the shipped data is a fresh build."""
    data = os.path.join(skill_dir, "data")
    shipped_dir = os.path.join(data, "curriculum")
    if not os.path.isdir(shipped_dir) or not os.path.isfile(os.path.join(data, "placement.json")):
        raise Refused(["the curriculum data (%s) is missing; run python3 -B tools/build_curriculum.py"
                       % data])
    scratch = tempfile.mkdtemp(prefix="etta-package-")
    try:
        fresh_dir = os.path.join(scratch, "curriculum")
        env = dict(os.environ, ETTA_SKILL_DIR=skill_dir, PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run([sys.executable, "-B", BUILD_TOOL, "--src", CURRICULUM_SRC,
                               "--out", fresh_dir], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, env=env, timeout=300)
        if done.returncode != 0:
            raise Refused(["tools/build_curriculum.py cannot build tools/curriculum_src: "
                           + done.stdout.decode("utf-8", "replace").strip()])
        stale = []
        fresh = sorted(os.listdir(fresh_dir))
        shipped = sorted(name for name in os.listdir(shipped_dir) if not excluded(name))
        for name in sorted(set(fresh) | set(shipped)):
            if name not in shipped:
                stale.append("data/curriculum/%s is missing" % name)
            elif name not in fresh:
                stale.append("data/curriculum/%s is not produced by the build" % name)
            elif not same_bytes(os.path.join(fresh_dir, name), os.path.join(shipped_dir, name)):
                stale.append("data/curriculum/%s differs from a fresh build" % name)
        if not same_bytes(os.path.join(scratch, "placement.json"), os.path.join(data, "placement.json")):
            stale.append("data/placement.json differs from a fresh build")
        if stale:
            raise Refused(["the curriculum data is out of date with tools/curriculum_src (%s); run "
                           "python3 -B tools/build_curriculum.py and the tests" % "; ".join(stale)])
        said = done.stdout.decode("utf-8", "replace").splitlines()
        return len(fresh), [line[len("note: "):] for line in said if line.startswith("note: ")]
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def same_bytes(a, b):
    with open(a, "rb") as one, open(b, "rb") as two:
        return one.read() == two.read()


# --- writing ---------------------------------------------------------------------------------

def write_zip(path, entries):
    """entries: [(name in the archive, source file, mode)], written in the order given."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, source, mode in entries:
            info = zipfile.ZipInfo(name, date_time=ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3                              # Unix, so the mode is read
            info.external_attr = (0o100000 | mode) << 16
            with open(source, "rb") as handle:
                archive.writestr(info, handle.read(), compress_type=zipfile.ZIP_DEFLATED,
                                 compresslevel=COMPRESS_LEVEL)


def mode_for(rel_in_skill):
    return EXEC_MODE if rel_in_skill == ENGINE_REL else FILE_MODE


def build(plugin_dir=DEFAULT_PLUGIN_DIR, out_dir=DEFAULT_OUT, validator=None, say=print):
    """Check, then write the packages. Returns {file name: (size, entries, sha256)}."""
    plugin_dir = os.path.abspath(plugin_dir)
    out_dir = os.path.abspath(out_dir)
    by_option = bool(validator)
    validator = validator or os.environ.get("ETTA_SKILL_VALIDATOR") or None
    problems = []                    # the layout checks all run, so one build names every problem
    try:
        manifest = check_manifest(plugin_dir)
    except Refused as exc:
        problems.extend(exc.problems)
    try:
        files = collect(plugin_dir, out_dir)
    except Refused as exc:
        problems.extend(exc.problems)
    problems.extend(frontmatter_problems(plugin_dir))
    if problems:
        raise Refused(problems)
    skill_dir = os.path.join(plugin_dir, *SKILL_REL.split("/"))
    say("plugin %s %s" % (manifest["name"], manifest.get("version", "(no version)")))
    say("validator: " + validate_skill(skill_dir, validator, by_option))
    count, notes = check_curriculum(skill_dir)
    say("curriculum: %d data files match a fresh build of tools/curriculum_src" % count)
    for note in notes:
        say("curriculum note: " + note)

    plugin_entries, skill_entries = [], []
    prefix = SKILL_REL + "/"
    for rel, path in files:
        in_skill = rel[len(prefix):] if rel.startswith(prefix) else None
        plugin_entries.append((rel, path, mode_for(in_skill)))
        if in_skill is not None:
            skill_entries.append((SKILL_NAME + "/" + in_skill, path, mode_for(in_skill)))
    skill_entries.sort()

    os.makedirs(out_dir, exist_ok=True)
    report = {}
    temps = []
    try:
        for name, entries in ((PLUGIN_FILE, plugin_entries), (SKILL_FILE, skill_entries)):
            temp = os.path.join(out_dir, "." + name + ".tmp")
            temps.append(temp)
            write_zip(temp, entries)
        temp_zip = os.path.join(out_dir, "." + PLUGIN_ZIP + ".tmp")
        temps.append(temp_zip)
        shutil.copyfile(temps[0], temp_zip)
        for temp, name in zip(temps, (PLUGIN_FILE, SKILL_FILE, PLUGIN_ZIP)):
            os.replace(temp, os.path.join(out_dir, name))
    finally:
        for temp in temps:
            if os.path.exists(temp):
                os.remove(temp)
    with open(os.path.join(out_dir, ".gitignore"), "w") as handle:
        handle.write(GITIGNORE)
    for name in OUTPUTS:
        path = os.path.join(out_dir, name)
        with open(path, "rb") as handle:
            digest = hashlib.sha256(handle.read()).hexdigest()
        with zipfile.ZipFile(path) as archive:
            count = len(archive.infolist())
        report[name] = (os.path.getsize(path), count, digest)
        say("%10d bytes  %4d entries  %s  sha256 %s" % (report[name][0], count, path, digest[:16]))
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", default=DEFAULT_OUT, help="where the packages go (default: %(default)s)")
    parser.add_argument("--plugin-dir", default=DEFAULT_PLUGIN_DIR,
                        help="the plugin folder to package (default: %(default)s)")
    parser.add_argument("--validator", default=None,
                        help="the path of skill-creator's quick_validate.py, to run it after "
                             "the built-in check, or 'none' for the built-in check alone "
                             "(default: $ETTA_SKILL_VALIDATOR, else the built-in check alone)")
    args = parser.parse_args(argv)
    try:
        build(args.plugin_dir, args.out, args.validator)
    except Refused as exc:
        print("Refusing to build; nothing was written:", file=sys.stderr)
        for problem in exc.problems:
            print("  - " + problem, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
