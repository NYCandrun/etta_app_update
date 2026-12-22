"""Placement: decide where a learner starts, and credit a whole subject after a capstone test-out.

The tutor asks one question per probe concept (data/placement.json). The
answers are turned into "seeds": concepts marked as already known, so the
learner does not have to begin at the first page of algebra.

  ladder  probes in rising order. Each one passed, with every earlier one also
          passed, seeds the modules listed for it, the probe and everything
          the probe depends on.
  side    probes outside the ladder (trigonometry, precalculus). One answered
          correctly counts only when the learner reached its `min_rung` on the
          ladder; it seeds the probe, everything the probe depends on, and its
          own `seed_modules` if it lists any.
A step may list `except`: concepts inside its modules that its probe gives no
evidence for; they are not seeded. A concept no probe vouches for is never
placed, whatever the score: when the learner's start is one, the result says so
("Placement does not test ..., so we'll start there") and carries
"start_untested": true.

Placement normally runs once, at the start. A learner who skipped it (or whose
record came from an import) may take it later: it then only adds seeds, to
concepts never quizzed and not already placed. Once a real placement has been
recorded it is refused (E_ALREADY_PLACED).

`credit_subject` is the other way in for a learner who starts above algebra:
a passed test-out on a subject's capstone places the whole subject and
everything beneath it, except what rests on a later subject (subject_left_out).

A seed is a placement decision, not a quiz result: the concept keeps
attempts == 0, is shown as "Placed (unverified)", is never queued and does not
fade until the learner really attempts it. The row says what placed it:
`seeded_by` is "placement", the quiz id of the test-out that placed it, or
"testout" on a row written before that id was kept.

This module owns the decision of which concepts a placement or a capstone test-out
marks as known, and the one function that writes that mark onto a row (`mark`; the
quiz flow calls it for a test-out's placements), with the one that takes it off
again beside it (`unplace`). It does not own what "placed" then means for locking,
planning or fading: session reads the mark.

What a reviewer should hold this module to:
  - a placement never changes a concept that has been quizzed, is already placed, or
    has a lesson begun (`untouched` is the one test), and what a pass on one concept's
    test-out places is worked out once (`concept_credit_ids`: the quiz flow places them and
    the brief counts them);
  - a concept no probe vouches for is never placed, whatever the score;
  - rows are marked in the curriculum's order, never in the order of a set, so the
    saved state is the same on every run;
  - `apply_result` and `skip` save once, with one store.commit; `credit_subject`
    changes the state it is given and leaves the saving to its caller;
  - unusable placement data is reported as E_CURRICULUM_DATA, never as a crash (`_plan`).

Reading order: `apply_result` with the three steps under it (`_answers`,
`_rung_reached`, `_seeds_earned`), then `_seeds_for`, `_seed`, `mark` and `unplace`; `skip`;
then `credit_subject` with `subject_credit_ids` and `subject_left_out`. `_plan` reads
and checks the placement file.
"""

import copy
import json
import os

from . import clock
from . import constants as C
from . import session, store
from .errors import EttaError

PLACEMENT_FILE = "placement.json"   # sits beside the curriculum folder in data/
BY_PLACEMENT = "placement"          # `seeded_by` on a row the placement check placed
BY_TESTOUT = "testout"              # `seeded_by` on a row a capstone test-out credited


def probes(cur):
    """The probe concepts in asking order, each with what the tutor needs to write one question:
    its objectives, and its error patterns for the wrong options."""
    plan = _plan(cur)
    out = []
    for step in plan["ladder"] + plan["side"]:
        concept = cur.concept(step["probe"])
        out.append({"id": concept["id"], "title": concept["title"],
                    "domain": concept["domain"], "tier": concept["tier"],
                    "objectives": concept["learning_objectives"],
                    "error_patterns": concept["error_patterns"]})
    return out


def placed(state):
    """True once a real placement (not a skip, not an import) has been recorded."""
    onboarding = state.get("onboarding") if isinstance(state.get("onboarding"), dict) else {}
    record = onboarding.get("placement")
    return (bool(onboarding.get("complete")) and isinstance(record, dict)
            and not record.get("skipped") and int(record.get("total") or 0) > 0)


def refuse_if_placed(state):
    """Raise E_ALREADY_PLACED once a real placement has been recorded."""
    if placed(state):
        raise EttaError("E_ALREADY_PLACED", "This learner has already been placed.",
                        "Placement runs once. To skip ahead, offer a test-out quiz "
                        "(quiz new CONCEPT --kind testout); a subject's capstone test-out "
                        "places the whole subject.")


def apply_result(home, state, cur, results, now):
    """Seed the learner from the placement answers and finish onboarding.

    `results` is [{"concept_id", "correct"}], one per probe. A probe that is
    missing, or answered both right and wrong, counts as wrong. Taken after a
    skip (or an import), it only adds seeds. Concepts already quizzed, already
    placed or with a lesson begun are never changed by a placement.
    """
    refuse_if_placed(state)
    plan = _plan(cur)
    today = clock.today(state.get("settings"), now)
    late = bool((state.get("onboarding") or {}).get("complete"))

    answered = _answers(results)
    rung = _rung_reached(plan, answered)
    chosen = _seed(state, cur, _seeds_earned(cur, plan, answered, rung), today)
    seeded = len(chosen)
    by_domain = _by_domain(cur, chosen)

    probe_ids = [step["probe"] for step in plan["ladder"] + plan["side"]]
    passed = [probe for probe in probe_ids if answered.get(probe)]
    record = {"date": today.isoformat(), "correct": len(passed), "total": len(probe_ids),
              "passed": passed, "rung": rung, "seeded": seeded, "skipped": False}
    if late:
        record["late"] = True       # taken after a skip or an import: seeds were only added
    state["onboarding"] = {"complete": True, "placement": record}
    saved = store.commit(home, state, "placement", dict(record), now)

    start, check = _first_step(state, cur, today)
    untested = bool(seeded and start is not None and start["id"] not in _tested(cur, plan))
    say = "You answered %d of %d placement questions correctly." % (len(passed), len(probe_ids))
    if seeded:
        say += " %s %s now placed (not yet verified by a quiz)." % (
            _counted_by_subject(cur, by_domain, "more " if late else ""), "is" if seeded == 1 else "are")
    say += _start_sentence(cur, start, from_the_top=not seeded and not late, untested=untested)
    out = {"correct": len(passed), "total": len(probe_ids), "rung": rung, "seeded": seeded,
           "seeded_by_domain": by_domain, "start": start, "say": say, "dirty": saved["dirty"]}
    if untested:
        out["start_untested"] = True
    if check is not None:
        out["check"] = check
        out["say"] += (" First, a quick %d-question check of %s, which placement counted as known."
                       % (C.QUIZ_KINDS["check"][0], check["title"]))
    return out


def _answers(results):
    """{probe id: answered correctly} from the placement results. A probe answered both right
    and wrong counts as wrong, and an entry that is not a result is passed over."""
    answered = {}
    for result in results or []:
        if not isinstance(result, dict):
            continue
        probe = result.get("concept_id")
        answered[probe] = bool(result.get("correct")) and answered.get(probe, True)
    return answered


def _rung_reached(plan, answered):
    """The learner's rung: how many ladder probes were passed in a row, counting from the first."""
    rung = 0
    for step in plan["ladder"]:
        if not answered.get(step["probe"]):
            break
        rung += 1
    return rung


def _seeds_earned(cur, plan, answered, rung):
    """The concepts the answers vouch for: those of every ladder step up to the rung reached,
    and those of each side probe answered correctly by a learner who reached its min_rung."""
    seeds = set()
    for step in plan["ladder"][:rung]:
        seeds.update(_seeds_for(cur, step))
    for step in plan["side"]:
        if answered.get(step["probe"]) and rung >= step["min_rung"]:
            seeds.update(_seeds_for(cur, step))
    return seeds


def _first_step(state, cur, today):
    """(the first thing to study, the check of a placed concept that comes just before it or None).

    A "check" (SPEC-2 3.6) measures a placed concept before something builds on it; it is
    not where the learner starts, so the start is the item it comes before.
    """
    check = None
    for item in session.build(state, cur, today)["queue"]:
        if item["kind"] == "check":
            check = item
            continue
        return item, (check if check is not None and check.get("for") == item["id"] else None)
    return None, None


def skip(home, state, cur, now):
    """Finish onboarding without a placement quiz: nothing is seeded.

    Refused once onboarding is complete (a placement can still be taken later).
    Concepts a test-out already placed stay placed, and the reply says how many.
    """
    refuse_if_placed(state)
    if (state.get("onboarding") or {}).get("complete"):
        raise EttaError("E_ALREADY_PLACED", "Onboarding is already complete; there is nothing to skip.",
                        "Continue with the session. A placement quiz can still be taken later: "
                        "quiz new --kind placement.")
    today = clock.today(state.get("settings"), now)
    record = {"date": today.isoformat(), "correct": 0, "total": 0, "passed": [],
              "rung": 0, "seeded": 0, "skipped": True}
    state["onboarding"] = {"complete": True, "placement": record}
    saved = store.commit(home, state, "placement_skip", dict(record), now)
    start = session.next_up(state, cur, today)
    already = sum(1 for cid in cur.ids() if _placed_only(store.row(state, cid)))
    if already:
        say = ("Placement skipped; %d %s already placed from your test-out."
               % (already, "concept is" if already == 1 else "concepts are"))
    else:
        say = "Placement skipped, nothing is marked as known."
    say += _start_sentence(cur, start, from_the_top=not already)
    out = {"skipped": True, "correct": 0, "total": 0, "rung": 0, "seeded": 0,
           "start": start, "say": say, "dirty": saved["dirty"]}
    if already:
        out["already_placed"] = already
    return out


def credit_subject(state, cur, capstone_id, today, by=BY_TESTOUT):
    """Place a whole subject after a passed test-out on its capstone. Changes `state` only.
    `by` is what the rows name as having placed them: the test-out's quiz id.

    Every concept of the capstone's subject, and every concept those build on
    (in any subject), is marked as placed (unverified) when it has no attempts,
    no lesson begun and is not already placed. Concepts the learner has started
    are never touched, and neither is the capstone itself (its own quiz is the
    evidence). Returns {"n": how many were placed, "by_domain": {subject: n}}.
    The caller commits.
    """
    ids = subject_credit_ids(state, cur, capstone_id)
    day = clock.parse_date(today if isinstance(today, str) else today.isoformat())
    by_domain = {}
    for cid in ids:
        domain = cur.domain(cid)
        by_domain[domain] = by_domain.get(domain, 0) + 1
    mark(state, ids, day, by)
    return {"n": len(ids), "by_domain": by_domain}


def subject_credit_ids(state, cur, capstone_id):
    """What credit_subject would place, in canonical order (it reads only).

    Only honest evidence is credited: never a concept of a subject that comes
    later in DOMAIN_ORDER, nor one whose prerequisites reach such a subject
    (subject_left_out), nor anything only those concepts build on. The test-out
    asked nothing about them.
    """
    left = set(subject_left_out(cur, capstone_id)["ids"])
    members = [cid for cid in cur.domain_concepts(cur.domain(capstone_id)) if cid not in left]
    reach = set(members)
    for cid in members:
        reach.update(cur.ancestors(cid))
    reach.discard(capstone_id)
    rank = cur.domain_rank(capstone_id)
    return [cid for cid in cur.ids() if cid in reach and cur.domain_rank(cid) <= rank
            and untouched(store.row(state, cid))]


def concept_credit_ids(state, cur, cid):
    """What a passed test-out on one concept that is not a capstone would place besides the
    concept itself (it reads only): its prerequisites, near and far, in its own subject that
    the learner has not touched, in the order cur.ancestors gives them. A test-out vouches
    for its own subject only (quiz new refuses one that rests on another subject the learner
    does not hold), and never for a concept whose lesson the learner has begun: that one
    stays in progress, as after a subject's capstone test-out. The quiz flow places these
    and the brief counts them."""
    return [aid for aid in cur.ancestors(cid)
            if untouched(store.row(state, aid)) and cur.domain(aid) == cur.domain(cid)]


def subject_left_out(cur, capstone_id):
    """The concepts of a capstone's subject that rest on a LATER subject (DOMAIN_ORDER), the
    capstone among them when it does: a test-out on the capstone credits none of them, and
    they are taught once those subjects are in place.

    {"ids": [...] in canonical order, "titles": [...], "waits_for": [later subjects, in order]}.
    """
    rank = cur.domain_rank(capstone_id)
    ids, waits = [], []
    for cid in cur.domain_concepts(cur.domain(capstone_id)):
        later = [cur.domain(aid) for aid in cur.ancestors(cid) if cur.domain_rank(aid) > rank]
        if later:
            ids.append(cid)
            waits.extend(domain for domain in later if domain not in waits)
    ids.sort(key=cur.position)
    waits.sort(key=cur.domain_rank)
    return {"ids": ids, "titles": [cur.meta(cid)["title"] for cid in ids], "waits_for": waits}


# --- internals -------------------------------------------------------------------------

def _plan(cur):
    """The ladder and side probes, read from the placement file beside this curriculum's data."""
    data_dir = cur.data_dir
    path = os.path.join(os.path.dirname(os.path.normpath(data_dir)), PLACEMENT_FILE)
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        plan = {"ladder": list(data["ladder"]), "side": list(data["side"])}
        for step in plan["ladder"] + plan["side"]:
            if not cur.has(step["probe"]):
                raise ValueError("probe %r is not a concept" % (step["probe"],))
            if not isinstance(step.get("except", []), list):
                raise ValueError("'except' of probe %r is not a list" % (step["probe"],))
        for step in plan["side"]:
            # The rule tools/build_curriculum.py applies: a whole number that names a rung.
            rung = step["min_rung"]
            if isinstance(rung, bool) or not isinstance(rung, int) or not 1 <= rung <= len(plan["ladder"]):
                raise ValueError("min_rung %r of probe %r is not a whole number from 1 to %d (the rungs of "
                                 "the ladder)" % (rung, step["probe"], len(plan["ladder"])))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise EttaError("E_CURRICULUM_DATA", "The placement data is unusable: %s." % exc,
                        "Reinstall the skill; its data/%s is missing or damaged." % PLACEMENT_FILE)
    return plan


def _seeds_for(cur, step):
    """The concepts one passed probe vouches for."""
    seeds = set()
    for module_id in step.get("seed_modules") or []:
        seeds.update(cur.module_concepts(module_id))
    seeds.difference_update(step.get("except") or [])
    seeds.update(cur.ancestors(step["probe"]))
    seeds.add(step["probe"])
    return seeds


def _tested(cur, plan):
    """Every concept some probe vouches for, at any score."""
    found = set()
    for step in plan["ladder"] + plan["side"]:
        found.update(_seeds_for(cur, step))
    return found


def _seed(state, cur, seeds, today):
    """Mark the concepts in `seeds` the learner has not started and that are not yet placed.
    Returns the ids marked, in canonical order."""
    chosen = [cid for cid in cur.ids()     # canonical order, so the saved state does not depend on set order
              if cid in seeds and untouched(store.row(state, cid))]
    mark(state, chosen, today, BY_PLACEMENT)
    return chosen


def mark(state, ids, today, by):
    """Write the placement onto each row in `ids`: placed, by what (`by`: BY_PLACEMENT or a
    test-out's quiz id), mastery raised to SEED_MASTERY at least, and a first review date
    SEED_REVIEW_DAYS ahead. Changes `state` only. The only writer of the mark."""
    due = clock.add_days(today, C.SEED_REVIEW_DAYS).isoformat()
    for cid in ids:
        row = store.row(state, cid)
        row["seeded"] = True
        row["seeded_by"] = by
        row["mastery"] = max(row["mastery"], C.SEED_MASTERY)
        row["last_correct"] = today.isoformat()
        row["due"] = due
        store.set_row(state, cid, row)


def unplace(row):
    """Take a placement off a row that was never quizzed: the four fields `mark` sets go
    back to what a new row holds, and the row names no test-out. Changes the row only."""
    for field in ("seeded", "mastery", "last_correct", "due"):
        row[field] = copy.deepcopy(store.ROW_DEFAULTS[field])
    row["seeded_by"] = row["seeded_also"] = None


def _by_domain(cur, ids):
    """{subject: how many of `ids`}, in course order (the shape of a test-out's credited.by_domain)."""
    counts = {}
    for cid in ids:
        domain = cur.domain(cid)
        counts[domain] = counts.get(domain, 0) + 1
    return {domain: counts[domain] for domain in sorted(counts, key=cur.domain_rank)}


def _counted_by_subject(cur, by_domain, more=""):
    """"51 more Algebra, 3 Trigonometry and 1 Pre-Calculus concept": the counts by subject."""
    names = {entry["domain"]: entry["display_name"] for entry in cur.domains()}
    parts = ["%d %s" % (n, names.get(domain, domain)) for domain, n in by_domain.items()]
    if more:
        parts[0] = parts[0].replace(" ", " " + more.strip() + " ", 1)
    listed = parts[0] if len(parts) == 1 else "%s and %s" % (", ".join(parts[:-1]), parts[-1])
    last = list(by_domain.values())[-1]
    return listed + (" concept" if last == 1 else " concepts")


def _placed_only(row):
    """Placed as known and never quizzed."""
    return bool(row["seeded"]) and row["attempts"] <= 0


def _unplaced(row):
    """Never quizzed and not placed: real quiz history is never overwritten by a placement."""
    return row["attempts"] <= 0 and not row["seeded"]


def untouched(row):
    """_unplaced, and no lesson begun either: a test-out's credit (a subject's, or a single
    concept's prerequisites) leaves what the learner started alone. The brief reads it too,
    for the check before a lesson not yet begun."""
    return _unplaced(row) and not row.get("lesson_started") and not row.get("lesson_done")


def _start_sentence(cur, start, from_the_top, untested=False):
    """The sentence of the reply that names where the learner starts ("" when there is nothing
    to start). It begins with a space, to follow the sentence before it."""
    if start is None:
        return ""
    domain_title = start["domain"]
    for entry in cur.domains():
        if entry["domain"] == start["domain"]:
            domain_title = entry["display_name"]
    if untested:
        return " Placement does not test %s, so we'll start there (in %s)." % (start["title"], domain_title)
    opening = " We'll start from the beginning with" if from_the_top else " We'll start you at"
    return "%s %s in %s." % (opening, start["title"], domain_title)
