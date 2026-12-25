"""Two rules that were moved to one home each in 1.15: a request leaves the list in the save
of the quiz that met it, and an offset is not stored where a time zone decides the local day.
Each is played in one folder and then through a replay, where another device's sitting is
added on top of a newer record."""

import json

from lockkit.play import scenario
from lockkit.quizkit import wrong

from .s90_sync import linked, phone_for


def asked(t):
    """What the learner has asked to do next, as `next` lists it: [(concept, kind)]."""
    return [(item.get("id"), item.get("kind")) for item in t.ok("next").get("requests") or []]


def event_types(t):
    """The type of every event in the history of the current folder (history/YYYY-MM/<day>.jsonl)."""
    found = []
    for month in sorted(t.listdir(t.inside("history"))):
        for name in sorted(t.listdir(t.inside("history", month))):
            for line in t.read(t.inside("history", month, name)).split("\n"):
                if line.strip():
                    found.append(json.loads(line).get("type"))
    return found


@scenario("requests: met by a quiz, in the quiz's own save")
def a_request_a_quiz_meets(t):
    """A requested test-out that is passed, one that is failed, and a requested lesson whose
    concept gets its first quiz another way: each request leaves with the quiz, and no event
    of its own says so."""
    t.begin()
    t.ok("next", "alg_002", "--testout")
    t.ok("next", "alg_003")
    t.expect(asked(t) == [("alg_002", "testout"), ("alg_003", "lesson")], "two requests are waiting")
    t.ok("session")
    t.testout("alg_002")
    t.expect(asked(t) == [("alg_003", "lesson")], "the requested test-out took its request with it")
    t.ok("status")
    t.ok("session")

    # A lesson was asked for, and the concept's first quiz is a test-out instead.
    t.day(1)
    t.ok("next", "alg_005")
    t.testout("alg_003")
    t.expect(asked(t) == [("alg_005", "lesson")], "the first quiz of a concept met the request for its lesson")

    # A requested test-out that is failed has still been taken.
    t.day(2)
    t.ok("next", "alg_006", "--testout")
    t.testout("alg_006", marks=wrong(1, 2, 3, 4, 5, 6))
    t.expect(asked(t) == [("alg_005", "lesson")], "a failed test-out is not asked for again")
    t.ok("session")

    # The lesson that was asked for is started: its request leaves in the lesson's own save.
    t.day(3)
    t.learn("alg_005")
    t.expect(asked(t) == [], "nothing is waiting")
    t.expect("request_met" not in event_types(t), "no event of its own takes a request off the list")
    t.ok("status")
    t.ok("doctor")
    t.ok("rebuild")


@scenario("shared record: a replayed sitting that met a request and set an offset")
def a_replayed_request_and_offset(t):
    """A phone asks for a test-out and a lesson, takes the test-out and sets an offset, while
    the computer sets a time zone and saves first. The phone's sitting is replayed on the
    computer's record: the request its quiz met is not named, the one still waiting is named
    as not carried over, and the offset is named as not added and is not stored."""
    page, desk = linked(t)
    t.learn("alg_001")
    desk.closing()
    phone = phone_for(t, page)

    t.day(1)
    t.use("Desk", device=desk)
    desk.start()
    t.use(phone.home, device=phone)
    phone.start(slug=page.slug, root=t.box.path("phone-files"))

    t.use(phone.home, device=None)
    t.ok("next", "alg_004", "--testout")
    t.ok("next", "alg_006")
    t.testout("alg_004")
    t.expect(asked(t) == [("alg_006", "lesson")], "on the phone the test-out took its request with it")
    t.ok("set", "utc_offset_minutes", 120)

    t.use("Desk", device=None)
    t.ok("set", "tz", "America/New_York")
    t.refused("E_BAD_SETTING", "set", "utc_offset_minutes", 120)
    t.use("Desk", device=desk)
    desk.next()

    t.use(phone.home, device=phone)
    told = len(phone.said)
    phone.next()
    said = " ".join(text or "" for text in phone.said[told:])
    t.expect("Variables and Algebraic Expressions" in said and "not carried over" in said, "the request still waiting is named")
    t.expect("to test out of" not in said, "the request the test-out met is not named")
    t.expect("time zone offset could not be added" in said, "the offset is named as not added")
    status = t.ok("status")
    settings = status.get("settings") or {}
    t.expect(settings.get("tz") == "America/New_York", "the phone now holds the computer's time zone")
    t.expect(settings.get("utc_offset_minutes") != 120, "the replayed offset was not stored")
    t.expect(asked(t) == [], "a request is named to the learner, not put on the newer record's list")
    t.ok("next", "alg_006")                                                 # the learner asks again
    t.ok("sync", "status")
    t.run("sync", "sitting-file")
    phone.closing()

    t.use("Desk", device=desk)
    desk.start()
    t.ok("status")
    t.expect(asked(t) == [("alg_006", "lesson")], "the computer sees the request asked again")
    t.ok("doctor")
    t.ok("rebuild")
