"""The commands that show or keep small things: charts, views of progress, the curriculum,
briefs, requests, notes and settings."""

import json

from lockkit.play import SECOND_TZ, scenario
from lockkit.quizkit import wrong

from ._common import WEEKLY_VIEWS, study_day, uneven

PARABOLA = {"title": "Shifting a parabola", "xlabel": "x", "ylabel": "y", "domain": [-6, 6],
            "funcs": [{"expr": "x^2", "label": "parent"}, {"expr": "(x-2)^2+1", "label": "shifted"}]}
HEIGHTS = {"title": "Height against time", "xlabel": "t (s)", "ylabel": "h (m)", "kind": "line",
           "data": [{"label": "h(t)", "points": [[0, 0], [1, 4.9], [2, 19.6], [3, 44.1]]}]}
SCATTER = {"title": "Stretch against load", "xlabel": "load (N)", "ylabel": "stretch (cm)", "kind": "scatter",
           "data": [{"label": "spring 1", "points": [[1, 2.1], [2, 3.9], [3, 6.2], [4, 7.8]]},
                    {"label": "spring 2", "points": [[1, 1.0], [2, 2.1], [3, 2.9], [4, 4.2]]}]}
BARS = {"title": "Rain by year", "xlabel": "year", "ylabel": "rain (mm)", "kind": "bar", "categories": [2028, 2029, 2030],
        "data": [{"label": "north", "points": [[0, 610], [1, 580], [2, 640]]},
                 {"label": "south", "points": [[0, 410], [1, 455]]}]}

# (file name, spec): every spec here is drawn, most with warnings.
DRAWN = [
    ("parabola", PARABOLA),
    ("heights", HEIGHTS),
    ("springs", SCATTER),
    ("rain", BARS),
    ("every-function", {"title": "All the functions", "domain": [-3, 3], "range": [-4, 4], "funcs": [
        {"expr": name + "(x)", "label": name} for name in
        ("sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh", "exp", "ln", "log10", "log2", "sqrt", "abs",
         "floor", "ceil", "round")]}),
    ("constants", {"funcs": [{"expr": "pi*x - e", "label": "line"}, {"expr": "2^-x", "label": "decay"},
                             {"expr": "-x^2^0.5", "label": "powers"}, {"expr": "log(x)", "label": "bare log"},
                             {"expr": "1/(x-1)", "label": "asymptote"}, {"expr": "((((x))))", "label": "brackets"}]}),
    ("one-bad-function", {"funcs": [{"expr": "x +* 2", "label": "broken"}, {"expr": "2x", "label": "no star"},
                                    {"expr": "y + 1"}, {"label": "no expression"}, {"expr": "x/2", "label": "kept"}]}),
    ("bad-limits", dict(PARABOLA, domain=[5, -5], range=[3, 3])),
    ("word-limits", dict(PARABOLA, domain="wide", range=[0, "high"])),
    ("unknown-keys", dict(HEIGHTS, color="red", xlable="time", grid=True)),
    ("latex-labels", {"title": "$\\theta$ against $t$", "xlabel": "\\frac{dv}{dt} (m/s^2)", "ylabel": "x^2 (m s^-1)",
                      "funcs": [{"expr": "sin(x)", "label": "$\\sin\\theta$"}]}),
    ("no-labels", {"kind": "line", "data": [{"points": [[0, 1], [1, 3]]}, {"points": [[0, 2], [1, 1]]}]}),
    ("points-skipped", {"kind": "scatter", "data": [{"label": "A", "points": [[0, 1], [1, "two"], [2], [3, 4, 5], [4, 2]]},
                                                    {"label": "B", "points": []}, {"label": "C", "points": "none"}]}),
    ("bars-out-of-order", {"kind": "bar", "categories": ["a", "", None, "d"],
                           "data": [{"label": "one", "points": [[1, 5], [2, 6], [3, 7], [4, 8]]},
                                    {"label": "two", "points": [[2, 3], [1, 4]]}]}),
    ("bars-plain", {"kind": "bar", "data": [{"label": "count", "points": [[1, 5], [2, -6], [3, 7]]}]}),
    ("very-large", {"title": "Large and small", "kind": "line",
                    "data": [{"label": "big", "points": [[0, 1e12], [1, 2.5e12], [2, 9.9e12]]}]}),
    ("very-small", {"kind": "line", "data": [{"label": "small", "points": [[0, 1.0005e-5], [1, 1.001e-5], [2, 1.0015e-5]]}]}),
    ("flat", {"funcs": [{"expr": "3", "label": "constant"}], "domain": [0, 1]}),
    ("many-series", {"kind": "line", "data": [{"label": "series number %d with a long name to wrap the legend" % n,
                                               "points": [[0, n], [1, n + 1]]} for n in range(1, 23)]}),
    ("long-title", dict(PARABOLA, title="A title " * 40, xlabel="x " * 80)),
    ("markup-in-labels", dict(HEIGHTS, title="<b>Height</b> & \"time\" <script>alert(1)</script>")),
]

# Specs that cannot be drawn at all.
NOT_DRAWN = [
    {},
    [PARABOLA],
    "\"a parabola\"",
    {"title": "nothing to draw"},
    {"funcs": []},
    {"funcs": "x^2"},
    {"funcs": [{"expr": "x +* 2"}]},
    {"funcs": [{"expr": "(" * 40 + "x" + ")" * 40}]},
    {"funcs": [{"expr": "x+" * 200 + "x"}]},
    {"kind": "pie", "data": [{"points": [[0, 1]]}]},
    {"kind": "line"},
    {"kind": "line", "data": []},
    {"kind": "line", "data": [{"points": [["a", "b"]]}]},
    {"kind": "bar", "data": "none"},
]


@scenario("chart: every type, every warning, every refusal")
def charts(t):
    """Lesson charts of every type; specs that are drawn with a warning; specs and file
    names that are refused."""
    t.begin("Desk")
    for name, spec in DRAWN:
        t.ok("chart", "--file", t.write(spec, name + ".json"), "--name", name)
    t.ok("chart", "--file", t.write(PARABOLA))                         # no name: the engine names it
    t.ok("chart", "--file", t.write(HEIGHTS))
    t.ok("chart", "--file", t.write(HEIGHTS), "--name", "parabola")    # a name used before is written over
    t.ok("chart", "--file", "-", stdin=json.dumps(SCATTER))
    for number, spec in enumerate(NOT_DRAWN, 1):
        t.refused("E_BAD_CHART", "chart", "--file", t.write(spec, "refused%02d.json" % number), "--name", "refused")
    # A name is made safe, never refused.
    for name in ("../outside", "a/b", "with space", ".hidden", "x" * 200, "", "name.svg", "caf\u00e9", "CON", "a..b"):
        t.ok("chart", "--file", t.write(PARABOLA), "--name", name)
    t.refused("E_USAGE", "chart", "--file", t.write(PARABOLA), "--name", "-dash")
    t.ok("chart", "--file", t.write(PARABOLA), "--name=-dash")
    t.refused("E_BAD_FILE", "chart", "--file", t.write("{broken"))
    t.refused("E_BAD_FILE", "chart", "--file", t.box.path("work", "nowhere.json"))
    t.refused("E_USAGE", "chart")
    t.refused("E_NO_HOME", "chart", "--file", t.write(PARABOLA), home=False)
    t.ok("doctor")


def every_view(t):
    for words in WEEKLY_VIEWS:
        t.ok(*words)
    t.ok("status")
    t.ok("session")
    t.ok("session", "--tomorrow")
    t.ok("project", "list", "--all")
    t.ok("next")


@scenario("views: an empty folder, a week of study, and a long absence", also_tz=(SECOND_TZ,))
def views_over_time(t):
    """Every view on a folder with nothing in it yet, after eight days of uneven study, and
    again after five weeks away (reviews overdue, the streak gone)."""
    t.begin("Desk", profile={"name": "Kai", "goal": "pass the physics entrance exam", "target": "classical_mechanics"})
    every_view(t)
    t.ok("mistakes", "--concept", "alg_001")
    for days in (1, 7, 14, 30, 90):
        t.ok("forecast", "--days", days)
    for days in (91, 400, 0, -3):                   # outside 1 to 90: refused, not held to an end
        t.refused("E_USAGE", "forecast", "--days", days)
    learner = uneven("Kai")
    for n in range(0, 8):
        study_day(t, learner, n, hour=17, views=False)
    every_view(t)
    for days in (1, 3, 14, 90):
        t.ok("forecast", "--days", days)
    for minutes in (5, 15, 30, 45, 60, 240):
        t.ok("session", "--minutes", minutes)
        t.ok("session", "--minutes", minutes, "--tomorrow")
    t.refused("E_USAGE", "session", "--minutes", 0)
    t.refused("E_USAGE", "session", "--minutes", -5)
    t.refused("E_USAGE", "session", "--minutes", "long")
    t.ok("session", "--domain", "algebra")
    t.ok("session", "--domain", "Algebra", "--minutes", 20)
    t.ok("session", "--domain", "trigonometry")
    t.ok("session", "--domain", "astrophysics", "--tomorrow")
    t.refused("E_UNKNOWN_DOMAIN", "session", "--domain", "poetry")
    t.ok("outline", "algebra")
    t.ok("mistakes", "--concept", "alg_002")
    t.ok("mistakes", "--concept", "real number system")
    t.refused("E_UNKNOWN_CONCEPT", "mistakes", "--concept", "alg_999")
    t.day(43, hour=7)
    every_view(t)
    t.ok("forecast", "--days", 30)
    t.ok("outline", "algebra", "--module", 1)
    t.ok("rebuild")


@scenario("curriculum: concepts, outlines, searches and briefs")
def curriculum_and_briefs(t):
    """The read-only commands about the course, with and without a learner's folder, and a
    brief of every purpose on concepts in every state."""
    for words in (("curriculum", "validate"), ("selfcheck",), ("placement", "probes"), ("concept", "alg_001"),
                  ("concept", "trig_007"), ("outline", "algebra"), ("search", "derivative")):
        t.run(*words, home=False)
        t.run(*words, home=False, now=False)                               # these never read the clock or a folder
    t.begin("Desk", place=True)
    t.placement(marks={"q3": "wrong", "q4": "wrong", "q5": "wrong", "q6": "wrong"})
    domains = ("algebra", "trigonometry", "precalculus", "single_variable_calculus", "multivariable_calculus",
               "linear_algebra", "differential_equations", "classical_mechanics", "electromagnetism", "thermodynamics",
               "quantum_mechanics", "astrophysics")
    for domain in domains:
        t.ok("outline", domain)
    t.ok("outline", "algebra", "--module", 1)
    t.ok("outline", "Classical Mechanics", "--module", 3)
    t.ok("outline", "single_variable_calculus", "--module", 2)
    t.refused("E_UNKNOWN_DOMAIN", "outline", "calc", "--module", 2)
    t.refused("E_UNKNOWN_MODULE", "outline", "algebra", "--module", 99)
    t.refused("E_UNKNOWN_MODULE", "outline", "algebra", "--module", 0)
    t.refused("E_UNKNOWN_MODULE", "outline", "algebra", "--module", "two")
    t.refused("E_UNKNOWN_DOMAIN", "outline", "poetry")
    t.refused("E_USAGE", "outline")
    for words in (("quadratic",), ("chain", "rule"), ("Newton",), ("entropy",), ("eigen",), ("zzzz",), ("x",),
                  ("the",), ("alg_001",), ("black", "hole"), ("QUADRATIC", "Formula")):
        t.ok("search", *words)
    t.ok("search", "energy", "--domain", "classical_mechanics")
    t.ok("search", "energy", "--domain", "thermodynamics")
    t.ok("search", "wave", "--domain", "Quantum Mechanics")
    t.refused("E_UNKNOWN_DOMAIN", "search", "energy", "--domain", "poetry")
    t.refused("E_USAGE", "search")
    for concept in (("alg_001",), ("alg_059",), ("trig_001",), ("calc1_053",), ("mech_001",), ("astro_001",),
                    ("real", "number", "system"), ("Real Number System",)):
        t.ok("concept", *concept)
    t.refused("E_UNKNOWN_CONCEPT", "concept", "alg_999")
    t.refused("E_UNKNOWN_CONCEPT", "concept", "no", "such", "thing")
    t.refused("E_AMBIGUOUS_CONCEPT", "concept", "equations")
    t.refused("E_USAGE", "concept")

    # One concept quizzed and failed, one passed, the rest as placement left them.
    t.ok("lesson", "start", "alg_026")
    current = t.ok("session")
    queue = [item for item in current.get("queue") or [] if item.get("kind") == "new"]
    fresh = queue[0]["id"] if queue else "alg_026"
    t.learn(fresh, marks=wrong(1, 2, 3, 4))
    for concept in (fresh, "alg_001", "alg_059", "trig_029", "mech_001"):
        for purpose in ("lesson", "quiz", "review", "retry", "testout", "check", "explain"):
            t.ok("brief", concept, "--for", purpose)
    for purpose in ("mixed", "milestone", "placement", "Lesson"):
        t.refused("E_BAD_PURPOSE", "brief", "alg_001", "--for", purpose)
    t.ok("brief", "alg_010", "--for", "explain", "--before", fresh)
    t.ok("brief", "alg_001", "--for", "lesson", "--before", "alg_002")
    t.ok("brief", "alg_001", "--for", "review", "--before", "real number system")
    t.refused("E_UNKNOWN_CONCEPT", "brief", "alg_001", "--for", "explain", "--before", "alg_999")
    t.refused("E_UNKNOWN_CONCEPT", "brief", "alg_999", "--for", "lesson")
    t.refused("E_USAGE", "brief", "alg_001")
    t.refused("E_USAGE", "brief", "--for", "lesson")
    t.refused("E_BAD_PURPOSE", "brief", "alg_001", "--for", "poetry")
    t.refused("E_BAD_PURPOSE", "brief", "alg_001", "--for", "")


@scenario("lessons, notes and requests")
def lessons_notes_requests(t):
    """Lessons started and finished in every form, notes and preferences kept and refused,
    and the list of what the learner asked to do next."""
    t.begin("Desk", profile={"name": "Lee"})
    t.ok("lesson", "start", "alg_001")
    t.ok("lesson", "start", "alg_001")                                      # again: nothing new
    t.ok("lesson", "start", "real", "number", "system")
    t.ok("lesson", "done", "alg_001")
    t.ok("lesson", "done", "alg_001", "--rungs", 3, "--worked", "number line picture")
    notes = "# Real numbers\n\nEvery point on the line is a number.\n\n$$\\sqrt{2} \\approx 1.414$$\n"
    t.ok("lesson", "done", "alg_001", "--rungs", 1, "--notes-file", t.write(notes, "notes.md"))
    t.ok("lesson", "done", "alg_001", "--notes-file", t.write(notes + "\nA second version.\n", "notes2.md"))
    t.ok("lesson", "done", "alg_001", "--notes-file", "-", stdin="Notes from standard input.\n")
    t.run("lesson", "done", "alg_001", "--notes-file", t.write("", "empty.md"))
    t.run("lesson", "done", "alg_001", "--notes-file", t.write("x" * 70000, "huge.md"))
    t.run("lesson", "done", "alg_001", "--rungs", 0)
    t.run("lesson", "done", "alg_001", "--rungs", 99)
    t.run("lesson", "done", "alg_001", "--rungs", -1)
    t.refused("E_USAGE", "lesson", "done", "alg_001", "--rungs", "many")
    t.run("lesson", "done", "alg_001", "--worked", "w" * 500)
    t.refused("E_BAD_FILE", "lesson", "done", "alg_001", "--notes-file", t.box.path("work", "nowhere.md"))
    t.refused("E_LOCKED", "lesson", "start", "alg_030")
    t.refused("E_LOCKED", "lesson", "done", "alg_030")
    t.refused("E_UNKNOWN_CONCEPT", "lesson", "start", "alg_999")
    t.refused("E_USAGE", "lesson", "start")
    t.refused("E_USAGE", "lesson")
    t.ok("status")

    # Notes about the learner, and things the learner asked for.
    t.ok("note", "--file", t.write("Likes a worked example before any practice.", "note.txt"))
    t.ok("note", "--file", t.write({"text": "Mixes up  the   order of operations when tired."}, "note.json"))
    t.ok("note", "--file", t.write("\"A quoted string is a piece of text too.\"", "quoted.json"))
    t.ok("note", "--file", "-", stdin="Came back after a week away; start with a review.\n")
    t.ok("note", "--file", t.write("Likes a worked example before any practice.", "note.txt"))      # said again: moves up
    t.ok("note", "--file", t.write("No more than three questions at a time, please.", "pref.txt"), "--preference")
    t.ok("note", "--file", t.write("Uses $x^2$ and <b>bold</b> & `code` in notes.", "markup.txt"))
    t.ok("note", "--file", t.write("n" * 400, "limit.txt"))
    t.refused("E_NOTE_TOO_LONG", "note", "--file", t.write("n" * 401, "over.txt"))
    t.ok("note", "--file", t.write("p" * 240, "preflimit.txt"), "--preference")
    t.refused("E_NOTE_TOO_LONG", "note", "--file", t.write("p" * 241, "prefover.txt"), "--preference")
    t.refused("E_EMPTY_NOTE", "note", "--file", t.write("   \n\t ", "blank.txt"))
    t.refused("E_EMPTY_NOTE", "note", "--file", t.write({"text": ""}, "blank.json"))
    t.ok("note", "--file", t.write({"note": "Kept under another key.", "other": 1}, "otherkey.json"))
    t.ok("note", "--file", t.write({"value": "Kept under a third key."}, "thirdkey.json"))
    t.refused("E_BAD_FILE", "note", "--file", t.write({"first": "no key", "second": "that is read"}, "wrongkey.json"))
    t.run("note", "--file", t.write(["a", "list"], "list.json"))
    t.run("note", "--file", t.write("12345", "number.txt"))
    t.refused("E_BAD_FILE", "note", "--file", t.box.path("work", "nowhere.txt"))
    t.refused("E_USAGE", "note")
    for n in range(1, 25):                                                  # more notes than are kept
        t.ok("note", "--file", t.write("Observation number %d about the learner." % n, "many.txt"))
    for n in range(1, 9):
        t.ok("note", "--file", t.write("Preference number %d." % n, "manyp.txt"), "--preference")
    t.ok("status")
    t.ok("brief", "alg_001", "--for", "lesson")

    # What the learner asked to do next.
    t.ok("next")
    t.ok("next", "alg_004")
    t.ok("next", "alg_004")                                                 # asked for already
    t.ok("next", "alg_004", "--testout")
    t.ok("next", "trig_007")
    t.ok("next", "real", "number", "system")
    t.ok("next", "alg_010", "--testout")
    t.refused("E_USAGE", "next", "alg_011")                                 # five are waiting
    t.ok("next")
    t.ok("session")
    t.ok("status")
    t.refused("E_USAGE", "next", "--testout")
    t.refused("E_USAGE", "next", "alg_004", "--clear")
    t.refused("E_USAGE", "next", "--clear", "--testout")
    t.refused("E_UNKNOWN_CONCEPT", "next", "alg_999")
    t.ok("lesson", "start", "alg_001")                                      # its lesson starts: the request is met
    t.ok("next")
    t.testout("alg_010", marks=wrong(1, 2, 3))                              # a failed test-out leaves the list too
    t.ok("next")
    t.ok("next", "--clear")
    t.ok("next", "--clear")
    t.ok("next")
    t.sit("alg_001", "standard")
    t.refused("E_ALREADY_ATTEMPTED", "next", "alg_001", "--testout")
    t.ok("next", "alg_001")
    t.ok("session")
    t.ok("rebuild")


SETTINGS = [
    # (key, values that are kept, values that are refused)
    ("daily_goal_minutes", (15, 30, 45, 60), (0, 20, 61, -15, "long", "30.0", "")),
    ("new_concepts_per_session", (1, 2, 3, 5), (0, -1, 99, "many", "1.5")),
    ("days_per_week", (1, 3, 7), (0, 8, -2, "all", "5.0")),
    ("quiz_style", ("sheet", "one"), ("both", "Sheet", "")),
    ("math_style", ("latex", "plain"), ("mathml", "LaTeX")),
    ("route", ("full", "direct"), ("fast", "FULL")),
    ("tz", ("Europe/London", "America/New_York", "Asia/Kolkata", "Pacific/Auckland", "UTC"),
     ("Mars/Olympus", "europe/london", "../etc/passwd", "+02:00", "")),
    ("utc_offset_minutes", (0, 60, -480, 330, 840, -720), (841, -721, "east", "5.5")),
    ("target", ("algebra", "astrophysics", "Classical Mechanics"), ("poetry", "calc", "")),
]


@scenario("settings: every name, kept and refused", also_tz=(SECOND_TZ,))
def settings(t):
    """`set` with every setting name, every allowed value and values that are refused; the
    plan is looked at after the settings that change it."""
    t.begin("Desk")
    t.ok("status")
    for key, kept, refused in SETTINGS:
        for value in kept:
            t.ok("set", key, value)
        for value in refused:
            t.run("set", key, value)
        t.ok("status")
        t.ok("session")
    t.ok("set", "name", "--file", t.write("Maya", "name.txt"))
    t.ok("set", "name", "--file", t.write({"text": "  Maya   Okafor-Lindqvist  "}, "name.json"))
    t.ok("set", "name", "--file", "-", stdin="Maya from standard input\n")
    t.ok("set", "goal", "--file", t.write("Understand $E = mc^2$ & why <i>c</i> is a limit; \"properly\".", "goal.txt"))
    t.ok("set", "name", "--file", t.write("n" * 120, "name120.txt"))
    t.refused("E_BAD_SETTING", "set", "name", "--file", t.write("n" * 121, "name121.txt"))
    t.ok("set", "goal", "--file", t.write("g" * 240, "goal240.txt"))
    t.refused("E_BAD_SETTING", "set", "goal", "--file", t.write("g" * 241, "goal241.txt"))
    t.run("set", "name", "--file", t.write("", "empty.txt"))
    t.run("set", "goal", "--file", t.write("  \n ", "blank.txt"))
    t.ok("set", "daily_goal_minutes", "--file", t.write("45", "goalminutes.txt"))
    t.ok("set", "tz", "--file", t.write({"text": "Europe/Paris"}, "zone.json"))
    t.refused("E_USAGE", "set", "name", "Maya")
    t.refused("E_USAGE", "set", "goal", "physics")
    t.refused("E_USAGE", "set", "name")
    t.refused("E_USAGE", "set", "route", "full", "--file", t.write("direct", "both.txt"))
    t.refused("E_USAGE", "set")
    t.refused("E_BAD_SETTING", "set", "color", "blue")
    t.refused("E_BAD_SETTING", "set", "streak", 99)
    t.refused("E_BAD_SETTING", "set", "schema_version", 2)
    t.refused("E_BAD_FILE", "set", "name", "--file", t.box.path("work", "nowhere.txt"))
    t.refused("E_BAD_FILE", "set", "name", "--file", t.write({"first": "Maya", "last": "O"}, "twokeys.json"))
    t.ok("status")
    t.ok("dashboard")
    t.ok("rebuild")
