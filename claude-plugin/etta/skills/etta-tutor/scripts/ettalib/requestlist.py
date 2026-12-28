"""What the learner asked to do next: the short list the `next` command keeps.

The list is state["requests"]: [{"id", "kind": "lesson" or "testout", "date"}], in the order asked. A lesson
the learner wants whether or not they hold what it rests on also has "skip_prerequisites": true, and is then
open to them (session._View.wanted_now).
session.py serves it before course order; this module owns what goes on it and what takes a request
off.

A lesson's request is met when the lesson starts, or is finished without a start, or when the concept
is placed or gets its first quiz another way. A test-out's request is met when the test-out is taken, pass or fail,
or when the concept is quizzed another way. A request to be taught a concept that has already been
quizzed outlives its reviews, and leaves when that lesson starts or is finished.

A request that is met leaves the list in the save of the command that met it: `drop` and `drop_met`
change only the state.
"""

from . import constants as C
from . import session, store
from .errors import EttaError

# Why the plan does not serve a request, by its kind (session.request_standing).
NOT_PLANNED = {
    "testout": "its lesson has begun, so the plan continues the lesson; quiz new still takes the test-out "
               "until the concept's first quiz is recorded",
    "lesson": "it has been quizzed or placed, so the plan does not bring its lesson: offer it yourself as "
              "the sitting starts; lesson start teaches it again and takes the request off the list",
}


def entries(state, cur, today):
    out = []
    for request in state.get("requests") or []:
        if not isinstance(request, dict) or not cur.has(request.get("id")) or spent(state, request):
            continue
        cid = request["id"]
        entry = {"id": cid, "title": cur.meta(cid)["title"], "kind": request.get("kind"),
                 "date": request.get("date")}
        entry.update(_standing(state, cur, request, today))
        out.append(entry)
    return out


def _standing(state, cur, request, today):
    """Where one request stands. "needs" is the subjects a test-out lies outside of, or the concepts
    a lesson waits for; "checks" is the placed prerequisites the plan checks before the lesson."""
    testout = request.get("kind") == "testout"
    standing, ids = session.request_standing(state, cur, request, today)
    if standing == "locked" and testout:
        names = {item["domain"]: item["display_name"] for item in cur.domains()}
        return {"standing": standing, "needs": [names.get(domain, domain) for domain in ids]}
    if standing == "locked":
        return {"standing": standing, "needs": [cur.meta(pid)["title"] for pid in ids]}
    if standing == "waiting for its check":
        return {"standing": standing, "checks": [cur.meta(pid)["title"] for pid in ids]}
    opens = session.testout_waits(state, cur, request["id"], today) if testout else None
    if opens:
        return {"standing": session.NOT_IN_PLAN, "why": "a test-out on it is closed until %s" % opens}
    if standing == session.NOT_IN_PLAN:
        return {"standing": standing, "why": NOT_PLANNED["testout" if testout else "lesson"]}
    return {"standing": standing}


def spent(state, request):
    """Whether this is a test-out request whose concept has since been quizzed. A quiz's own save
    takes such a request off (`drop_met`); one that a stored list holds all the same is not listed
    or counted, and goes at the next change to the list."""
    return request.get("kind") == "testout" and store.row(state, request.get("id"))["attempts"] > 0


def _waiting(state):
    return [item for item in state.get("requests") or []
            if isinstance(item, dict) and not spent(state, item)]


def add(home, state, cur, cid, kind, today, now, skip_prerequisites=False):
    """`next <concept>`: put a request on the list and save it as one "request" event. One asked for
    already saves nothing, and a test-out takes the place of a lesson on the same concept, or a lesson of a
    test-out: the last word counts. Refused: a test-out on a concept already quizzed (E_ALREADY_ATTEMPTED),
    and one more than constants.REQUESTS_KEPT (E_USAGE)."""
    requests = _waiting(state)
    if any(item.get("id") == cid and item.get("kind") == kind
           and bool(item.get("skip_prerequisites")) == skip_prerequisites for item in requests):
        return {"added": False, "requests": entries(state, cur, today)}
    if kind == "testout" and store.row(state, cid)["attempts"] > 0:
        raise EttaError("E_ALREADY_ATTEMPTED",
                        "%s has already been quizzed, so there is nothing to test out of." % cur.meta(cid)["title"],
                        "Ask for its lesson instead (next %s), or take its review when the plan holds it." % cid)
    requests = [item for item in requests if item.get("id") != cid]
    if len(requests) >= C.REQUESTS_KEPT:
        raise EttaError("E_USAGE",
                        "%d requests are already waiting; at most %d are kept." % (len(requests), C.REQUESTS_KEPT),
                        "Take one of them first, or take one off with next <concept> --clear. "
                        "Nothing was changed.")
    entry = {"id": cid, "kind": kind, "date": today.isoformat()}
    if skip_prerequisites:
        entry["skip_prerequisites"] = True
    state["requests"] = requests + [entry]
    saved = store.commit(home, state, "request", dict(entry), now)
    return {"added": True, "requests": entries(state, cur, today),
            "dirty": saved["dirty"], "removed": saved["removed"]}


def clear(home, state, cur, today, now, cid=None):
    """`next --clear`: empty the list, or take off only what was asked for on `cid`. One "requests_cleared"
    event."""
    waiting = _waiting(state)
    state["requests"] = [item for item in waiting if cid is not None and item.get("id") != cid]
    cleared = len(waiting) - len(state["requests"])
    saved = store.commit(home, state, "requests_cleared", {"n": cleared}, now)
    return {"cleared": cleared, "requests": entries(state, cur, today),
            "dirty": saved["dirty"], "removed": saved["removed"]}


def drop(state, cid, kind):
    """Take the request for this lesson or test-out off the list. Returns whether there was one."""
    requests = state.get("requests")
    if not isinstance(requests, list):
        return False
    kept = [item for item in requests
            if not (isinstance(item, dict) and item.get("id") == cid and item.get("kind") == kind)]
    if len(kept) == len(requests):
        return False
    state["requests"] = kept
    return True


def unquizzed(state, cur):
    """The concepts with a request that have no recorded quiz yet. Taken before a quiz is graded, so
    that `drop_met` can tell a concept's first quiz from a later one."""
    return [item.get("id") for item in state.get("requests") or []
            if isinstance(item, dict) and cur.has(item.get("id"))
            and store.row(state, item["id"])["attempts"] == 0]


def drop_met(state, cur, before, taken=None):
    """Take off the list the requests a quiz just graded has met, and return them. `before` is what
    `unquizzed` gave before the grading, and `taken` the concept of a test-out just sat, or None."""
    met = []
    for item in state.get("requests") or []:
        if not isinstance(item, dict) or not cur.has(item.get("id")):
            continue
        cid, kind = item["id"], item.get("kind")
        quizzed = store.row(state, cid)["attempts"] > 0
        if (quizzed or cid == taken) if kind == "testout" else (quizzed and cid in before):
            if {"id": cid, "kind": kind} not in met:
                met.append({"id": cid, "kind": kind})
    for item in met:
        drop(state, item["id"], item["kind"])
    return met
