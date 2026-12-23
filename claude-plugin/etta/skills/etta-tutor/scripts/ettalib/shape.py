"""The shape of the learner's record: every section, setting and field the engine stores,
and what each may hold. One table, read by everything that needs to know.

Before this module nothing declared what the state holds. Any value that could be written
as JSON was saved and called healthy, the fields of a concept's row were listed by hand in
several modules, and a field added in one list and missed in another failed without a word.

The tables below are that declaration. Each line is one field:

    Field(name, kind, marks..., default=..., limits=...)

  kind      what the field may hold: TEXT, WHOLE (a whole number), NUMBER, FLAG (true or
            false), DATE (YYYY-MM-DD text), TIME (ISO time text), ANYTHING, or a kind built
            from others: Many(kind) for a list, Keyed(kind) for a table whose names are
            the learner's own (concept ids, dates), and a tuple of Fields for a table with
            named fields.
  marks     VALUE: the engine works with what the field holds without asking first, so
            the field may not hold nothing (None) when it is there, and a wrong kind of
            value in it, or in an entry of it, stops commands. STOPS: the field may hold
            nothing, but a wrong kind of value in the field itself stops commands (an entry
            of the wrong kind in its list or table does not). And, for a field of a
            concept's row, the hand-kept lists it used to be written into: SPARSE, PLAN,
            SCHEDULE, TRACKING (see ROW).
  default   for a field of a concept's row marked SPARSE or PLAN: what a row that was never
            written holds. A default other than None also means VALUE.
  limits    (lowest, highest) for a number, both allowed.

To add a field the engine stores, add one line to the table of the thing it belongs to: ROW
for a concept's row, MISTAKE for a kept mistake, PLACEMENT for the recorded placement, EVENT
for a history event, and so on. Nothing else lists the fields: the row tables of store,
session and quizflow are read from ROW by its marks, the checks below walk the tables, and
the end-to-end tests (tests/test_e2e_journey.py, tests/test_e2e_scenarios.py) fail on any
field a journey stores that no line here names.

What the checks do with the table:

  problems(value, kind)     plain sentences, one for each declared field that holds the wrong
                            kind of value. A field no table names passes: a newer engine's
                            field, or a row of a concept no longer taught, is never refused.
                            A field that is missing passes too. With `breaking`, only the
                            wrong values that stop commands: those in a field marked VALUE
                            or STOPS.
  wrong_values(value, kind) the same, each sentence with the wrong value itself, for the
                            save, which has to tell one wrong value from another.
  undeclared(value, kind)   the fields no table names, for the tests.
  lacking(value, kind, mark)  the fields that carry a mark and are not there. The record's own
                            tables are never asked this (a field that is missing passes);
                            it is for the two tables below.

Who asks: `store` before a save (a wrong kind that the change being saved brought in is a
bug, refused before the first write; one that was already in the record when it was loaded
is left as it is), `doctor` (reported, and not healthy), and the import (a wrong value that
stops commands is refused in the dry run, so a damaged or hand-made export never becomes a
record that does not open; one that stops nothing is let through, since an export may be a
learner's only copy, and `doctor` reports it in the new folder).

Two files of a linked folder's sync state are declared with the same lines, each in the
module that owns it: syncsave.PLAN (out/plan.json, the save in progress) and sync.JOB (the
job in step.json). Those files are written and read by one engine on one device, so there
every field is always written, and a file with a field missing, a field no line names or a
wrong kind of value is not taken up (syncsave.plan_problem, sync.job_problem).

This module knows the engine's numbers (constants) and how a date reads (clock), and
nothing else: any other module may import it.
"""

import copy

from . import clock, constants

# --- what a field may hold ---------------------------------------------------------------

TEXT = "text"
WHOLE = "a whole number"
NUMBER = "a number"
FLAG = "true or false"
DATE = "a date written YYYY-MM-DD"
TIME = "a time written as ISO text"
ANYTHING = "anything"


class Many:
    """A list whose every entry is of one kind."""
    __slots__ = ("kind",)

    def __init__(self, kind):
        self.kind = kind


class Keyed:
    """A table whose names are the record's own (concept ids, project ids, dates) and whose
    every value is of one kind."""
    __slots__ = ("kind",)

    def __init__(self, kind):
        self.kind = kind


# --- marks ---------------------------------------------------------------------------------

VALUE = "value"             # worked with as it is: None is a wrong value here, and a wrong kind stops commands
STOPS = "stops"             # may hold nothing, but a wrong kind of value in the field itself stops commands
# For the fields of a concept's row (ROW): the tables other modules read from it.
SPARSE = "sparse"           # store.ROW_DEFAULTS: filled in by store.row, left out by store.set_row
PLAN = "plan"               # session.ROW_DEFAULTS: what the plan reads of a row never written
SCHEDULE = "schedule"       # quizflow.SCHEDULE_FIELDS: what a quiz changes, and a correction puts back
TRACKING = "tracking"       # quizflow.TRACKING_FIELDS: what the quiz flow keeps beside them


class Field:
    """One field of a table: its name, what it may hold, its marks, and for a field of a
    concept's row its default."""
    __slots__ = ("name", "kind", "marks", "default", "limits")

    def __init__(self, name, kind, *marks, default=None, limits=None):
        self.name = name
        self.kind = kind
        self.marks = frozenset(marks)
        self.default = default
        self.limits = limits

    @property
    def needs_value(self):
        """Whether the engine works with this field's value as it is: None is then a wrong
        value for it, and a wrong kind of value in it stops commands."""
        return VALUE in self.marks or self.default is not None

    @property
    def stops(self):
        """Whether a wrong kind of value in the field itself stops commands."""
        return self.needs_value or STOPS in self.marks


# --- the tables ------------------------------------------------------------------------------

SETTINGS = (
    Field("daily_goal_minutes", WHOLE, VALUE),
    Field("new_concepts_per_session", WHOLE, VALUE),
    Field("days_per_week", WHOLE, VALUE),
    Field("tz", TEXT),
    Field("utc_offset_minutes", WHOLE, VALUE, limits=constants.UTC_OFFSET_RANGE),
    Field("quiz_style", TEXT),
    Field("math_style", TEXT),
    Field("route", TEXT),
)

NOTE = (
    Field("date", DATE),
    Field("text", TEXT),
)

LEARNER = (
    Field("name", TEXT),
    Field("goal", TEXT),
    Field("target", TEXT, STOPS),
    Field("interests", Many(TEXT)),
    Field("notes", Many(NOTE), STOPS),
    Field("preferences", Many(NOTE), STOPS),
)

# The placement the record holds (onboarding.placement).
PLACEMENT = (
    Field("date", DATE),
    Field("correct", WHOLE),
    Field("total", WHOLE, STOPS),
    Field("passed", Many(TEXT)),
    Field("rung", WHOLE),
    Field("seeded", WHOLE),
    Field("skipped", FLAG),
    Field("late", FLAG),
    Field("by_testout", TEXT),
)

ONBOARDING = (
    Field("complete", FLAG),
    Field("placement", PLACEMENT),
)

# The quiz answer a kept mistake was seen in: the quiz's id and the question's.
MISTAKE_SOURCE = (
    Field("quiz", TEXT),
    Field("q", TEXT),
)

# One kept mistake of a concept (the entries of a row's "mistakes").
MISTAKE = (
    Field("date", DATE),
    Field("q", TEXT),
    Field("a", TEXT),
    Field("correct", TEXT),
    Field("pattern", TEXT),
    Field("note", TEXT),
    Field("count", WHOLE),
    Field("transfer", FLAG),
    Field("source", MISTAKE_SOURCE),            # the answer shown as the entry's example (store.mistake_sources)
    Field("also", Many(MISTAKE_SOURCE)),        # the other quiz answers the entry counts, newest first
)

# One recent quiz of a concept (the entries of a row's "recent").
RECENT = (
    Field("date", DATE),
    Field("kind", TEXT),
    Field("passed", FLAG),
    Field("percent", NUMBER),
    Field("quiz_id", TEXT),
)

# A count kept for one day ("retries", "testouts").
DAY_COUNT = (
    Field("date", DATE),
    Field("n", WHOLE),
)

DAY_START = (
    Field("date", DATE),
    Field("recent", Many(RECENT)),
)

EXPLAIN = (
    Field("rungs", WHOLE),
    Field("worked", TEXT),
)

# A concept's row. The order of the lines is the order of the fields in the tables read from
# it, and so in every row the engine fills in: keep it. The lines marked SPARSE come first,
# in the order store.row gives them, then the rest of PLAN, then TRACKING in the order a
# correction puts the fields back; a new field goes at the end unless it belongs to one of
# those tables.
#
# A default goes with SPARSE or PLAN only. Marking a field SPARSE changes what is saved:
# store.set_row leaves out a value equal to its default, so do not mark a field that
# records hold today (a "recent" that is an empty list is stored as one).
ROW = (
    Field("mastery", NUMBER, SPARSE, PLAN, SCHEDULE, default=0.0),
    Field("ease", NUMBER, SPARSE, PLAN, SCHEDULE, default=constants.EASE_DEFAULT),
    Field("interval", NUMBER, SPARSE, PLAN, SCHEDULE, default=constants.INTERVAL_MIN),
    Field("due", DATE, SPARSE, PLAN, SCHEDULE),
    Field("last_correct", DATE, SPARSE, PLAN, SCHEDULE),
    Field("last_attempt", DATE, SPARSE, PLAN, SCHEDULE),
    Field("attempts", WHOLE, SPARSE, PLAN, SCHEDULE, default=0),
    Field("streak", WHOLE, SPARSE, PLAN, SCHEDULE, default=0),
    Field("seeded", FLAG, SPARSE, PLAN, default=False),
    Field("window", Many(WHOLE), SPARSE, PLAN, SCHEDULE, default=[]),
    Field("mistakes", Many(MISTAKE), SPARSE, default=[]),
    Field("awards", TEXT, SPARSE, default=""),
    Field("lesson_started", DATE, PLAN),
    Field("lesson_done", DATE, PLAN),
    Field("recent", Many(RECENT), PLAN, TRACKING, default=[]),
    Field("completed_on", DATE, TRACKING),
    Field("retries", DAY_COUNT, TRACKING),
    Field("recent_at_day_start", DAY_START, TRACKING),
    Field("quiz_ids", Many(TEXT), TRACKING, STOPS),
    Field("checked_on", DATE, TRACKING),
    Field("seeded_by", TEXT),
    Field("seeded_also", Many(TEXT)),
    Field("testouts", DAY_COUNT),
    Field("last_quiz", TEXT, STOPS),
    Field("last_testout", TEXT, STOPS),
    # From 1.16: the newest test-outs on the concept that were too short to count, so that
    # their questions are not asked again once a later test-out is the row's last
    # (quizflow._note_testout_sat). Not there on a row no such test-out was sat on since.
    Field("short_testouts", Many(TEXT), STOPS),
    Field("review_xp_date", DATE),
    Field("explain", EXPLAIN, STOPS),
    # From 1.16: the lesson's notes page, relative to the home, or "" for a lesson finished
    # without one (lessons.NOTES_FIELD). Not there for a lesson finished before 1.16.
    Field("notes", TEXT),
)

XP = (
    Field("total", WHOLE, VALUE),
    Field("modules", Many(TEXT), STOPS),
    Field("domains", Many(TEXT), STOPS),
    Field("projects", Many(TEXT), STOPS),
    Field("by_day", Keyed(WHOLE)),
)

STREAK = (
    Field("current", WHOLE, VALUE),
    Field("longest", WHOLE, VALUE),
    Field("last_active", DATE),
    Field("previous_active", DATE),
)

ACTIVITY = (
    Field("seconds", Keyed(WHOLE), VALUE),
    Field("last_event_at", TIME),
    Field("last_event_kind", TEXT),
)

SUBMISSION = (
    Field("date", DATE),
    Field("status", TEXT),
    Field("score", NUMBER),
    Field("headline", TEXT),
    Field("feedback", TEXT),
    Field("digest", TEXT),          # of the review's cleaned result (projects.result_digest); absent before 1.16
)

PROJECT = (
    Field("status", TEXT),
    Field("score", NUMBER),
    Field("date", DATE),
    Field("attempts", WHOLE),
    Field("submissions", Many(SUBMISSION)),
)

MILESTONES = (
    Field("last", DATE),
    Field("count", WHOLE),
)

IMPORTED = (
    Field("date", DATE),
    Field("source", TEXT),
    Field("file", TEXT),
    Field("concepts", WHOLE),
    Field("xp", WHOLE),
)

REQUEST = (
    Field("id", TEXT),
    Field("kind", TEXT),
    Field("date", DATE),
)

CURRICULUM = (
    Field("id", TEXT),
    Field("version", WHOLE),
)

# The state: what state.json holds.
STATE = (
    Field("schema_version", WHOLE, VALUE),
    Field("skill_version", TEXT),
    Field("curriculum", CURRICULUM),
    Field("created_at", TIME),
    Field("updated_at", TIME),
    Field("seq", WHOLE, VALUE),
    Field("folder", TEXT),
    Field("checksum", TEXT),
    Field("settings", SETTINGS, VALUE),
    Field("learner", LEARNER, VALUE),
    Field("onboarding", ONBOARDING, VALUE),
    Field("concepts", Keyed(ROW), VALUE),
    Field("xp", XP, VALUE),
    Field("streak", STREAK, VALUE),
    Field("activity", ACTIVITY, VALUE),
    Field("projects", Keyed(PROJECT), STOPS),
    Field("badges", Keyed(DATE)),
    Field("milestones", MILESTONES),
    Field("imports", Many(IMPORTED)),
    Field("requests", Many(REQUEST), STOPS),
)

# One event of the history: a line of history/YYYY-MM/YYYY-MM-DD.jsonl. What a payload
# holds depends on the event's type and is not declared here.
EVENT = (
    Field("seq", WHOLE, VALUE),
    Field("at", TIME, VALUE),
    Field("date", DATE, VALUE),
    Field("engine", TEXT, VALUE),
    Field("origin", TEXT, VALUE),
    Field("type", TEXT, VALUE),
    Field("payload", Keyed(ANYTHING), VALUE),
    Field("patch", Keyed(ANYTHING), VALUE),
    Field("full", FLAG),
)


# --- the tables other modules read -------------------------------------------------------------

def row_defaults(mark):
    """{field: default} for the fields of a concept's row that carry `mark` (SPARSE or PLAN),
    in the table's order. A new copy each time."""
    return {field.name: copy.deepcopy(field.default) for field in ROW if mark in field.marks}


def row_fields(mark):
    """The names of the fields of a concept's row that carry `mark`, in the table's order."""
    return tuple(field.name for field in ROW if mark in field.marks)


# --- the checks ------------------------------------------------------------------------------

SHOWN_CHARS = 40            # of a wrong value that is text, in a sentence about it


def problems(value, kind=STATE, breaking=False):
    """Plain sentences, one for each declared field of `value` that holds the wrong kind of
    value: [] when all is well. `kind` is the table `value` is read by: the state's by
    default, or EVENT for one history event.

    A field no table names passes, and so does one that is missing. None passes where a
    field may hold nothing. With `breaking`, only the wrong values that stop commands are
    given: those in a field the engine works with as it is (Field.needs_value) or in the
    entries of such a field, and a wrong kind of value in a field marked STOPS itself."""
    return [sentence for sentence, _ in wrong_values(value, kind, breaking)]


def wrong_values(value, kind=STATE, breaking=False):
    """What problems() finds, each sentence with the wrong value it is about: a list of
    (sentence, value) pairs. For a reader that has to tell one wrong value from another: a
    sentence names every table as "a table", every list as "a list" and a long text by its
    first SHOWN_CHARS characters, so two different wrong values can read the same."""
    found = []
    _check(value, kind, "", found, True)
    return [(sentence, held) for sentence, stops, held in found if stops or not breaking]


def undeclared(value, kind=STATE):
    """The fields of `value` that no table names, each as the path to it ("xp.bonus",
    "concepts.alg_001.mistakes[0].tag"): [] when every field is declared. For the tests that
    hold the tables to what the engine stores."""
    out = []
    _unknown(value, kind, "", out)
    return out


def lacking(value, kind, mark):
    """The fields that carry `mark` and that `value` (read as `kind`) does not have, each as
    the path to it: [] when it has them all. For a table whose marked fields are always
    written (syncsave.PLAN, sync.JOB)."""
    out = []
    _lacking(value, kind, mark, "", out)
    return out


def _lacking(value, kind, mark, where, out):
    """Add to `out` the path of each field of `kind` that carries `mark` and is not in `value`.
    A value of the wrong kind has no fields to look for: problems() reports it."""
    if isinstance(kind, tuple):
        if not isinstance(value, dict):
            return
        for field in kind:
            if field.name not in value:
                if mark in field.marks:
                    out.append(_join(where, field.name))
            elif value[field.name] is not None:
                _lacking(value[field.name], field.kind, mark, _join(where, field.name), out)
    elif isinstance(kind, Many):
        for index, item in enumerate(value if isinstance(value, list) else ()):
            _lacking(item, kind.kind, mark, "%s[%d]" % (where, index), out)
    elif isinstance(kind, Keyed):
        for name, item in (value.items() if isinstance(value, dict) else ()):
            _lacking(item, kind.kind, mark, _join(where, name), out)


def _check(value, kind, where, out, stops, itself=None):
    """Add to `out` a (sentence, whether it stops commands, the wrong value) triple for each
    wrong value in `value`, which is read as `kind` and stands at the path `where` ("" for
    the whole).
    `stops` says whether the field `value` is in, or is an entry of, is one the engine works
    with as it is. `itself` says whether a wrong kind of `value` itself stops commands, when
    that differs from `stops` (a field marked STOPS): the entries of `value` still go by
    `stops`."""
    itself = stops if itself is None else itself
    if isinstance(kind, tuple):
        if not isinstance(value, dict):
            out.append((_wrong(where, value, "a table of fields"), itself, value))
            return
        for field in kind:
            if field.name not in value:
                continue
            held, path = value[field.name], _join(where, field.name)
            if held is None:
                if field.needs_value:
                    out.append((_wrong(path, held, _words(field.kind)), True, held))
                continue
            before = len(out)
            _check(held, field.kind, path, out, field.needs_value, field.stops)
            if field.limits is not None and len(out) == before \
                    and not field.limits[0] <= held <= field.limits[1]:
                out.append(("%s holds %s, which is not from %d to %d" % ((path, _shown(held)) + tuple(field.limits)),
                            field.stops, held))
    elif isinstance(kind, Many):
        if not isinstance(value, list):
            out.append((_wrong(where, value, "a list"), itself, value))
            return
        for index, item in enumerate(value):
            _check(item, kind.kind, "%s[%d]" % (where, index), out, stops)
    elif isinstance(kind, Keyed):
        if not isinstance(value, dict):
            out.append((_wrong(where, value, "a table"), itself, value))
            return
        for name, item in value.items():
            _check(item, kind.kind, _join(where, name), out, stops)
    elif not _is(value, kind):
        out.append((_wrong(where, value, kind), itself, value))


def _is(value, kind):
    """Whether `value` is of the simple kind `kind`. True and false are not numbers here."""
    if kind == TEXT:
        return isinstance(value, str)
    if kind == WHOLE:
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == NUMBER:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value \
            and value not in (float("inf"), float("-inf"))
    if kind == FLAG:
        return isinstance(value, bool)
    if kind == DATE:
        return isinstance(value, str) and clock.parse_date(value) is not None
    if kind == TIME:
        return isinstance(value, str) and clock.parse_iso(value) is not None
    return True


def _unknown(value, kind, where, out):
    """Add to `out` the path of each field in `value` (read as `kind`) that no table names.
    A value of the wrong kind has no fields to look through: problems() reports it."""
    if isinstance(kind, tuple):
        if not isinstance(value, dict):
            return
        declared = {field.name: field.kind for field in kind}
        for name, held in value.items():
            if name not in declared:
                out.append(_join(where, name))
            elif held is not None:
                _unknown(held, declared[name], _join(where, name), out)
    elif isinstance(kind, Many):
        for index, item in enumerate(value if isinstance(value, list) else ()):
            _unknown(item, kind.kind, "%s[%d]" % (where, index), out)
    elif isinstance(kind, Keyed):
        for name, item in (value.items() if isinstance(value, dict) else ()):
            _unknown(item, kind.kind, _join(where, name), out)


def _join(where, name):
    return "%s.%s" % (where, name) if where else str(name)


def _wrong(where, value, belongs):
    return "%s holds %s, where %s belongs" % (where or "the whole of it", _shown(value), belongs)


def _words(kind):
    """What a kind is called in a sentence."""
    if isinstance(kind, tuple):
        return "a table of fields"
    if isinstance(kind, Many):
        return "a list"
    if isinstance(kind, Keyed):
        return "a table"
    return kind


def _shown(value):
    """A wrong value as a sentence names it: short, and never the whole of a long text."""
    if value is None:
        return "nothing"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return repr(value if len(value) <= SHOWN_CHARS else value[:SHOWN_CHARS] + "...")
    if isinstance(value, (int, float)):
        return repr(value)
    return "a list" if isinstance(value, list) else "a table" if isinstance(value, dict) else "a value of another kind"
