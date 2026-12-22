"""Projects: the list, the brief, and the tutor's evaluations."""

from lockkit.play import scenario
from lockkit.quizkit import wrong

from ._common import PROJECT_DRAFT, test_out_of

GOOD = {"score": 88, "summary": "The model is set up well and the answer is checked against the data.",
        "strengths": ["states the assumptions", "checks the units"], "improvements": ["label the axes"],
        "next_steps": ["try a second data set"], "files": ["/home/learner/work/report.md", "C:\\Users\\me\\plot.png"],
        "corrections": [{"where": "line 12", "wrong": "v = 3 m", "right": "v = 3 m/s"}],
        "patterns": [{"concept_id": "alg_010", "pattern": "drops the units", "note": "twice in the write-up"}]}


def bad_results():
    """(what is wrong, the result file's content) for each fault a project result can have."""
    return [
        ("not an object", [GOOD]),
        ("no score", dict(GOOD, score=None)),
        ("a score in words", dict(GOOD, score="high")),
        ("a score above 100", dict(GOOD, score=140)),
        ("a score below 0", dict(GOOD, score=-5)),
        ("a score that looks like a fraction", dict(GOOD, score=0.82)),
        ("a score that is true", dict(GOOD, score=True)),
        ("no summary", dict(GOOD, summary="  ")),
        ("strengths that are not a list", dict(GOOD, strengths="clear")),
        ("improvements with a number in", dict(GOOD, improvements=["one", 2])),
        ("files that are not text", dict(GOOD, files=[{"name": "a"}])),
        ("too many strengths", dict(GOOD, strengths=["strength %d" % n for n in range(1, 40)])),
        ("next steps that are not a list", dict(GOOD, next_steps="more")),
        ("too many next steps", dict(GOOD, next_steps=["step %d" % n for n in range(1, 30)])),
        ("corrections that are not a list", dict(GOOD, corrections="none")),
        ("a correction that is not an object", dict(GOOD, corrections=["x"])),
        ("a correction without the right answer", dict(GOOD, corrections=[{"where": "a", "wrong": "b"}])),
        ("a correction with a number in", dict(GOOD, corrections=[{"where": 1, "wrong": "b", "right": "c"}])),
        ("too many corrections", dict(GOOD, corrections=[{"wrong": "w%d" % n, "right": "r%d" % n} for n in range(40)])),
        ("patterns that are not a list", dict(GOOD, patterns={"concept_id": "alg_010"})),
        ("a pattern that is not an object", dict(GOOD, patterns=["drops units"])),
        ("a pattern on an unknown concept", dict(GOOD, patterns=[{"concept_id": "alg_999", "pattern": "x"}])),
        ("a pattern without a name", dict(GOOD, patterns=[{"concept_id": "alg_010", "pattern": " "}])),
        ("everything wrong at once", {"score": "?", "strengths": 1, "corrections": [1], "patterns": [1], "next_steps": 1}),
    ]


@scenario("projects: list, brief and evaluations")
def projects(t):
    """A learner who tests out of algebra and so opens the first projects: the lists, the
    briefs, a failed and a passed evaluation, several reviews in one day, and results and
    project ids that are refused."""
    t.begin("Desk", profile={"name": "Noor"})
    t.ok("project", "list")
    listing = t.ok("project", "list", "--all")
    locked = [item["id"] for item in listing.get("projects") or [] if item.get("status") == "locked"]
    if not t.expect(locked, "every project is locked at the start"):
        return
    t.refused("E_PROJECT_LOCKED", "project", "brief", locked[0])
    t.refused("E_PROJECT_LOCKED", "project", "record", locked[0], "--file", t.write(GOOD))
    t.refused("E_UNKNOWN_PROJECT", "project", "brief", "proj_nothing")
    t.refused("E_UNKNOWN_PROJECT", "project", "record", "proj_nothing", "--file", t.write(GOOD))
    t.refused("E_USAGE", "project")
    t.refused("E_USAGE", "project", "brief")
    t.refused("E_USAGE", "project", "record", locked[0])

    test_out_of(t, "algebra", marks=wrong(3))
    listing = t.ok("project", "list")
    t.ok("project", "list", "--all")
    open_now = [item["id"] for item in listing.get("projects") or [] if item.get("status") == "available"]
    if not t.expect(open_now, "a project opened after the test-out"):
        return
    first = open_now[0]
    t.ok("project", "brief", first)
    t.ok("project", "brief", first)                                         # again: the same brief
    for what, content in bad_results():
        t.refused("E_BAD_RESULT", "project", "record", first, "--file", t.write(content, "result%03d.json" % (t.files + 1)))
    t.refused("E_BAD_FILE", "project", "record", first, "--file", t.write("{broken", "broken.json"))
    t.refused("E_BAD_FILE", "project", "record", first, "--file", t.box.path("work", "nowhere.json"))
    t.ok("project", "list")                                                 # nothing was recorded so far

    # A first draft that does not pass, then three more reviews the same day.
    t.ok("project", "record", first, "--file", t.write(PROJECT_DRAFT))
    t.ok("project", "list")
    t.ok("project", "record", first, "--file", t.write(dict(PROJECT_DRAFT, score=69.4, summary="Closer.")))
    t.ok("project", "record", first, "--file", t.write(dict(GOOD, score=69.5)))
    t.ok("project", "record", first, "--file", t.write(GOOD))
    t.ok("project", "record", first, "--file", "-", stdin='{"score": 100, "summary": "Polished."}')
    t.ok("project", "list")
    t.ok("project", "brief", first)
    t.ok("status")
    t.ok("mistakes")
    t.ok("badges")
    t.ok("dashboard")

    # The next day: a pass that is followed by a weaker review, and a second project.
    t.day(1)
    t.ok("project", "record", first, "--file", t.write(dict(PROJECT_DRAFT, score=40, summary="A weaker rewrite.")))
    t.ok("project", "list")
    if len(open_now) > 1:
        second = open_now[1]
        t.ok("project", "brief", second)
        t.ok("project", "record", second, "--file", t.write(dict(GOOD, score=70, files=[], patterns=[])))
        t.ok("project", "record", second, "--file", t.write({"score": 0, "summary": "Nothing was handed in."}))
    t.ok("project", "list", "--all")
    t.ok("progress")
    t.ok("badges")
    t.ok("dashboard")
    t.ok("doctor")
    t.ok("rebuild")
