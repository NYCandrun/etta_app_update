"""Pieces several scenario files share."""

from lockkit.quizkit import Learner

WEEKLY_VIEWS = (("progress",), ("badges",), ("forecast",), ("mistakes",), ("dashboard",), ("project", "list"))


def study_day(t, learner, n, new_limit=2, hour=15, minute=0, mixed=True, views=None, domain=None, minutes=None,
              milestone=True):
    """One day of study: move to day `n`, look at the status, take the milestone review if
    it is due, work through the plan, and on every seventh day look at the views a learner
    asks for. Returns what `study` returns."""
    t.day(n, hour=hour, minute=minute)
    status = t.ok("status")
    if milestone and (status.get("milestone") or {}).get("due"):
        t.sheet("milestone", marks_for=lambda cid, ids: learner.marks_for_share(t, cid, ids))
    done = t.study(learner, new_limit=new_limit, mixed=mixed, domain=domain, minutes=minutes)
    if views if views is not None else n % 7 == 6:
        for words in WEEKLY_VIEWS:
            t.ok(*words)
        t.ok("session", "--tomorrow")
    return done


def capstone_of(t, domain):
    """The id of a subject's capstone, and the ids of all its concepts, from `outline`."""
    outline = t.ok("outline", domain)
    capstone, every = None, []
    for module in outline.get("modules") or []:
        for concept in module["concepts"]:
            every.append(concept["id"])
            if concept.get("kind") == "capstone":
                capstone = concept["id"]
    return capstone, every


def test_out_of(t, domain, marks=None, name_concepts=False):
    """A test-out on a subject's capstone. With `name_concepts` every question names the
    concept it tests, spread over the subject."""
    capstone, every = capstone_of(t, domain)
    spread = every[::max(1, len(every) // 10)][:10] if name_concepts else None
    return capstone, t.testout(capstone, marks=marks, concept_ids=spread)


def first_open_project(t):
    listing = t.ok("project", "list")
    for item in listing.get("projects") or []:
        if item.get("status") == "available":
            return item["id"]
    return None


def steady(name):
    """A learner who gets most things right."""
    return Learner(name, skill=0.94)


def uneven(name):
    """A learner who finds a third of the concepts hard at first and needs the retries."""
    return Learner(name, skill=0.9, hard_share=0.34, hard_skill=0.45, gain=0.25, felt_every=5)


def struggling(name):
    """A learner who passes about half of the time on most concepts."""
    return Learner(name, skill=0.82, hard_share=0.6, hard_skill=0.5, gain=0.12, felt_every=4)


PROJECT_DRAFT = {"score": 55, "summary": "A first draft.", "strengths": ["clear set-up"],
                 "improvements": ["finish the algebra"], "next_steps": ["check units"],
                 "corrections": [{"where": "step 2", "wrong": "x = 3", "right": "x = -3"}]}
