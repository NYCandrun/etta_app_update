"""What the learner asked to do next: the short list the `next` command keeps.

state["requests"] is [{"id", "kind": "lesson" or "testout", "date"}], in the order asked. A lesson wanted
without its prerequisites also has "skip_prerequisites": true.
`drop` and `drop_met` change only the state; the caller saves it.
"""

from . import constants as C
from . import session, store
from .errors import EttaError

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
    """Whether this is a test-out request whose concept has since been quizzed. A stored list can still
    hold one."""
    return request.get("kind") == "testout" and store.row(state, request.get("id"))["attempts"] > 0


def _waiting(state):
    return [item for item in state.get("requests") or []
            if isinstance(item, dict) and not spent(state, item)]


def add(home, state, cur, cid, kind, today, now, skip_prerequisites=False):
    """Put a request on the list and save it. A lesson and a test-out on one concept replace each other."""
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
    """Empty the list, or take off only the requests on `cid`."""
    waiting = _waiting(state)
    state["requests"] = [item for item in waiting if cid is not None and item.get("id") != cid]
    cleared = len(waiting) - len(state["requests"])
    saved = store.commit(home, state, "requests_cleared", {"n": cleared}, now)
    return {"cleared": cleared, "requests": entries(state, cur, today),
            "dirty": saved["dirty"], "removed": saved["removed"]}


def drop(state, cid, kind):
    """Take a request off the list. Returns whether there was one."""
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
    """The concepts with a request and no recorded quiz yet. Call this before grading a quiz, for `drop_met`."""
    return [item.get("id") for item in state.get("requests") or []
            if isinstance(item, dict) and cur.has(item.get("id"))
            and store.row(state, item["id"])["attempts"] == 0]


def drop_met(state, cur, before, taken=None):
    """Take the requests that the quiz just graded has met off the list, and return them. `before` is what
    `unquizzed` returned before the grading, and `taken` the concept of a test-out just taken, or None. A
    lesson asked for on a concept already quizzed stays on the list after a review."""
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
