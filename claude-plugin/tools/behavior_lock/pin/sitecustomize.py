"""Pins for the behavior lock, loaded by Python itself before the engine starts.

The behavior lock (behavior_lock.py, one folder up) runs the engine exactly as a tutor does,
`python3 -B etta.py ...`, and puts this folder on PYTHONPATH. Python imports a module called
sitecustomize at start-up, so this file runs first, in the engine's own process, without one
line of the engine being changed.

It does nothing at all unless the environment variable ETTA_LOCK_SEED is set. When it is set,
it pins the three things the engine takes from the operating system that differ from one run
to the next and that nothing else can fix from outside:

  1. Random bytes (os.urandom, and with it random.SystemRandom). The engine uses them for the
     ids of the shared record (device, slot, part and plan ids), for the token in its lock
     file and for the names of its temporary files. Here they come from a fixed stream made
     from the seed, so the same command in the same scenario always draws the same bytes.
     The stream depends on the order of the draws: an engine that draws in another order
     gets other ids, and the recordings differ.

  2. The process id (os.getpid), which the engine writes into its lock file and into the
     names of its temporary files. Here it is always 4242.

  3. The modification time of files written during this command. The engine packs the
     modification time of the learner's files into the shared record and into exports, and
     a file the command itself has just written carries the machine's real clock. Here every
     file time that lies between the start of this process and the present moment is reported
     as the scenario's own time (ETTA_LOCK_NOW_NS, the same instant as --now). When the
     command has ended, the behavior lock sets that same time on the files themselves, so
     later commands read the same value from the disk. A time the engine sets on purpose
     (it restores the recorded time of every file it loads) lies years away from the real
     clock, and is left exactly as it is.

Nothing else is touched. The real clock is NOT pinned (time.time, datetime.now): the engine
is given its time with --now on every command, so an engine that read the real clock instead
would give a different recording on every run, and the lock would catch it.

After the pins are in place this folder is taken off the module path again, and the
sitecustomize module that would have loaded without the lock, if the machine has one, is
loaded as usual, so the engine runs in the Python it would normally run in.
"""

import os
import sys

_SEED = os.environ.get("ETTA_LOCK_SEED")
_HERE = os.path.dirname(os.path.abspath(__file__))
PINNED_PID = 4242
# The real clock of a file system can lag a little behind the clock a program reads, so a
# file written just after this process began can carry a time just before it began.
CLOCK_SLACK_NS = 100 * 1000 * 1000


def _install(seed):
    import hashlib
    import time

    # --- 1. random bytes -------------------------------------------------------------------
    counter = [0]

    def urandom(size):
        out = b""
        while len(out) < size:
            out += hashlib.sha256(("%s:%d" % (seed, counter[0])).encode("utf-8")).digest()
            counter[0] += 1
        return out[:size]

    os.urandom = urandom
    import random
    random._urandom = urandom      # what random.SystemRandom draws from

    # --- 2. the process id -----------------------------------------------------------------
    os.getpid = lambda: PINNED_PID

    # --- 3. the time of files written during this command ----------------------------------
    raw_now = os.environ.get("ETTA_LOCK_NOW_NS")
    if not raw_now:
        return
    pinned_ns = int(raw_now)
    began_ns = time.time_ns() - CLOCK_SLACK_NS
    real_stat, real_lstat, real_fstat, real_scandir = os.stat, os.lstat, os.fstat, os.scandir
    result_type = os.stat_result

    def pinned(result):
        """`result` itself, unless its modification time lies inside this command's own run:
        then a copy whose modification time is the scenario's time."""
        if not began_ns <= result.st_mtime_ns <= time.time_ns() + CLOCK_SLACK_NS:
            return result
        values, named = result.__reduce__()[1]
        values = list(values)
        values[8] = pinned_ns // 10 ** 9
        named = dict(named)
        named["st_mtime"] = pinned_ns / 1e9
        named["st_mtime_ns"] = pinned_ns
        return result_type(tuple(values), named)

    def stat(path, *args, **kwargs):
        return pinned(real_stat(path, *args, **kwargs))

    def lstat(path, *args, **kwargs):
        return pinned(real_lstat(path, *args, **kwargs))

    def fstat(fd):
        return pinned(real_fstat(fd))

    class Entry(object):
        """One entry of a folder listing: everything as the real entry gives it, except that
        its stat() passes through the pin above."""

        def __init__(self, entry):
            self._entry = entry
            self.name = entry.name
            self.path = entry.path

        def stat(self, *args, **kwargs):
            return pinned(self._entry.stat(*args, **kwargs))

        def __fspath__(self):
            return self._entry.path

        def __getattr__(self, name):
            return getattr(self._entry, name)

        def __repr__(self):
            return repr(self._entry)

    class Listing(object):
        """What os.scandir returns: an iterator that is also a context manager."""

        def __init__(self, found):
            self._found = found

        def __iter__(self):
            return self

        def __next__(self):
            return Entry(next(self._found))

        def close(self):
            self._found.close()

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            self._found.close()

    def scandir(*args, **kwargs):
        return Listing(real_scandir(*args, **kwargs))

    os.stat, os.lstat, os.fstat, os.scandir = stat, lstat, fstat, scandir


if _SEED and os.environ.get("ETTA_LOCK_NO_LZMA"):
    # A device whose Python was built without the lzma module: importing it fails, as it does there.
    sys.modules["lzma"] = None
    sys.modules["_lzma"] = None

if _SEED:
    _install(_SEED)

# Leave the module path as it would be without the lock, and let the machine's own
# sitecustomize (if there is one) load as it normally does.
sys.path[:] = [entry for entry in sys.path if os.path.abspath(entry or ".") != _HERE]
_mine = sys.modules.pop("sitecustomize", None)
try:
    import sitecustomize  # noqa: E402,F401  (the next one on the path, not this file)
except ImportError:
    pass
except Exception:      # as site.py does: a failing sitecustomize is reported, never fatal
    import traceback
    traceback.print_exc()
finally:
    if _mine is not None and "sitecustomize" not in sys.modules:
        sys.modules["sitecustomize"] = _mine
