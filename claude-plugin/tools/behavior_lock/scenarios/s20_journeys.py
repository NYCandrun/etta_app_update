"""Whole learners over many days: the long journeys.

Each journey is one learner followed for more than twenty study days. The tutor does what
the plan says each day (`Tutor.study`), so reviews, checks, retries, relearning, mixed
sheets and the monthly milestone all arrive when the engine decides they do.
"""

from lockkit.play import scenario
from lockkit.quizkit import choices, wrong
from lockkit.syncplay import Page

from ._common import PROJECT_DRAFT, first_open_project, steady, struggling, study_day, test_out_of, uneven


@scenario("journey: algebra from the start", weight=90)
def algebra_from_the_start(t):
    """A new learner who knows nothing yet: placement with every probe missed, then twenty-two
    study days in algebra with an uneven learner (failed quizzes, retries, relearning, mixed
    sheets, the milestone review), two and a half weeks away and the catch-up after it."""
    root = t.make_folder("Documents")
    t.use(t.box.path("Documents", "Etta"))
    t.ok("open", "--root", root, home=False)
    t.ok("init", "--goal-minutes", 30, "--days-per-week", 5, "--utc-offset", 0,
         "--profile-file", t.write({"name": "Ada", "target": "trigonometry", "interests": ["gardening"]}))
    t.ok("open", home=False, env={"ETTA_HOME": t.home})
    t.placement(marks=wrong(1, 2, 3, 4, 5, 6))
    learner = uneven("Ada")
    t.study(learner, new_limit=1)
    for n in range(1, 26):
        if n > 6 and n % 7 in (5, 6):
            continue                    # weekends off after the first week
        study_day(t, learner, n, new_limit=2)
    t.day(44)
    t.ok("open")
    t.ok("session")
    t.study(learner, new_limit=0)
    for n in (45, 46):
        study_day(t, learner, n, new_limit=2, views=(n == 46))
    t.ok("rebuild")
    t.ok("doctor")


@scenario("journey: trigonometry after testing out of algebra", weight=85)
def trigonometry_after_a_test_out(t):
    """A learner who tests out of algebra on the first day (every question naming its
    concept) and then struggles through twenty-two days of trigonometry, six days a week:
    checks of placed concepts, failed quizzes and their retries, the brake on new topics, and
    a request for what comes next."""
    t.begin("Desk", profile={"name": "Ben", "target": "precalculus"}, days_per_week=6)
    t.ok("set", "new_concepts_per_session", 3)
    capstone, passed = test_out_of(t, "algebra", marks=wrong(4), name_concepts=True)
    learner = struggling("Ben")
    t.study(learner, new_limit=1)
    for n in range(1, 26):
        if n % 7 == 6:
            continue                    # Sundays off
        study_day(t, learner, n, new_limit=2)
        if n == 9:
            # The learner asks for a particular topic next; it waits in the list of requests.
            ahead = [item["id"] for item in t.ok("session", "--tomorrow").get("queue") or []]
            if ahead:
                t.ok("next", ahead[-1])
            t.ok("next")
    t.ok("mistakes")
    t.ok("rebuild")
    t.ok("doctor")


@scenario("journey: mechanics by the direct route", weight=80)
def mechanics_by_the_direct_route(t):
    """A learner aiming at classical mechanics on the direct route: test-outs of the subjects
    beneath it (one failed and taken again the next day), then twenty study days with a time
    zone named, a move to another zone, a sitting that runs past midnight, a streak broken by
    two days off, and a project reviewed twice."""
    t.begin("Desk", profile={"name": "Caro", "goal": "understand orbits", "target": "classical_mechanics"},
            utc_offset=None, tz="America/New_York", goal_minutes=45)
    t.ok("set", "route", "direct")
    t.ok("session")
    test_out_of(t, "algebra")
    capstone, failed = test_out_of(t, "trigonometry", marks=wrong(1, 2, 3, 4, 5))
    t.refused("E_TESTOUT_LIMIT", "quiz", "new", capstone, "--kind", "testout",
              "--file", t.write(choices(t.new_sheet(), 10, transfers=2)))
    t.day(1)
    test_out_of(t, "trigonometry", marks=wrong(2))
    test_out_of(t, "precalculus")
    test_out_of(t, "single_variable_calculus", marks=wrong(7))
    learner = steady("Caro")
    project = None
    for n in range(2, 27):
        if n in (10, 11):
            continue                    # two days off: the streak breaks
        if n == 14:
            t.day(n, hour=8)
            t.ok("set", "tz", "Asia/Tokyo")
        if n == 6:
            # A late sitting: it begins before midnight in New York and ends after it.
            study_day(t, learner, 7, hour=3, minute=40, new_limit=2)
            continue
        if n == 7:
            continue
        study_day(t, learner, n, hour=22 if n < 14 else 9, new_limit=2)
        if project is None and n >= 4:
            project = first_open_project(t)
            if project:
                t.ok("project", "brief", project)
                t.ok("project", "record", project, "--file", t.write(PROJECT_DRAFT))
                t.ok("project", "record", project, "--file", t.write(dict(PROJECT_DRAFT, score=88, summary="Finished.")))
    t.ok("badges")
    t.ok("rebuild")
    t.ok("doctor")


@scenario("journey: calculus, one question at a time", weight=80)
def calculus_one_at_a_time(t):
    """A learner with fifteen minutes a day, seven days a week, who takes quizzes one question
    at a time and reads plain-text mathematics: test-outs up to calculus, then twenty-one study
    days with some shorter and longer sittings, a week streak kept and a day streak broken."""
    t.begin("Desk", profile={"name": "Dev", "target": "single_variable_calculus"}, goal_minutes=15, days_per_week=7)
    t.ok("set", "quiz_style", "one")
    t.ok("set", "math_style", "plain")
    for domain in ("algebra", "trigonometry", "precalculus"):
        test_out_of(t, domain)
    learner = uneven("Dev")
    for n in range(1, 24):
        if n in (16, 17):
            continue
        minutes = {3: 45, 8: 10, 12: 60}.get(n)
        study_day(t, learner, n, new_limit=1, minutes=minutes, domain="single_variable_calculus" if n % 5 == 0 else None)
    t.ok("forecast", "--days", 30)
    t.ok("rebuild")
    t.ok("doctor")


@scenario("journey: one record on a computer and a phone", weight=95)
def one_record_on_two_devices(t):
    """A learner who keeps a shared record: the computer's folder is linked on the first day,
    and for twenty days the learner studies on the computer and, every third day, in a chat on
    the phone. Each sitting begins by loading the record and ends by closing; every recorded
    change is saved as the tutor is told to save it."""
    t.begin("Desk", profile={"name": "Eve", "target": "trigonometry"})
    page = Page(t)
    desk = page.device("computer", home=t.home)
    phone = page.device("phone", kind="chat", choose="Eve")
    t.use("Desk", device=desk)
    desk.begin(t.ok("sync", "link", "--slug", page.slug, "--new", "--surface", "code", carry=False))
    learner = steady("Eve")
    t.study(learner, new_limit=1)
    desk.closing()
    phone_files = t.make_folder("phone-files")
    for n in range(1, 21):
        t.day(n)
        if n % 3 == 0:
            phone.start(slug=page.slug, root=phone_files)
            t.use(phone.home, device=phone)
            device = phone
        else:
            t.use("Desk", device=desk)
            desk.start()
            device = desk
        status = t.ok("status")
        if (status.get("milestone") or {}).get("due"):
            t.sheet("milestone")
        t.study(learner, new_limit=1)
        if n % 5 == 0:
            t.ok("dashboard")
            t.ok("sync", "status")
        device.closing()
    t.use("Desk", device=desk)
    t.day(21)
    desk.start()
    t.ok("status")
    t.ok("sync", "verify", carry=False)
    t.ok("rebuild")
    t.ok("doctor")
