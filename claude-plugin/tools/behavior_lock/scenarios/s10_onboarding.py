"""Finding or making a learner's folder, the first settings, and placement."""

from lockkit.play import SECOND_TZ, scenario
from lockkit.quizkit import wrong

from ._common import steady


@scenario("open: where the engine looks for a folder", also_tz=(SECOND_TZ,))
def open_looks_for_a_folder(t):
    """`open` with nothing to find, with roots, with $ETTA_HOME, from the current folder,
    with ~/Etta, with several folders to choose from, and with a root that is no folder."""
    documents = t.make_folder("Documents")
    other = t.make_folder("Other")
    t.ok("open", home=False)                                         # nothing anywhere
    t.ok("open", "--root", documents, home=False)                    # nothing: a folder is suggested
    t.ok("open", "--root", documents, "--root", other, home=False)
    t.refused("E_NO_FOLDER", "open", "--root", t.box.path("Missing"), home=False)
    t.refused("E_NO_HOME", "status", home=False)
    t.refused("E_NO_HOME", "status", home=t.box.path("Documents", "Etta"))
    t.refused("E_NO_HOME", "session", home=documents)
    first = t.box.path("Documents", "Etta")
    t.ok("init", home=first)
    t.ok("open", "--root", documents, home=False)                    # found: its status, a first run
    t.ok("open", "--root", other, "--root", documents, home=False)
    t.ok("open", home=documents)                                     # --home may name the folder above
    t.ok("status", home=documents)
    t.ok("open", home=False, env={"ETTA_HOME": first})
    t.ok("open", home=False, env={"ETTA_HOME": documents})
    t.ok("open", home=False, cwd=documents)                          # the current folder holds Etta
    t.ok("open", home=False, cwd=first)
    t.ok("open", home=False)                                         # not found from the work folder
    second = t.box.path("Other", "Etta")
    t.ok("init", "--goal-minutes", 45, home=second)
    t.ok("open", "--root", documents, "--root", other, home=False)   # two: the learner has to choose
    t.ok("open", "--root", t.box.root, home=False)                   # one level of subfolders is not enough here
    at_home = t.box.path("userhome", "Etta")
    t.ok("init", "--goal-minutes", 15, home=at_home)
    t.ok("open", home=False)                                         # ~/Etta
    t.ok("open", home=at_home, late=True)                            # --home and --now after the command
    t.ok("status", home=first, late=True)


@scenario("init: every option and every refusal")
def init_options_and_refusals(t):
    """`init` with each option, a profile file of every shape, and each way it is refused."""
    t.refused("E_USAGE", "init", home=False)
    made = []

    def folder():
        """A folder name not used yet."""
        made.append(None)
        return t.box.path("Homes", "h%02d" % len(made), "Etta")

    for options in (
            [],
            ["--goal-minutes", 15],
            ["--goal-minutes", 60, "--days-per-week", 7],
            ["--days-per-week", 1, "--utc-offset", -300],
            ["--utc-offset", 840],
            ["--tz", "Europe/London"],
            ["--tz", "America/New_York", "--utc-offset", 60],
            ["--tz", "Mars/Olympus", "--utc-offset", 120],          # an unknown zone with an offset: a warning
    ):
        t.ok("init", *options, home=folder())
    for profile in (
            {},
            {"name": "Sam"},
            {"name": "Sam", "goal": "physics for a degree", "target": "astrophysics", "interests": ["cycling", "chess"]},
            {"name": "  Sam  ", "target": "Linear Algebra", "interests": ["one", "", "  ", 3, "five", "six", "seven", "eight"]},
            {"name": None, "goal": "none", "target": "", "interests": "cycling"},
            {"unknown_key": 1, "name": "N\u00e9e Zo\u00eb \u6570\u5b66"},
    ):
        t.ok("init", "--profile-file", t.write(profile), home=folder())
    t.ok("init", "--profile-file", t.write("\ufeff{\"name\": \"With a byte order mark\"}", "bom.json"), home=folder())
    t.ok("init", "--profile-file", "-", home=folder(), stdin=b'{"name": "From standard input"}')
    for code, options in (
            ("E_BAD_SETTING", ["--goal-minutes", 20]),
            ("E_BAD_SETTING", ["--days-per-week", 0]),
            ("E_BAD_SETTING", ["--days-per-week", 8]),
            ("E_BAD_SETTING", ["--utc-offset", 900]),
            ("E_BAD_SETTING", ["--tz", "Mars/Olympus"]),
            ("E_USAGE", ["--goal-minutes", "thirty"]),
            ("E_USAGE", ["--no-such-option"]),
            ("E_BAD_FILE", ["--profile-file", t.box.path("work", "missing.json")]),
            ("E_BAD_FILE", ["--profile-file", t.write("{not json", "broken.json")]),
            ("E_BAD_FILE", ["--profile-file", t.write([1, 2], "list.json")]),
            ("E_BAD_FILE", ["--profile-file", t.write(b"\xff\xfe\x00bad bytes", "bytes.json")]),
            ("E_UNKNOWN_DOMAIN", ["--profile-file", t.write({"target": "alchemy"})]),
            ("E_BAD_SETTING", ["--profile-file", t.write({"name": "x" * 121})]),
            ("E_BAD_SETTING", ["--profile-file", t.write({"goal": "y" * 241})]),
            ("E_BAD_SETTING", ["--profile-file", t.write({"interests": ["z" * 121]})]),
    ):
        t.refused(code, "init", *options, home=folder())
    again = t.box.path("Homes", "h01", "Etta")
    t.refused("E_ALREADY_INITIALIZED", "init", home=again)
    t.ok("init", home=t.box.path("Homes", "h01"))            # the folder above an Etta home is a folder like any other
    t.ok("open", "--root", t.box.path("Homes", "h01"), home=False)
    # A folder that holds something else is still a place for a new home.
    t.put(t.box.path("Homes", "busy", "notes.txt"), "the learner's own file\n")
    t.ok("init", home=t.box.path("Homes", "busy"))
    # A file where the folder should be.
    t.put(t.box.path("Homes", "a-file"), "not a folder\n")
    t.run("init", home=t.box.path("Homes", "a-file"))
    t.run("init", home=t.box.path("Homes", "a-file", "Etta"))


@scenario("the clock: --now in every form")
def the_clock(t):
    """`--now` as the engine accepts it and as it refuses it, and a command with no --now."""
    t.begin("Desk")
    for text in ("2031-03-04T15:00:00Z", "2031-03-04T15:00:00+00:00", "2031-03-04T23:30:00-05:00",
                 "2031-03-05 08:00:00", "2031-03-05T08:00", "2031-03-05"):
        t.run("status", now=text)
    for text in ("yesterday", "2031-13-01T00:00:00Z", "1899-12-31T23:59:59Z", "9001-01-01T00:00:00Z", "T", "2031-03-05T25:00:00Z"):
        t.refused("E_USAGE", "status", now=text)
    t.refused("E_USAGE", "status", "--now")
    t.refused("E_USAGE", home=False, now=False)
    t.refused("E_USAGE", "bogus")
    t.refused("E_USAGE", "quiz")
    t.refused("E_USAGE", "quiz", "bogus")
    t.refused("E_USAGE", "status", "extra")
    t.refused("E_USAGE", "brief", "alg_001")
    t.refused("E_USAGE", "session", "--minutes", "many")
    t.refused("E_USAGE", "session", "--minutes", 0)
    t.run("--help", home=False, now=False)
    t.run("quiz", "--help", home=False, now=False)
    t.run("-h", home=False, now=False)


@scenario("placement: every probe missed")
def placement_all_missed(t):
    """Nothing is placed; the course starts at the top; a second placement is refused."""
    t.begin("Desk", place=True)
    t.ok("status")
    t.placement(marks=wrong(1, 2, 3, 4, 5, 6))
    t.ok("status")
    t.ok("session")
    t.refused("E_ALREADY_PLACED", "placement", "skip")
    t.ok("placement", "probes")
    t.refused("E_ALREADY_PLACED", "quiz", "new", "--kind", "placement", "--file", t.write([]))


@scenario("placement: two rungs right, one probe left blank")
def placement_some_placed(t):
    """The first two probes right, the third left blank, the rest wrong: some concepts are
    placed, and the plan begins with the check of a placed prerequisite."""
    t.begin("Desk", place=True, profile={"name": "Fay"})
    placed = t.placement(marks={"q3": "blank", "q4": "wrong", "q5": "slip", "q6": "wrong"})
    t.ok("status")
    plan = t.ok("session")
    t.ok("progress")
    t.ok("outline", "algebra")
    t.ok("dashboard")
    learner = steady("Fay")
    t.study(learner, new_limit=1)
    t.day(1)
    t.study(learner, new_limit=1)
    t.ok("rebuild")


@scenario("placement: every probe right, then the check passes")
def placement_all_right(t):
    """Everything the probes can place is placed; the first check confirms its concept, and
    a second check of the same concept is refused."""
    t.begin("Desk", place=True)
    placed = t.placement()
    check = placed.get("check") or {}
    t.ok("session")
    t.ok("status")
    t.ok("dashboard")
    if t.expect(check.get("id"), "a check comes first"):
        t.check(check["id"], before=check.get("for"))
        t.refused("E_NOT_PLACED", "quiz", "new", check["id"], "--kind", "check",
                  "--file", t.write([]))
    t.ok("session")
    t.ok("progress")
    t.ok("project", "list")
    t.ok("rebuild")


@scenario("placement: every probe right, then the check fails")
def placement_then_a_failed_check(t):
    """The check of a placed concept goes badly: what builds on it is locked again, and the
    concept comes back to be learned."""
    t.begin("Desk", place=True)
    placed = t.placement()
    check = placed.get("check") or {}
    if t.expect(check.get("id"), "a check comes first"):
        t.check(check["id"], marks=wrong(1, 2, 3, 4), before=check.get("for"))
    t.ok("session")
    t.ok("status")
    learner = steady("checked")
    t.day(1)
    t.study(learner, new_limit=1)
    t.day(2)
    t.study(learner, new_limit=1)
    t.ok("rebuild")


@scenario("placement: taken some days after skipping it")
def placement_later(t):
    """Skip, study one concept, then take the placement after all: it only adds."""
    t.begin("Desk")
    t.day(3)
    t.learn("alg_001")
    placed = t.placement(marks=wrong(6))
    t.ok("status")
    t.refused("E_ALREADY_PLACED", "placement", "skip")
    t.ok("session")
    t.ok("rebuild")
