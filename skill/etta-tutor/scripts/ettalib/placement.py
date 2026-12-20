"""First-run placement: decide where a new learner starts.

The tutor asks one question per probe concept (data/placement.json). The
answers are turned into "seeds": concepts marked as already known, so the
learner does not have to begin at the first page of algebra.

  ladder  probes in rising order. Each one passed, with every earlier one also
          passed, seeds the modules listed for it, the probe and everything
          the probe depends on.
  side    probes outside the ladder (trigonometry, precalculus). One answered
          correctly counts only when the learner reached its `min_rung` on the
          ladder; it seeds the probe and everything the probe depends on.

A seed is a placement decision, not a quiz result: the concept keeps
attempts == 0, is shown as "Placed (unverified)", is never queued and does not
fade until the learner really attempts it.
"""

import json
import os

from . import clock
from . import constants as C
from . import curriculum, session, store
from .errors import EttaError

PLACEMENT_FILE = "placement.json"   # sits beside the curriculum folder in data/


def probes(cur):
    """The probe concepts in asking order, each with what the tutor needs to write one question."""
    plan = _plan(cur)
    out = []
    for step in plan["ladder"] + plan["side"]:
        concept = cur.concept(step["probe"])
        out.append({"id": concept["id"], "title": concept["title"],
                    "domain": concept["domain"], "tier": concept["tier"],
                    "objectives": concept["learning_objectives"]})
    return out


def apply_result(home, state, cur, results, now):
    """Seed the learner from the placement answers and finish onboarding.

    `results` is [{"concept_id", "correct"}], one per probe. A probe that is
    missing, or answered both right and wrong, counts as wrong.
    """
    _refuse_if_placed(state)
    plan = _plan(cur)
    today = clock.today(state.get("settings"), now)

    answered = {}
    for result in results or []:
        if not isinstance(result, dict):
            continue
        probe = result.get("concept_id")
        answered[probe] = bool(result.get("correct")) and answered.get(probe, True)

    rung = 0
    for step in plan["ladder"]:
        if not answered.get(step["probe"]):
            break
        rung += 1

    seeds = set()
    for step in plan["ladder"][:rung]:
        seeds.update(_seeds_for(cur, step))
    for step in plan["side"]:
        if answered.get(step["probe"]) and rung >= step["min_rung"]:
            seeds.update(_seeds_for(cur, step))
    seeded = _seed(state, cur, seeds, today)

    probe_ids = [step["probe"] for step in plan["ladder"] + plan["side"]]
    passed = [probe for probe in probe_ids if answered.get(probe)]
    record = {"date": today.isoformat(), "correct": len(passed), "total": len(probe_ids),
              "passed": passed, "rung": rung, "seeded": seeded, "skipped": False}
    state["onboarding"] = {"complete": True, "placement": record}
    saved = store.commit(home, state, "placement", dict(record), now)

    start = session.next_up(state, cur, today)
    say = "You answered %d of %d placement questions correctly." % (len(passed), len(probe_ids))
    if seeded:
        say += (" %d earlier concepts are marked as placed (not yet verified by a quiz)."
                % seeded)
    say += _start_sentence(cur, start, from_the_top=not seeded)
    return {"correct": len(passed), "total": len(probe_ids), "rung": rung, "seeded": seeded,
            "start": start, "say": say, "dirty": saved["dirty"]}


def skip(home, state, cur, now):
    """Finish onboarding without a placement quiz: nothing is seeded."""
    _refuse_if_placed(state)
    today = clock.today(state.get("settings"), now)
    record = {"date": today.isoformat(), "correct": 0, "total": 0, "passed": [],
              "rung": 0, "seeded": 0, "skipped": True}
    state["onboarding"] = {"complete": True, "placement": record}
    saved = store.commit(home, state, "placement_skip", dict(record), now)
    start = session.next_up(state, cur, today)
    say = "Placement skipped, nothing is marked as known." + _start_sentence(cur, start, from_the_top=True)
    return {"skipped": True, "correct": 0, "total": 0, "rung": 0, "seeded": 0,
            "start": start, "say": say, "dirty": saved["dirty"]}


# --- internals -------------------------------------------------------------------------

def _refuse_if_placed(state):
    if (state.get("onboarding") or {}).get("complete"):
        raise EttaError("E_ALREADY_PLACED", "This learner has already been placed.",
                        "Placement runs once. To skip ahead on one concept, offer a test-out quiz "
                        "(quiz new CONCEPT --kind testout).")


def _plan(cur):
    """The ladder and side probes, read from the placement file beside this curriculum's data."""
    data_dir = getattr(cur, "data_dir", None) or curriculum.DATA_DIR
    path = os.path.join(os.path.dirname(os.path.normpath(data_dir)), PLACEMENT_FILE)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        plan = {"ladder": list(data["ladder"]), "side": list(data["side"])}
        for step in plan["ladder"] + plan["side"]:
            if not cur.has(step["probe"]):
                raise ValueError("probe %r is not a concept" % (step["probe"],))
        for step in plan["side"]:
            int(step["min_rung"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise EttaError("E_CURRICULUM_DATA", "The placement data is unusable: %s." % exc,
                        "Reinstall the skill; its data/%s is missing or damaged." % PLACEMENT_FILE)
    return plan


def _seeds_for(cur, step):
    """The concepts one passed probe vouches for."""
    seeds = set(cur.ancestors(step["probe"]))
    seeds.add(step["probe"])
    for module_id in step.get("seed_modules") or []:
        seeds.update(cur.module_concepts(module_id))
    return seeds


def _seed(state, cur, seeds, today):
    """Mark the never-attempted concepts in `seeds` as placed. Returns how many were marked."""
    due = clock.add_days(today, C.SEED_REVIEW_DAYS).isoformat()
    marked = 0
    for cid in cur.ids():   # canonical order, so the saved state does not depend on set order
        if cid not in seeds:
            continue
        row = store.row(state, cid)
        if row["attempts"] > 0:
            continue        # real quiz history is never overwritten by a placement
        row["seeded"] = True
        row["mastery"] = max(row["mastery"], C.SEED_MASTERY)
        row["last_correct"] = today.isoformat()
        row["due"] = due
        store.set_row(state, cid, row)
        marked += 1
    return marked


def _start_sentence(cur, start, from_the_top):
    if start is None:
        return ""
    domain_title = start["domain"]
    for entry in cur.domains():
        if entry["domain"] == start["domain"]:
            domain_title = entry["display_name"]
    opening = " We'll start from the beginning with" if from_the_top else " We'll start you at"
    return "%s %s in %s." % (opening, start["title"], domain_title)
