"""The learner's settings and the learner's own fields: what each may hold, and how one is stored.

  clean(cur, key, value)        the checked, stored form of one setting or learner field
  apply(home, state, ...)       store one checked value and save it: one "setting" event
  change(home, state, cur, ...) the `set` command for a checked value: apply, and the reply
  for_new_home(cur, ...)        the settings and the learner fields `init` starts a record with
  interests_from(data, path)    the list of interests a file gave, whichever way it was written

This module owns the names of the settings (constants.SETTING_KEYS under "settings",
constants.LEARNER_SETTINGS under "learner"), the values each takes, and the two rules that tie
the time zone to the fixed offset: storing a zone also stores its offset as it is now, and an
offset is refused while a stored zone decides the local day. The `set` command and the replay
of another device's sitting (replay.py) both store a setting through `apply`, so what one
refuses the other refuses. It does not decide what a setting does: the clock reads the zone
(clock.py), the plan reads the goal and the route (session.py).

What a reviewer should hold this module to:
  - a value that is not allowed is refused (E_BAD_SETTING) before anything is changed, and a
    text or a list that is too long is refused, never cut;
  - one stored setting is one store.commit, of the type "setting", with the key and the value;
  - the profile of a new record never stops setup for its interests: what is not kept as it
    was written is named in the warnings.

Reading order: `clean` and the checks it uses, the time-zone helpers, `apply` and `change`,
then `for_new_home` with `profile_interests`, and `interests_from`.
"""

from . import clock
from . import constants as C
from . import session, store
from .errors import EttaError

QUIZ_STYLES = ("sheet", "one")
MATH_STYLES = ("latex", "plain")
UTC_OFFSET_RANGE = C.UTC_OFFSET_RANGE  # minutes east of UTC: UTC-12 to UTC+14 (the record's shape reads it too)
INTERESTS_KEPT = 8
NOTHING = ("", "none", "null")        # how "no value" may be spelled for name, goal, target, tz

SETTING_KEYS = C.SETTING_KEYS         # what `set` changes under "settings"
LEARNER_SETTINGS = C.LEARNER_SETTINGS                  # the learner fields init and set take
LEARNER_WORDS = ("name", "goal", "interests")          # the learner's own words: `set` reads them from a file
# Stored by earlier versions and now ignored: kept in the state, never shown or set.
RETIRED_SETTINGS = ("engine_profile",)
# Settings whose change alters how long the course takes: `set` returns the new pace.
PACE_SETTINGS = ("daily_goal_minutes", "days_per_week", "route", "target")


def clean(cur, key, value):
    """The checked, stored form of one setting or learner field. EttaError E_BAD_SETTING if not allowed."""
    if key == "interests":
        return clean_interests(value)
    text = "" if value is None else str(value).strip()
    unset = text.lower() in NOTHING
    if key == "daily_goal_minutes":
        return one_of(key, whole_number(key, text), C.GOAL_CHOICES)
    if key == "new_concepts_per_session":
        return in_range(key, whole_number(key, text), C.NEW_PER_SESSION_RANGE)
    if key == "days_per_week":
        return in_range(key, whole_number(key, text), C.DAYS_PER_WEEK_RANGE)
    if key == "utc_offset_minutes":
        return in_range(key, whole_number(key, text), UTC_OFFSET_RANGE)
    if key == "quiz_style":
        return one_of(key, text, QUIZ_STYLES)
    if key == "math_style":
        return one_of(key, text, MATH_STYLES)
    if key == "route":
        return one_of(key, text, C.ROUTES)
    if key == "tz":
        if not unset and zone_offset_minutes(text, clock.now()) is None:
            raise bad_zone(text)
        return None if unset else text
    if key == "target":
        return None if unset else cur.resolve_domain(text)
    if key in ("name", "goal"):
        return None if unset else within(key, text, C.NAME_MAX_CHARS if key == "name" else C.GOAL_MAX_CHARS)
    raise EttaError("E_BAD_SETTING", "There is no setting called %r." % key,
                    "Settings: %s." % ", ".join(SETTING_KEYS + LEARNER_SETTINGS))


def clean_interests(items):
    """The stored list of interests: each a short text, blanks left out. A list longer than
    INTERESTS_KEPT, like an interest that is too long, is refused, never cut."""
    kept = [within("interest", str(item).strip(), C.NAME_MAX_CHARS) for item in items or [] if str(item).strip()]
    if len(kept) > INTERESTS_KEPT:
        raise EttaError("E_BAD_SETTING", "%d interests; at most %d are kept." % (len(kept), INTERESTS_KEPT),
                        "Choose the %d that matter most and run the command again. Nothing was changed."
                        % INTERESTS_KEPT)
    return kept


def within(field, text, limit):
    """`text` itself when it fits in `limit` characters; longer text is refused, never cut."""
    if len(text) > limit:
        raise EttaError("E_BAD_SETTING", "The %s is %d characters; at most %d are kept." % (field, len(text), limit),
                        "Shorten it and run the command again. Nothing was changed.")
    return text


def whole_number(key, text):
    """`text` as a whole number, or E_BAD_SETTING."""
    try:
        return int(text)
    except ValueError:
        raise EttaError("E_BAD_SETTING", "%s must be a whole number, not %r." % (key, text),
                        "Nothing was changed.")


def one_of(key, value, allowed):
    """`value` when it is one of `allowed`, or E_BAD_SETTING naming the choices."""
    if value not in allowed:
        raise EttaError("E_BAD_SETTING", "%s cannot be %r." % (key, value),
                        "Use one of: %s. Nothing was changed." % ", ".join(str(a) for a in allowed))
    return value


def in_range(key, value, limits):
    """`value` when it lies within `limits` (both ends allowed), or E_BAD_SETTING."""
    if not limits[0] <= value <= limits[1]:
        raise EttaError("E_BAD_SETTING", "%s cannot be %r." % (key, value),
                        "Use a whole number from %d to %d. Nothing was changed." % tuple(limits))
    return value


# --- the time zone and the fixed offset ----------------------------------------------------

def zone_offset_minutes(name, now):
    """Minutes east of UTC right now in an IANA zone, or None if the zone cannot be used here."""
    if clock.ZoneInfo is None:
        return None
    try:
        return int(now.astimezone(clock.ZoneInfo(name)).utcoffset().total_seconds() // 60)
    except Exception:
        return None


def bad_zone(name):
    """The E_BAD_SETTING error for a time zone that cannot be used: one wording when this machine
    has no time-zone data at all, another when only this name is unknown."""
    if not zone_data():
        # No zone names work here at all (Python 3.8 has no zoneinfo; some systems have no tz data).
        return EttaError("E_BAD_SETTING", "This machine has no time-zone data, so %r cannot be used." % name,
                         "Pass --utc-offset <minutes east of UTC> instead (New York in winter is -300; "
                         "daylight saving will not be followed).")
    return EttaError("E_BAD_SETTING", "The time zone %r is not known on this machine." % name,
                     "Use an IANA name such as Europe/London, or give the offset instead: "
                     "minutes east of UTC (New York in winter is -300).")


def zone_data():
    """Can any IANA zone be looked up here? (UTC is in every copy of the data.)"""
    if clock.ZoneInfo is None:
        return False
    try:
        clock.ZoneInfo("UTC")
        return True
    except Exception:
        return False


# --- storing one setting -------------------------------------------------------------------

def apply(home, state, key, value, now):
    """Store one setting or learner field, already checked (`clean`), and save it as one
    "setting" event. Returns what store.commit returns.

    The learner's own fields go under "learner", everything else under "settings". Setting a
    time zone also stores its offset as it is now, for where zone data is missing (on a
    machine that does not know the zone, the offset the record holds stays). Setting an offset
    is refused (E_BAD_SETTING) while a stored time zone decides the local day, and nothing is
    changed."""
    zone = (state.get("settings") or {}).get("tz")
    if key == "utc_offset_minutes" and zone and zone_offset_minutes(zone, now) is not None:
        # The clock follows the zone name whenever it can be used here (clock._tzinfo), so the
        # offset would be stored and never read. Refuse it instead of reporting a change that
        # changes nothing. Where the name cannot be used here, the clock reads the offset, so
        # the offset is taken.
        raise EttaError("E_BAD_SETTING", "The time zone %r is set and decides the local day, so an offset "
                        "would change nothing." % zone,
                        "To change the zone: set tz <IANA name>. To use a fixed offset instead: "
                        "set tz none, then set utc_offset_minutes <n>. Nothing was changed.")
    section = "learner" if key in LEARNER_SETTINGS else "settings"
    state.setdefault(section, {})[key] = value
    if key == "tz" and value:
        offset = zone_offset_minutes(value, now)
        if offset is not None:
            state["settings"]["utc_offset_minutes"] = offset
    return store.commit(home, state, "setting", {"key": key, "value": value}, now)


def change(home, state, cur, key, value, now):
    """The `set` command, once the value is checked (`clean`): store it and save it. The reply
    is {"key", "value", "dirty", "removed"} and, for a setting that alters how long the course
    takes (PACE_SETTINGS), the new "pace"."""
    saved = apply(home, state, key, value, now)
    out = {"key": key, "value": value, "dirty": saved["dirty"], "removed": saved["removed"]}
    if key in PACE_SETTINGS:
        out["pace"] = session.pace(state, cur)
    return out


# --- a new record --------------------------------------------------------------------------

def for_new_home(cur, profile, goal_minutes, days_per_week, utc_offset, tz, now):
    """What `init` starts a record with: (the settings, the learner fields, the warnings).

    `profile` is the object the profile file gave. A time zone this machine does not know is
    refused, unless `utc_offset` stands in for it (then it is a warning). Whatever the profile
    holds that is not kept as it was written is named in the warnings."""
    settings = {"daily_goal_minutes": clean(cur, "daily_goal_minutes", goal_minutes),
                "days_per_week": clean(cur, "days_per_week", days_per_week)}
    warnings = []
    if utc_offset is not None:
        settings["utc_offset_minutes"] = clean(cur, "utc_offset_minutes", utc_offset)
    if tz:
        offset = zone_offset_minutes(tz, now)
        if offset is not None:
            settings["tz"] = tz
            settings.setdefault("utc_offset_minutes", offset)   # used where zone data is missing
        elif utc_offset is None:
            raise bad_zone(tz)
        else:
            warnings.append("The time zone %r is not known here; using --utc-offset instead." % tz)
    learner = {key: clean(cur, key, profile_interests(profile, warnings) if key == "interests"
                          else profile.get(key)) for key in LEARNER_SETTINGS}
    unknown = sorted(str(key) for key in profile if key not in LEARNER_SETTINGS)
    if unknown:
        warnings.append("The profile holds fields Etta does not keep: %s. It keeps: %s."
                        % (", ".join(unknown), ", ".join(LEARNER_SETTINGS)))
    return settings, learner, warnings


def profile_interests(profile, warnings):
    """The interests a profile file gives, as the list `clean` takes. Setup is not stopped for
    them: whatever is not kept as it was written is named in `warnings`, and `set interests`
    changes the list afterward."""
    given = profile.get("interests")
    change_words = "To change the list: set interests --file <file>."
    if given is None:
        return []
    if isinstance(given, str):
        if given.strip():
            warnings.append('The profile gave "interests" as text, not as a list: it was kept as one interest. '
                            + change_words)
        return [given]
    if not isinstance(given, list):
        warnings.append('The profile\'s "interests" must be a list of short texts; none were kept. '
                        "To add them: set interests --file <file>.")
        return []
    items = [str(item).strip() for item in given if str(item).strip()]
    if len(items) > INTERESTS_KEPT:
        warnings.append("The profile holds %d interests; the first %d are kept and these are not: %s. %s"
                        % (len(items), INTERESTS_KEPT, "; ".join(items[INTERESTS_KEPT:]), change_words))
    return items[:INTERESTS_KEPT]


def interests_from(data, path):
    """The learner's interests as `set interests --file` takes them from the JSON a file held:
    a list of short texts, an object holding that list under "interests" or "value", or a
    single text. (A file that is not JSON is read one interest to a line, by the command line.)
    `path` names the file in the refusal (E_BAD_FILE)."""
    if isinstance(data, dict):
        for key in ("interests", "value"):
            if key in data:
                data = data[key]
                break
    if isinstance(data, str):
        return [data]
    if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
        raise EttaError("E_BAD_FILE", "%s does not hold a list of interests." % path,
                        'Write a list of short texts, for example ["cycling", "chess"].')
    return data
