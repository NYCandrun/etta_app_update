#!/usr/bin/env python3
"""Put a build of the plugin into a checkout of the public repository, and check the copy.

    python3 -B tools/release.py PUBLIC_CHECKOUT

PUBLIC_CHECKOUT is the top folder of a git checkout of the public repository, the one
people install Etta from. This tool is the only way a build should get there. It does
these steps in order and stops at the first that fails; steps 1 to 5 write nothing in
the public checkout:

  1. Refuses unless this development repository has nothing uncommitted, so that a
     release is the build of exactly one commit.
  2. Refuses unless PUBLIC_CHECKOUT is the top folder of another git checkout, and its
     etta/ folder (if there is one) holds the plugin.
  3. Builds the three packages into a temporary folder with tools/package.py, which
     makes all its own checks, and refuses if a packaged file is not in git.
  4. Refuses when this version number is already published with other contents: when
     the public checkout's last commit, or its tag v<version>, carries the same version
     and any plugin file or package differs. Raise the version instead (SKILL_VERSION
     in ettalib/constants.py and "version" in etta/.claude-plugin/plugin.json). Refuses
     also when one of the public repository's own pages is missing from public/ here or
     holds a {{name}} this tool does not fill, and when an ignore rule the release brings
     (public/gitignore) matches a file of the release that the public repository does not
     hold yet, because "git add" would then leave that file out of the commit.
  5. Runs the whole test suite (tools/check.py) on this repository's engine, whatever
     the environment's ETTA_ settings say, and refuses on any failure.
  6. Empties PUBLIC_CHECKOUT/etta and writes every plugin file into it fresh, copies the
     three packages into PUBLIC_CHECKOUT/downloads and writes downloads/SHA256SUMS
     (`sha256sum -c SHA256SUMS` in that folder checks the packages). Writes the public
     repository's own pages from public/ here (PAGES below), with the version and the
     number of tests filled in.
  7. Reads everything back and compares it byte for byte: each package with the build,
     every file in etta/ with etta.plugin and with this repository's plugin folder, the
     skill package with etta/skills/etta-tutor, the checksums, and each page.
  8. Prints the git commands that commit and tag the release in both repositories. It
     runs none of them: nothing is committed, tagged or pushed by this tool.

The pages the public repository has of its own (its README.md, CLAUDE.md, index.md,
.gitignore and marketplace file) are kept in public/ in this repository, beside the tests,
and are never edited in the public checkout: this tool writes them there. Two
things in them are left for it to fill in: {{version}} becomes the version of the build
and {{tests}} the number of tests the suite just ran, rounded down to a hundred. The tool
also prints the version and the counts of this build (concepts, projects, prerequisite
links) and names each one the README.md it wrote does not say.

Standard library only (and git on the PATH); run as python3 -B.
"""

import argparse
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

sys.dont_write_bytecode = True

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.dirname(TOOLS_DIR)
PLUGIN_DIR = os.path.join(BASE_DIR, "etta")
CHECK = os.path.join(TOOLS_DIR, "check.py")

if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

import package  # noqa: E402  (tools/package.py, beside this file)

PLUGIN_FOLDER = "etta"              # in the public checkout
DOWNLOADS_FOLDER = "downloads"
SUMS_FILE = "SHA256SUMS"
MANIFEST = ".claude-plugin/plugin.json"
INDEX = package.SKILL_REL + "/data/curriculum/index.json"
PAGE = "README.md"                  # the public page whose version and counts are checked
PAGES_DIR = os.path.join(BASE_DIR, "public")
# The public repository's own pages: (the file in public/, its path in the public checkout).
# The ignore file is kept without its dot, so that it ignores nothing in this repository, and
# CLAUDE.md under another name, so that a Claude session working in this repository does not
# take the public repository's instructions ("act as the tutor") for its own.
IGNORE_FILE = ".gitignore"
PAGES = (("README.md", PAGE), ("CLAUDE-page.md", "CLAUDE.md"), ("index.md", "index.md"),
         ("gitignore", IGNORE_FILE), ("marketplace.json", ".claude-plugin/marketplace.json"))
FILLED = ("version", "tests")       # {{version}} and {{tests}}: what this tool fills in
TOTALS = re.compile(r"^\d+ files: .*?\. (\d+) tests")     # the last line tools/check.py prints
SHOWN = 8                           # how many differing files a refusal names


class Refused(Exception):
    """The release cannot go ahead. `problems` lists every reason found."""

    def __init__(self, problems):
        super().__init__("; ".join(problems))
        self.problems = list(problems)


# --- git -----------------------------------------------------------------------------------

def git(repo, *args, given=None):
    """Run git in a repository, with `given` (bytes) as its input when there is any.
    Returns (exit status, what it printed, as bytes)."""
    try:
        done = subprocess.run(["git", "-C", repo] + list(args), input=given,
                              stdin=None if given is not None else subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    except OSError as exc:
        raise Refused(["git cannot be run (%s)" % exc])
    return done.returncode, done.stdout


def top_folder(path):
    """The top folder of the git checkout that holds `path`, or None when there is none."""
    if not os.path.isdir(path):
        return None
    code, out = git(path, "rev-parse", "--show-toplevel")
    return os.path.realpath(out.decode("utf-8").strip()) if code == 0 else None


def development_commit(base_dir):
    """(top folder, commit id) of the development repository, which must have nothing
    uncommitted: no changed, staged or untracked file."""
    top = top_folder(base_dir)
    if top is None:
        raise Refused(["%s is not in a git checkout, so the build cannot be tied to a commit"
                       % base_dir])
    code, out = git(top, "status", "--porcelain")
    lines = out.decode("utf-8", "replace").splitlines()
    if code != 0 or lines:
        shown = ["    " + line for line in lines[:SHOWN]]
        if len(lines) > SHOWN:
            shown.append("    and %d more" % (len(lines) - SHOWN))
        raise Refused(["the development repository %s has uncommitted changes; commit them or "
                       "put them aside first, so that the release is the build of one commit:\n%s"
                       % (top, "\n".join(shown))])
    code, out = git(top, "rev-parse", "HEAD")
    if code != 0:
        raise Refused(["the development repository %s has no commit yet" % top])
    return top, out.decode("ascii").strip()


def check_public(public, dev_top):
    """The public checkout as a real path, after the checks that keep this tool from
    emptying some other folder called etta, or writing a page through a link."""
    real = os.path.realpath(public)
    top = top_folder(real)
    if top is None or top != real:
        raise Refused(["%s is not the top folder of a git checkout; give the path of a checkout "
                       "of the public repository" % public])
    if top == dev_top:
        raise Refused(["%s is this development repository; give the path of a checkout of the "
                       "public repository" % public])
    problems = []
    pages = {name for _here, there in PAGES for name in (there, os.path.dirname(there)) if name}
    for name in [PLUGIN_FOLDER, DOWNLOADS_FOLDER] + sorted(pages):
        if os.path.islink(os.path.join(real, *name.split("/"))):
            problems.append("%s in the public checkout is a symbolic link" % name)
    plugin = os.path.join(real, PLUGIN_FOLDER)
    if os.path.lexists(plugin) and not os.path.isfile(os.path.join(plugin, *MANIFEST.split("/"))):
        problems.append("%s exists but does not hold the Etta plugin (no %s in it); it will not "
                        "be emptied" % (plugin, MANIFEST))
    if problems:
        raise Refused(problems)
    return real


def tracked_files(dev_top, plugin_dir):
    """Paths relative to the plugin folder of the files git holds under it."""
    code, out = git(dev_top, "ls-files", "-z", "--", plugin_dir)
    if code != 0:
        raise Refused(["git cannot list the files of %s" % plugin_dir])
    names = [name for name in out.decode("utf-8").split("\0") if name]
    return {os.path.relpath(os.path.join(dev_top, name), os.path.realpath(plugin_dir))
            .replace(os.sep, "/") for name in names}


# --- what a build holds ----------------------------------------------------------------------

def members(archive_path):
    """{name: (bytes, permission bits)} of an archive package.py wrote."""
    with zipfile.ZipFile(archive_path) as archive:
        return {info.filename: (archive.read(info), stat.S_IMODE(info.external_attr >> 16))
                for info in archive.infolist()}


def read(path):
    with open(path, "rb") as handle:
        return handle.read()


def version_of(manifest_bytes):
    """The "version" of a plugin.json, or None when it cannot be read."""
    try:
        manifest = json.loads(manifest_bytes.decode("utf-8"))
    except ValueError:
        return None
    return manifest.get("version") if isinstance(manifest, dict) else None


def published_differences(public, ref, build_dir):
    """What differs between a published commit and the build: [] when nothing does.
    Compares the plugin's files and the three packages."""
    wanted = {PLUGIN_FOLDER + "/" + name: data
              for name, (data, _mode) in members(os.path.join(build_dir, package.PLUGIN_FILE)).items()}
    for name in package.OUTPUTS:
        wanted[DOWNLOADS_FOLDER + "/" + name] = read(os.path.join(build_dir, name))
    code, out = git(public, "ls-tree", "-r", "-z", "--name-only", ref, "--", PLUGIN_FOLDER,
                    *[DOWNLOADS_FOLDER + "/" + name for name in package.OUTPUTS])
    if code != 0:
        raise Refused(["git cannot list the files of %s in %s" % (ref, public)])
    have = {name for name in out.decode("utf-8").split("\0") if name}
    found = []
    for name in sorted(have | set(wanted)):
        if name not in wanted:
            found.append("%s is published but is not in this build" % name)
        elif name not in have:
            found.append("%s is in this build but was not published" % name)
        else:
            code, data = git(public, "cat-file", "blob", "%s:%s" % (ref, name))
            if code != 0 or data != wanted[name]:
                found.append("%s differs" % name)
    return found


def check_version_is_free(public, version, build_dir):
    """Refuse a version number that is already published with other contents. Returns
    True when it is already published with exactly these contents."""
    refs = []
    code, out = git(public, "cat-file", "blob", "HEAD:%s/%s" % (PLUGIN_FOLDER, MANIFEST))
    if code == 0 and version_of(out) == version:
        refs.append(("HEAD", "the last commit of the public checkout"))
    tag = "v%s" % version
    if git(public, "rev-parse", "--verify", "--quiet", "refs/tags/%s^{commit}" % tag)[0] == 0:
        refs.append(("refs/tags/" + tag, "the tag %s of the public checkout" % tag))
    for ref, words in refs:
        found = published_differences(public, ref, build_dir)
        if found:
            shown = ["    " + line for line in found[:SHOWN]]
            if len(found) > SHOWN:
                shown.append("    and %d more" % (len(found) - SHOWN))
            raise Refused(["version %s is already published (%s) with other contents, and one "
                           "version number never names two builds. Raise the version "
                           "(SKILL_VERSION in ettalib/constants.py and \"version\" in "
                           "etta/%s, to the same value), commit and run this again:\n%s"
                           % (version, words, MANIFEST, "\n".join(shown))])
    return any(ref == "HEAD" for ref, _words in refs)


def check_git_will_take(public, build_dir, rules):
    """Refuse when an ignore rule the release brings (`rules`, the bytes of the .gitignore
    it will write) matches a file of the release that is not yet in the public repository:
    the file would be written and read back, and then left out by "git add", so the
    published folder would differ from the packages. A file the public repository already
    holds is committed whatever the rules say. The rules are tried in an empty repository
    made for the question, so nothing is written in the public checkout."""
    names = [PLUGIN_FOLDER + "/" + name
             for name in members(os.path.join(build_dir, package.PLUGIN_FILE))]
    names += [DOWNLOADS_FOLDER + "/" + name for name in list(package.OUTPUTS) + [SUMS_FILE]]
    names += [there for _here, there in PAGES]
    code, out = git(public, "ls-files", "-z")
    if code != 0:
        raise Refused(["git cannot list the files of %s" % public])
    names = sorted(set(names) - {name for name in out.decode("utf-8").split("\0") if name})
    if not names:
        return
    trial = tempfile.mkdtemp(prefix="etta-release-rules-")
    try:
        if git(trial, "init", "-q")[0] != 0:
            raise Refused(["git cannot make a repository to try the ignore rules in"])
        with open(os.path.join(trial, IGNORE_FILE), "wb") as handle:
            handle.write(rules)
        code, out = git(trial, "check-ignore", "-z", "--stdin",
                        given="\0".join(names).encode("utf-8") + b"\0")
    finally:
        shutil.rmtree(trial, ignore_errors=True)
    if code == 1:                       # git's answer for "none of them is ignored"
        return
    if code != 0:
        raise Refused(["git cannot say which files the ignore rules match"])
    ignored = [name for name in out.decode("utf-8").split("\0") if name]
    shown = ["    " + name for name in ignored[:SHOWN]]
    if len(ignored) > SHOWN:
        shown.append("    and %d more" % (len(ignored) - SHOWN))
    source = os.path.join(PAGES_DIR, [here for here, there in PAGES if there == IGNORE_FILE][0])
    raise Refused(["the ignore rules this release writes to the public checkout (%s, written "
                   "there as %s) match files of the release, so \"git add\" would leave them out "
                   "and the published plugin folder would not match the packages. Add an "
                   "exception line for each (a line that starts with \"!\"), commit it and run "
                   "this again:\n%s" % (source, IGNORE_FILE, "\n".join(shown))])


def to_commit(public):
    """True when git sees anything of the release still to be committed in the public
    checkout (a changed, removed or new file under etta/ or downloads/, or a page)."""
    code, out = git(public, "status", "--porcelain", "--", PLUGIN_FOLDER, DOWNLOADS_FOLDER,
                    *[there for _here, there in PAGES])
    return code != 0 or bool(out.strip())


# --- the public repository's own pages --------------------------------------------------------

def page_sources(pages_dir=None):
    """{path in the public checkout: bytes} of the pages as they are kept in public/, before
    anything is filled in. Refuses when one is missing or holds a {{name}} this tool does
    not fill."""
    pages_dir = pages_dir or PAGES_DIR
    found, problems = {}, []
    for here, there in PAGES:
        path = os.path.join(pages_dir, here)
        if not os.path.isfile(path):
            problems.append("%s is missing: it is the public repository's %s" % (path, there))
            continue
        found[there] = read(path)
        for name in sorted(set(re.findall(r"\{\{([^{}]*)\}\}", found[there].decode("utf-8")))):
            if name not in FILLED:
                problems.append("%s holds {{%s}}, which this tool does not fill in (it fills %s)"
                                % (path, name, " and ".join("{{%s}}" % known for known in FILLED)))
    if problems:
        raise Refused(problems)
    return found


def tests_as_written(count):
    """How a page states the number of tests: rounded down to a hundred, with a comma, so
    that the page says "about 3,200 tests". A count under a hundred is given as it is."""
    return "{:,}".format(count - count % 100 if count >= 100 else count)


def filled(sources, version, tests):
    """The pages with {{version}} and {{tests}} filled in."""
    values = {"version": version, "tests": tests_as_written(tests)}
    pages = {}
    for there, data in sources.items():
        text = data.decode("utf-8")
        for name in FILLED:
            text = text.replace("{{%s}}" % name, values[name])
        pages[there] = text.encode("utf-8")
    return pages


def write_pages(public, pages):
    for there in sorted(pages):
        path = os.path.join(public, *there.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(pages[there])


def page_differences(public, pages):
    """Read the pages back: every one that is not, byte for byte, what was to be written."""
    found = []
    for there in sorted(pages):
        path = os.path.join(public, *there.split("/"))
        if os.path.islink(path) or not os.path.isfile(path):
            found.append("%s is missing or is not a plain file" % there)
        elif read(path) != pages[there]:
            found.append("%s differs from the page in %s" % (there, PAGES_DIR))
    return found


# --- what the public pages should say ---------------------------------------------------------

def page_facts(held, version):
    """What the public README.md quotes of a build, as [(what it is, how it is written)]:
    the version and the counts of concepts, projects and prerequisite links."""
    index = json.loads(held[INDEX][0].decode("utf-8"))
    concepts = index["concepts"]
    links = sum(len(row.get("pre") or []) for row in concepts.values())
    return [("the version", version),
            ("concepts", "{:,}".format(len(concepts))),
            ("projects", "{:,}".format(len(index["projects"]))),
            ("prerequisite links", "{:,}".format(links))]


def missing_from_page(page, facts):
    """The facts the public README.md (`page`, its bytes as written) does not say anywhere,
    as the same pairs. A number counts as said with or without its comma, and not when it
    is part of a longer one."""
    text = page.decode("utf-8", "replace")
    missing = []
    for what, written in facts:
        forms = {written, written.replace(",", "")}
        if not any(re.search(r"(?<![\d.,])%s(?!,?\d)" % re.escape(form), text) for form in forms):
            missing.append((what, written))
    return missing


# --- writing, and reading back ----------------------------------------------------------------

def write_public(public, build_dir):
    """Empty the public plugin folder and write every file fresh; copy the packages; write
    the checksums. A file written fresh always has a new time, so git looks at its bytes."""
    plugin = os.path.join(public, PLUGIN_FOLDER)
    if os.path.isdir(plugin):
        shutil.rmtree(plugin)
    held = members(os.path.join(build_dir, package.PLUGIN_FILE))
    for name in sorted(held):
        data, mode = held[name]
        path = os.path.join(plugin, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(data)
        os.chmod(path, mode)
    downloads = os.path.join(public, DOWNLOADS_FOLDER)
    os.makedirs(downloads, exist_ok=True)
    sums = []
    for name in sorted(package.OUTPUTS):
        data = read(os.path.join(build_dir, name))
        with open(os.path.join(downloads, name), "wb") as handle:
            handle.write(data)
        sums.append("%s  %s\n" % (hashlib.sha256(data).hexdigest(), name))
    with open(os.path.join(downloads, SUMS_FILE), "w", encoding="ascii", newline="\n") as handle:
        handle.write("".join(sums))
    return len(held)


def files_under(root):
    """{path relative to root: absolute path} of every file under root, links included."""
    found = {}
    for folder, _dirs, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            found[os.path.relpath(path, root).replace(os.sep, "/")] = path
    return found


def differences(public, build_dir, plugin_dir):
    """Read the public checkout back and compare it, byte for byte, with the build and
    with the development repository's plugin folder. Returns every difference found."""
    found = []
    downloads = os.path.join(public, DOWNLOADS_FOLDER)
    sums = []
    for name in sorted(package.OUTPUTS):
        path = os.path.join(downloads, name)
        if not os.path.isfile(path):
            found.append("%s/%s is missing" % (DOWNLOADS_FOLDER, name))
            continue
        data = read(path)
        if data != read(os.path.join(build_dir, name)):
            found.append("%s/%s differs from the build" % (DOWNLOADS_FOLDER, name))
        sums.append("%s  %s\n" % (hashlib.sha256(data).hexdigest(), name))
    sums_path = os.path.join(downloads, SUMS_FILE)
    if not os.path.isfile(sums_path) or read(sums_path) != "".join(sums).encode("ascii"):
        found.append("%s/%s does not give the checksums of the packages beside it"
                     % (DOWNLOADS_FOLDER, SUMS_FILE))

    # The packages in downloads/ were just compared with the build's, so what the build's
    # packages hold is what the published ones hold.
    plugin = os.path.join(public, PLUGIN_FOLDER)
    on_disk = files_under(plugin)
    held = members(os.path.join(build_dir, package.PLUGIN_FILE))
    if read(os.path.join(build_dir, package.PLUGIN_ZIP)) != read(os.path.join(build_dir, package.PLUGIN_FILE)):
        found.append("%s differs from %s in the build" % (package.PLUGIN_ZIP, package.PLUGIN_FILE))
    source = dict(package.collect(plugin_dir, build_dir))
    for name in sorted(set(on_disk) | set(held) | set(source)):
        shown = PLUGIN_FOLDER + "/" + name
        if name not in on_disk:
            found.append("%s is missing" % shown)
            continue
        if os.path.islink(on_disk[name]) or not os.path.isfile(on_disk[name]):
            found.append("%s is not a plain file" % shown)
            continue
        data = read(on_disk[name])
        if name not in held:
            found.append("%s is not in %s" % (shown, package.PLUGIN_FILE))
        else:
            if data != held[name][0]:
                found.append("%s differs from %s" % (shown, package.PLUGIN_FILE))
            if stat.S_IMODE(os.stat(on_disk[name]).st_mode) & 0o111 != held[name][1] & 0o111:
                found.append("%s has the wrong permissions (%s says %o)"
                             % (shown, package.PLUGIN_FILE, held[name][1]))
        if name not in source:
            found.append("%s is not in the development repository's plugin folder" % shown)
        elif data != read(source[name]):
            found.append("%s differs from the development repository" % shown)
    prefix = package.SKILL_NAME + "/"
    skill = members(os.path.join(build_dir, package.SKILL_FILE))
    in_plugin = {prefix + name[len(package.SKILL_REL) + 1:]: path for name, path in on_disk.items()
                 if name.startswith(package.SKILL_REL + "/")}
    for name in sorted(set(skill) | set(in_plugin)):
        if name not in skill or name not in in_plugin or skill[name][0] != read(in_plugin[name]):
            found.append("%s in %s does not match %s/%s/%s" % (name, package.SKILL_FILE, PLUGIN_FOLDER,
                                                             package.SKILL_REL, name[len(prefix):]))
    return found


# --- the release -------------------------------------------------------------------------------

def run_suite():
    """Run every test (tools/check.py); its report goes to the screen line by line. Returns
    (exit status, how many tests ran, read from the report's line of totals). The tests
    can be pointed at another copy of the engine by a setting (ETTA_SKILL_DIR and the
    like, tests/_paths.py), so every Etta setting but the validator's is left out of
    their environment: what is tested is what is released."""
    env = {name: value for name, value in os.environ.items()
           if not name.startswith("ETTA_") or name == "ETTA_SKILL_VALIDATOR"}
    sys.stdout.flush()
    running = subprocess.Popen([sys.executable, "-B", CHECK], env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT)
    tests = None
    for raw in running.stdout:
        line = raw.decode("utf-8", "replace")
        sys.stdout.write(line)
        sys.stdout.flush()
        totals = TOTALS.match(line)
        if totals:
            tests = int(totals.group(1))
    return running.wait(), tests


def release(public, say=print):
    dev_top, commit = development_commit(BASE_DIR)
    public = check_public(public, dev_top)
    build_dir = tempfile.mkdtemp(prefix="etta-release-")
    try:
        try:
            package.build(PLUGIN_DIR, build_dir, say=say)
        except package.Refused as exc:
            raise Refused(["the build was refused: " + problem for problem in exc.problems])
        held = members(os.path.join(build_dir, package.PLUGIN_FILE))
        untracked = sorted(set(held) - tracked_files(dev_top, PLUGIN_DIR))
        if untracked:
            raise Refused(["the build holds files that are not in git: %s" % ", ".join(untracked)])
        version = version_of(held[MANIFEST][0])
        if not isinstance(version, str) or not version:
            raise Refused(["etta/%s gives no version" % MANIFEST])
        published = check_version_is_free(public, version, build_dir)
        sources = page_sources()
        check_git_will_take(public, build_dir, sources[IGNORE_FILE])
        facts = page_facts(held, version)

        say("tests: running the whole suite (tools/check.py)")
        code, tests = run_suite()
        if code != 0:
            raise Refused(["the tests did not all pass; nothing was written to %s" % public])
        if tests is None:
            raise Refused(["the test run did not print its line of totals, so the number of tests "
                           "the pages state is not known; nothing was written to %s" % public])
        if development_commit(BASE_DIR) != (dev_top, commit):
            raise Refused(["the development repository changed while the tests ran"])

        pages = filled(sources, version, tests)
        count = write_public(public, build_dir)
        write_pages(public, pages)
        found = differences(public, build_dir, PLUGIN_DIR) + page_differences(public, pages)
        if found:
            raise Refused(["the copy in %s does not match the build; do not commit it:\n%s"
                           % (public, "\n".join("    " + line for line in found))])
    finally:
        shutil.rmtree(build_dir, ignore_errors=True)

    say("")
    say("Release %s, built from development commit %s." % (version, commit[:12]))
    say("  %s: %d plugin files, written fresh" % (os.path.join(public, PLUGIN_FOLDER), count))
    say("  %s: %s, %s" % (os.path.join(public, DOWNLOADS_FOLDER), ", ".join(sorted(package.OUTPUTS)),
                          SUMS_FILE))
    say("  %s: %s, written from %s with version %s and about %s tests filled in"
        % (public, ", ".join(there for _here, there in PAGES), PAGES_DIR, version,
           tests_as_written(tests)))
    say("Everything was read back and matches the build and this repository, byte for byte.")
    say("")
    say("Nothing was committed, tagged or pushed. The commands, for you to run:")
    say("")
    there, here, tag = shlex.quote(public), shlex.quote(dev_top), "v%s" % version
    if published and not to_commit(public):
        say("  (Version %s is already published with the same contents, so there is nothing new "
            "to commit in the public checkout.)" % version)
    else:
        if published:
            say("  (Version %s is already published with the same plugin files and packages; "
                "the commit holds only what git shows as new or changed.)" % version)
        say("  git -C %s add -A etta downloads %s"
            % (there, " ".join(shlex.quote(page) for _here, page in PAGES)))
        say("  git -C %s commit -m %s" % (there, shlex.quote(
            "Version %s (development commit %s)" % (version, commit[:12]))))
    say("  git -C %s tag %s" % (there, tag))
    say("  git -C %s tag %s %s" % (here, tag, commit))
    say("")
    say("This build is %s, %s %s, %s %s and %s %s; %d tests ran."
        % ("version " + facts[0][1], facts[1][1], facts[1][0], facts[2][1], facts[2][0],
           facts[3][1], facts[3][0], tests))
    for what, written in missing_from_page(pages[PAGE], facts):
        say("  Note: %s does not say %s (%s). Correct public/%s in this repository, commit "
            "and run this again." % (PAGE, written, what, PAGE))
    say("Afterward push both repositories with their tags.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("public", metavar="PUBLIC_CHECKOUT",
                        help="the top folder of a git checkout of the public repository")
    args = parser.parse_args(argv)
    try:
        return release(args.public, say=lambda line: print(line, flush=True))
    except Refused as exc:
        print("Refusing to release:", file=sys.stderr)
        for problem in exc.problems:
            print("  - " + problem, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
