"""One scenario's own folder, and everything that is recorded about it.

A Sandbox is a fresh temporary folder that holds all a scenario touches:

    <sandbox>/work/          where the engine is started, and where the tutor writes its files
    <sandbox>/userhome/      $HOME for the engine (it should stay empty)
    <sandbox>/tmp/           $TMPDIR for the engine (it should stay empty)
    <sandbox>/<any>/Etta     the learners' folders the scenario makes

`engine()` runs one command and records its arguments, exit code, output and error output.
After every command the whole sandbox is listed again: every folder, and every file with its
SHA-256, size and modification time. Only what changed since the listing before is written
down, so a step's "files" entry reads as "this command wrote these and removed those". A
file the engine wrote outside a learner's folder shows up like any other.

Three things keep a recording the same from run to run:

  - The sandbox's real path (a new temporary folder each time) is replaced by <SANDBOX>
    wherever it appears in arguments, output and file contents, and the engine's own folder
    by <SKILL>. Hashes and sizes are taken after that replacement.
  - The engine runs with the pins of ../pin/sitecustomize.py, a fixed time zone and a fixed
    hash seed, all set in its environment.
  - A file written during a command gets the command's --now as its modification time (the
    pin reports that time while the command runs, and `_stamp` sets it afterward). A time
    the engine set on purpose is left alone and recorded as it is.

What the scenario itself does between commands (writing a quiz file, damaging a state file)
is recorded too, as a "setup" step with a note and the files it changed.
"""

import base64
import binascii
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
import zipfile

# os.readlink has been in Python since long before 3.8. It is imported under a name of its
# own because the project's Python 3.8 rule flags every ".readlink" it sees, meaning the
# pathlib method, which needs 3.9.
from os import readlink as _read_link

from . import textdelta

HERE = os.path.dirname(os.path.abspath(__file__))
PIN_DIR = os.path.join(os.path.dirname(HERE), "pin")
ROOT_TOKEN = "<SANDBOX>"
ROOT_NAME_TOKEN = "<SANDBOX-NAME>"
SKILL_TOKEN = "<SKILL>"
TEXT_MAX_BYTES = 1024 * 1024        # the content of a text file up to this size is kept
COMMAND_TIMEOUT_SECONDS = 180
CLOCK_SLACK_NS = 100 * 1000 * 1000  # the same allowance as the pin's
QUIET_NS = 1000 * 1000 * 1000       # a file unchanged for this long when it was hashed is not hashed again
LIVE = "live"                       # the recorded time of a file that must keep the real clock's time


def _read(path):
    with open(path, "rb") as handle:
        return handle.read()


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch_ns(moment):
    return int(moment.timestamp()) * 10 ** 9


class Sandbox(object):

    def __init__(self, name, scripts, tz, salt="", python=None, parent=None, keep=False):
        self.name = name
        self.base_name = name.split("@")[0]     # the same scenario under a second time zone draws the same bytes
        self.scripts = os.path.abspath(scripts)
        self.tz = tz
        self.salt = salt
        self.python = python or "python3"
        self.keep = keep
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="etta-lock-", dir=parent))
        self.work = self.path("work")
        self.userhome = self.path("userhome")
        self.tmp = self.path("tmp")
        for folder in (self.work, self.userhome, self.tmp):
            os.makedirs(folder)
        self.steps = []             # what is recorded, in order
        self.commands = 0           # engine commands run so far
        self.listing = {}           # relative path -> entry, as of the last listing
        self.texts = {}             # relative path -> the lines of its text, as of the last listing
        self.live = set()           # relative paths whose time is the real clock's, never stamped
        self.copies = {}            # relative folder -> the engine's skill folder it is a copy of
        self._same = {}             # relative path -> (stat key, whether it is the same as in that folder)
        self._cache = {}            # relative path -> (stat key, hashed at, entry, lines)
        self._notes = []            # what the scenario did since the last listing
        self._changed = True        # the three folders above were just made
        self._stamp_ns = None
        self._last_listing_ns = time.time_ns()
        self._tokens = self._path_tokens()

    # --- paths ------------------------------------------------------------------------------

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def rel(self, path):
        return os.path.relpath(path, self.root).replace(os.sep, "/")

    def _path_tokens(self):
        """(real text, token) pairs, longest first: the sandbox, and the engine's own folder."""
        skill = os.path.dirname(self.scripts)
        pairs = {self.root: ROOT_TOKEN, skill: SKILL_TOKEN, os.path.realpath(skill): SKILL_TOKEN}
        ordered = sorted(pairs.items(), key=lambda item: (-len(item[0]), item[0]))
        ordered.append((os.path.basename(self.root), ROOT_NAME_TOKEN))
        return [(real.encode("utf-8"), token.encode("utf-8")) for real, token in ordered]

    def clean_bytes(self, data):
        for real, token in self._tokens:
            if real in data:
                data = data.replace(real, token)
        return data

    def clean(self, data):
        """Recorded form of some output: text with the real paths replaced, or, when it is not
        UTF-8 text, {"base64": ...}."""
        if isinstance(data, str):
            data = data.encode("utf-8", "surrogateescape")
        data = self.clean_bytes(data)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return {"base64": base64.b64encode(data).decode("ascii")}

    # --- what the scenario does itself ---------------------------------------------------------

    def touched(self, note, when=None):
        """The scenario changed files itself: `note` says what, for the recording. The files
        get the scenario's time `when` at the next listing."""
        self._notes.append(note)
        self._changed = True
        if when is not None:
            self._stamp_ns = epoch_ns(when)

    def note(self, entry):
        """Record something that is neither a command nor a change of files (a call to the
        simulated store, say)."""
        self._flush_setup()
        self.steps.append(entry)

    def _flush_setup(self, when_ns=None):
        if not self._changed:
            return
        stamp = when_ns if when_ns is not None else self._stamp_ns
        files = self._list_again(stamp, self._last_listing_ns - CLOCK_SLACK_NS)
        if self._notes or files["changed"] or files["removed"]:
            self.steps.append({"kind": "setup", "what": list(self._notes), "files": files})
        self._notes = []
        self._changed = False

    # --- running the engine --------------------------------------------------------------------

    def engine(self, argv, now, stdin=None, env=None, cwd=None, scripts=None, tz=None):
        """Run `python3 -B etta.py <argv>` at the scenario's time `now` and record it.
        Returns (exit code, standard output as text with its real paths)."""
        now_ns = epoch_ns(now)
        self._flush_setup(now_ns)
        self.commands += 1
        # The random bytes depend on the scenario and the command's number only. The hash seed
        # also takes the salt, so that a run with another salt shows whether anything the
        # engine prints or writes depends on the order of a set or a dictionary of strings.
        seed = hashlib.sha256(("%s|%d" % (self.base_name, self.commands)).encode("utf-8")).hexdigest()
        salted = hashlib.sha256(("%s|%d|%s" % (self.base_name, self.commands, self.salt)).encode("utf-8")).hexdigest()
        scripts = scripts or self.scripts
        child_env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": self.userhome, "TMPDIR": self.tmp, "TZ": tz or self.tz,
            "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
            "PYTHONHASHSEED": str(int(salted[:8], 16)),
            "PYTHONPATH": PIN_DIR,
            "ETTA_LOCK_SEED": seed, "ETTA_LOCK_NOW_NS": str(now_ns),
        }
        child_env.update(env or {})
        command = [self.python, "-B", os.path.join(scripts, "etta.py")] + [str(item) for item in argv]
        for rel in self.live:
            # A file that must look as if another program wrote it a few seconds ago.
            if os.path.lexists(self.path(rel)):
                recent = time.time_ns() - 5 * 10 ** 9
                os.utime(self.path(rel), ns=(recent, recent))
        began = time.time_ns()
        try:
            typed = stdin.encode("utf-8") if isinstance(stdin, str) else (stdin or b"")
            done = subprocess.run(command, input=typed, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, cwd=cwd or self.work, env=child_env,
                                  timeout=COMMAND_TIMEOUT_SECONDS)
            code, out, err = done.returncode, done.stdout, done.stderr
        except subprocess.TimeoutExpired as late:
            code, out, err = "timeout", late.stdout or b"", late.stderr or b""
        entry = {"kind": "command", "n": self.commands,
                 "argv": [self.clean(str(item)) for item in argv], "now": iso(now),
                 "exit": code, "stdout": self.clean(out), "stderr": self.clean(err)}
        if stdin is not None:
            entry["stdin"] = self.clean(stdin)
        if env:
            entry["env"] = dict((key, self.clean(value)) for key, value in sorted(env.items()))
        if cwd and os.path.abspath(cwd) != self.work:
            entry["cwd"] = self.clean(os.path.abspath(cwd))
        if scripts != self.scripts:
            entry["engine"] = self.clean(scripts)
        if tz and tz != self.tz:
            entry["tz"] = tz
        entry["files"] = self._list_again(now_ns, began - CLOCK_SLACK_NS)
        self.steps.append(entry)
        return code, out.decode("utf-8", "replace")

    # --- listing the sandbox -------------------------------------------------------------------

    def _list_again(self, stamp_ns, since_ns):
        """List the sandbox, stamp what was written since `since_ns` (real clock) with the
        scenario's time `stamp_ns`, and return what changed since the listing before:
        {"changed": {path: entry}, "removed": [path]}."""
        started = time.time_ns()
        current, lines_now = {}, {}
        for base, dirs, names in os.walk(self.root):
            dirs.sort()
            for name in list(dirs):
                full = os.path.join(base, name)
                if os.path.islink(full):
                    dirs.remove(name)
                    names.append(name)
                    continue
                self._stamp(full, stamp_ns, since_ns, started)
                if not self._as_in_the_engine(full, self.rel(full)):
                    current[self.rel(full) + "/"] = {}
            for name in sorted(names):
                full = os.path.join(base, name)
                rel = self.rel(full)
                if self._as_in_the_engine(full, rel):
                    continue
                entry, lines = self._file_entry(full, rel, stamp_ns, since_ns, started)
                current[rel] = entry
                if lines is not None:
                    lines_now[rel] = lines
        self._stamp(self.root, stamp_ns, since_ns, started)
        changed, removed = {}, sorted(rel for rel in self.listing if rel not in current)
        # Texts as they stood before this listing, by hash: a file that is now a copy of
        # what another file held (state.json.bak, a daily backup) is recorded as that copy.
        before = {}
        for rel in sorted(self.texts):
            before.setdefault(self.listing[rel]["sha256"], rel)
        for rel in sorted(current):
            entry = current[rel]
            if self.listing.get(rel) == entry:
                continue
            shown = dict(entry)
            if rel in lines_now:
                if entry["sha256"] in before:
                    shown["text"] = {"copy_of": before[entry["sha256"]]}
                elif rel in self.texts:
                    change = textdelta.delta(self.texts[rel], lines_now[rel])
                    if _json_size(change) < entry["size"]:
                        shown["text"] = {"delta": change}
                    else:
                        shown["text"] = {"new": lines_now[rel]}
                else:
                    shown["text"] = {"new": lines_now[rel]}
            changed[rel] = shown
        self.listing, self.texts = current, lines_now
        self._last_listing_ns = started
        return {"changed": changed, "removed": removed}

    def _stamp(self, full, stamp_ns, since_ns, until_ns):
        """Give a file or folder written since `since_ns` the scenario's time."""
        if stamp_ns is None:
            return
        try:
            info = os.lstat(full)
            if since_ns <= info.st_mtime_ns <= until_ns + CLOCK_SLACK_NS:
                os.utime(full, ns=(stamp_ns, stamp_ns), follow_symlinks=False)
        except OSError:
            pass

    def _file_entry(self, full, rel, stamp_ns, since_ns, started):
        """(the listing's entry for one file, its lines if its text is kept else None)."""
        info = os.lstat(full)
        if stat.S_ISLNK(info.st_mode):
            return {"link": self.clean(_read_link(full))}, None
        if not stat.S_ISREG(info.st_mode):
            return {"special": stat.S_IFMT(info.st_mode)}, None
        if rel not in self.live:
            self._stamp(full, stamp_ns, since_ns, started)
            info = os.lstat(full)
        key = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode)
        cached = self._cache.get(rel)
        if cached is not None and cached[0] == key and cached[1] - info.st_ctime_ns > QUIET_NS:
            return cached[2], cached[3]
        hashed_at = time.time_ns()
        with open(full, "rb") as handle:
            data = self.clean_bytes(handle.read())
        entry = {"sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
                 "mtime": LIVE if rel in self.live else info.st_mtime_ns}
        mode = stat.S_IMODE(info.st_mode)
        if mode != 0o644:
            entry["mode"] = "%04o" % mode
        lines = None
        if data[:2] == b"PK":
            members = _zip_members(data)
            if members is not None:
                entry["zip"] = members
        elif len(data) <= TEXT_MAX_BYTES and b"\x00" not in data:
            try:
                lines = data.decode("utf-8").split("\n")
            except UnicodeDecodeError:
                lines = None
        self._cache[rel] = (key, hashed_at, entry, lines)
        return entry, lines

    def _as_in_the_engine(self, full, rel):
        """Whether `rel` lies in a copy a scenario made of the engine's skill folder and is the
        same there as in the folder it was copied from. Such a file or folder is left out of
        the listing: it is the engine under test itself (its code and its data), not something
        the engine did. What differs from the original is listed like anything else: a file the
        scenario damaged, and anything the engine wrote into the copy."""
        for folder, source in self.copies.items():
            if rel != folder and not rel.startswith(folder + "/"):
                continue
            original = os.path.join(source, *rel[len(folder):].split("/"))
            if os.path.islink(full) or os.path.islink(original):
                return False
            if os.path.isdir(full):
                return os.path.isdir(original)
            if not os.path.isfile(full) or not os.path.isfile(original):
                return False
            info = os.lstat(full)
            key = (info.st_ino, info.st_size, info.st_mtime_ns)
            known = self._same.get(rel)
            if known is None or known[0] != key:
                same = info.st_size == os.path.getsize(original) and _read(full) == _read(original)
                known = self._same[rel] = (key, same)
            return known[1]
        return False

    # --- the end -------------------------------------------------------------------------------

    def finish(self):
        """The scenario's part of the recording; the sandbox is then removed."""
        self._flush_setup()
        whole = json.dumps(self.listing, sort_keys=True, separators=(",", ":"))
        out = {"tz": self.tz, "commands": self.commands, "steps": self.steps,
               "final_listing": {"files": len(self.listing),
                                 "sha256": hashlib.sha256(whole.encode("utf-8")).hexdigest()}}
        if not self.keep:
            shutil.rmtree(self.root, ignore_errors=True)
        return out


def _json_size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace"))


def _zip_members(data):
    """[[name, size, CRC, [year, month, day, hour, minute, second]], ...] of a zip file, so
    that a difference between two zips can be named; None when it cannot be read as a zip."""
    import io
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return [[info.filename, info.file_size, "%08x" % info.CRC, list(info.date_time)]
                    for info in archive.infolist()]
    except (zipfile.BadZipFile, OSError, ValueError, binascii.Error, RuntimeError):
        return None


def folder_fingerprint(folder):
    """{relative path: [size, modification time]} of every file under a folder, for noticing
    that something was written there."""
    seen = {}
    for base, dirs, names in os.walk(folder):
        dirs.sort()
        for name in sorted(names):
            full = os.path.join(base, name)
            try:
                info = os.lstat(full)
            except OSError:
                continue
            seen[os.path.relpath(full, folder).replace(os.sep, "/")] = [info.st_size, info.st_mtime_ns]
    return seen
