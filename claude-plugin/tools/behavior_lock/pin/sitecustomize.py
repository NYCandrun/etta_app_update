"""Pins for the behavior lock. This folder is on PYTHONPATH, so Python loads this file in the engine's process first.

It pins nothing unless ETTA_LOCK_SEED is set. Then os.urandom gives a fixed stream made from the seed, os.getpid gives
4242, and the modification time of a file written since this process began is reported as ETTA_LOCK_NOW_NS. A file time
the engine sets on purpose lies years away from the real clock and is left alone. The real clock is not pinned: an
engine that read it instead of --now would give another recording on every run, and the lock would catch it.
"""

import os
import sys

_SEED = os.environ.get("ETTA_LOCK_SEED")
_HERE = os.path.dirname(os.path.abspath(__file__))
PINNED_PID = 4242
# A file system's clock can lag a little behind the clock a program reads.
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
        """`result`, with the scenario's modification time when its own lies inside this command's run."""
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
        """One entry of a folder listing, whose stat() is pinned too."""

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
    # As on a Python built without the lzma module: importing it fails.
    sys.modules["lzma"] = None
    sys.modules["_lzma"] = None

if _SEED:
    _install(_SEED)

# Load the machine's own sitecustomize, if it has one, as Python would without the lock.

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
