"""What the learner asked to do next: the short list the `next` command keeps.

The list is state["requests"]: [{"id", "kind": "lesson" or "testout", "date"}], in the order
asked. The plan serves these before course order (session.py reads the list and says where
each request stands); this module owns what goes on the list and what takes a request off it.

  add       `next <concept>` (a lesson) or `next <concept> --testout`: one "request" event
  clear     `next --clear`: one "requests_cleared" event
  entries   the list as the tutor reads it, each request with its title and standing
  drop      take one request off the list in memory, for the command that met it:
            lessons.start for a lesson's request, in its own save
  unquizzed and drop_met
            what a recorded quiz does to the list, in the quiz's own save (quizflow)

A request leaves the list when it is met: a lesson's request when the lesson starts, or when
the concept gets its first quiz another way; a test-out's request when the test-out is taken,
pass or fail, or when the concept is quizzed another way, since then there is nothing left to
test out of. A request to be taught a concept that has already been quizzed outlives its
reviews, and leaves when that lesson starts.

What a reviewer should hold this module to:
  - at most constants.REQUESTS_KEPT requests wait, and one over that is refused, never
    dropped from the other end;
  - a request never leaves the list in a save of its own: the command that met it (lesson
    start, quiz record) saves the list with its one event;
  - a spent request (`spent`) is not listed and not counted, whatever the stored list holds.

Reading order: `entries` with `_standing`, `spent`, `add` and `clear`, then `drop`,
`unquizzed` and `drop_met`.
"""

from . import constants as C
from . import session, store
from .errors import EttaError

# Why the plan does not serve a request, by its kind (session.request_standing).
NOT_PLANNED = {
    "testout": "its lesson has begun, so the plan continues the lesson; quiz new still takes the test-out "
               "until the concept's first quiz is recorded",
    "lesson": "it has been quizzed or placed, so the plan brings it back as a review or a check, not as a "
              "new lesson; lesson start teaches it again and takes the request off the list",
}


def entries(state, cur, today):
    """The lessons and test-outs the learner asked to do next (`next`), in order, each with
    its title, kind, date and standing: "open"; "locked", with the titles it needs;
    "waiting for its check" (a placed prerequisite is checked first; the plan holds it); or
    "not in the plan", with why. A spent request (`spent`) is left out."""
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
    """Where one request stands, by session.request_standing: {"standing": "open"};
    {"standing": "locked", "needs": [...]}, naming the subjects a test-out lies outside of or
    the concepts a lesson waits for; {"standing": "waiting for its check", "checks": [...]}
    for a lesson whose placed prerequisites the plan would still check first; or
    {"standing": "not in the plan", "why": ...} for a request the plan does not serve."""
    testout = request.get("kind") == "testout"
    standing, ids = session.request_standing(state, cur, request, today)
    if standing == "locked" and testout:
        names = {item["domain"]: item["display_name"] for item in cur.domains()}
        return {"standing": standing, "needs": [names.get(domain, domain) for domain in ids]}
    if standing == "locked":
        return {"standing": standing, "needs": [cur.meta(pid)["title"] for pid in ids]}
    if standing == "waiting for its check":
        return {"standing": standing, "checks": [cur.meta(pid)["title"] for pid in ids]}
    if standing == session.NOT_IN_PLAN:
        return {"standing": standing, "why": NOT_PLANNED["testout" if testout else "lesson"]}
    return {"standing": standing}


def spent(state, request):
    """A test-out request whose concept has since been quizzed: there is nothing left to
    test out of. It is not listed, not counted among the REQUESTS_KEPT, and leaves the
    stored list at the next change to it. A quiz's own save takes such a request off
    (`drop_met`); this is for a stored list that holds one all the same."""
    return request.get("kind") == "testout" and store.row(state, request.get("id"))["attempts"] > 0


def _waiting(state):
    """The stored requests that still count: every entry but a spent one."""
    return [item for item in state.get("requests") or []
            if isinstance(item, dict) and not spent(state, item)]


def add(home, state, cur, cid, kind, today, now):
    """`next <concept>`: put a request for the concept's lesson, or for a test-out on it
    (`kind` "testout"), on the list and save it. The reply is {"added": True, "requests",
    "dirty", "removed"}, or {"added": False, "requests"} for one asked for already, which
    saves nothing. Refused: a test-out on a concept already quizzed (E_ALREADY_ATTEMPTED), and
    one more than constants.REQUESTS_KEPT (E_USAGE)."""
    requests = _waiting(state)
    if any(item.get("id") == cid and item.get("kind") == kind for item in requests):
        return {"added": False, "requests": entries(state, cur, today)}   # asked for already
    if kind == "testout" and store.row(state, cid)["attempts"] > 0:
        raise EttaError("E_ALREADY_ATTEMPTED",
                        "%s has already been quizzed, so there is nothing to test out of." % cur.meta(cid)["title"],
                        "Ask for its lesson instead (next %s), or take its review when the plan holds it." % cid)
    if len(requests) >= C.REQUESTS_KEPT:
        raise EttaError("E_USAGE",
                        "%d requests are already waiting; at most %d are kept." % (len(requests), C.REQUESTS_KEPT),
                        "Take one of them first, or start the list again with next --clear "
                        "and ask for the ones that matter most. Nothing was changed.")
    entry = {"id": cid, "kind": kind, "date": today.isoformat()}
    state["requests"] = requests + [entry]
    saved = store.commit(home, state, "request", dict(entry), now)
    return {"added": True, "requests": entries(state, cur, today),
            "dirty": saved["dirty"], "removed": saved["removed"]}


def clear(home, state, now):
    """`next --clear`: empty the list and save it. The reply is {"cleared": how many waited,
    "requests": [], "dirty", "removed"}."""
    waited = len(_waiting(state))
    state["requests"] = []
    saved = store.commit(home, state, "requests_cleared", {"n": waited}, now)
    return {"cleared": waited, "requests": [], "dirty": saved["dirty"], "removed": saved["removed"]}


def drop(state, cid, kind):
    """Take the learner's request for this lesson or test-out off the list once it is met.
    Changes `state` only; returns True when there was one."""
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
    """The concepts with a request that have no recorded quiz yet. quizflow takes this before
    it grades a quiz, so that `drop_met` can tell a concept's first quiz from a later one."""
    return [item.get("id") for item in state.get("requests") or []
            if isinstance(item, dict) and cur.has(item.get("id"))
            and store.row(state, item["id"])["attempts"] == 0]


def drop_met(state, cur, before, taken=None):
    """Take off the list the requests a quiz just graded has met. Changes `state` only, for
    the quiz's own save; returns them, each as {"id", "kind"}.

    A test-out request is met once its concept has a recorded quiz or its test-out was taken,
    pass or fail (`taken`: the concept of a test-out just sat, or None). A lesson request is
    met when the quiz was the concept's first (`before`: what `unquizzed` gave before the
    grading), so that a request to be taught a concept again outlives its reviews."""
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
