"""Time helpers. Every date shown to the learner or stored for scheduling is the learner's LOCAL date.

`now()` honors the ETTA_NOW environment variable (an ISO-8601 datetime, with or without an offset); the
command line's --now flag sets it.
"""

import os
from datetime import date, datetime, timedelta, timezone

try:  # Python 3.9+. Where the machine has no tz data this works, and looking up a zone fails.
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None


def now():
    """Current instant as an aware UTC datetime."""
    raw = os.environ.get("ETTA_NOW")
    if raw:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def _tzinfo(settings):
    settings = settings or {}
    name = settings.get("tz")
    if name and ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:
            pass
    offset = settings.get("utc_offset_minutes")
    if isinstance(offset, (int, float)):
        return timezone(timedelta(minutes=int(offset)))
    return timezone.utc


def local_now(settings, at=None):
    return (at or now()).astimezone(_tzinfo(settings))


def today(settings, at=None):
    return local_now(settings, at).date()


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def parse_date(text):
    """'YYYY-MM-DD' -> date, or None for anything missing or malformed."""
    if not text:
        return None
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def days_between(earlier, later):
    """Whole days from `earlier` to `later` (dates or 'YYYY-MM-DD'); None if either is missing."""
    a = earlier if isinstance(earlier, date) else parse_date(earlier)
    b = later if isinstance(later, date) else parse_date(later)
    if a is None or b is None:
        return None
    return (b - a).days


def add_days(d, n):
    d = d if isinstance(d, date) else parse_date(d)
    return d + timedelta(days=n)
