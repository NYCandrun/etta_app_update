"""Placement: decide where a learner starts, and credit a whole subject after a capstone test-out.

The tutor asks one question per probe concept (data/placement.json). The answers are turned into "seeds":
concepts marked as already known.

  ladder  probes in rising order. Each one passed, with every earlier one also passed, seeds
          the modules listed for it, the probe and everything the probe depends on. A single
          wrong rung with harder answers right above it does not end the ladder (_rung_reached).
  side    probes outside the ladder (trigonometry, precalculus). One answered correctly counts
          only when the learner reached its `min_rung` on the ladder.

A step may list `except`: concepts inside its modules that its probe gives no evidence for. A concept no
probe vouches for is never placed, whatever the score, nor one whose own question was answered wrong, in a
placement or in a subject's test-out.

A seed is not a quiz result: the concept keeps attempts == 0, is never queued for review and does not fade
until the learner really attempts it. The row's `seeded_by` says what placed it: "placement", or the quiz
id of the test-out.

What must always hold:
  - a placement never changes a concept that has been quizzed, is already placed, or has a
    lesson begun (`untouched` is the one test);
  - concepts are marked in the curriculum's order, never in the order of a set, so the saved
    state is the same on every run.
"""

import copy
import json
import os

from . import clock
from . import constants as C
from . import mastery, requestlist, session, store
from .errors import EttaError

PLACEMENT_FILE = "placement.json"
SCHOOL_SUBJECTS = ("algebra", "trigonometry", "precalculus")    # placed whole by a later subject's test-out
BY_PLACEMENT = "placement"          # `seeded_by` on a row the placement quiz placed
BY_TESTOUT = "testout"              # credit_subject's default; the quiz flow passes the test-out's quiz id


def probes(cur):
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
    """True once a real placement has been recorded (not a skip, and not a test-out that finished
    onboarding)."""
    onboarding = state.get("onboarding") if isinstance(state.get("onboarding"), dict) else {}
    record = onboarding.get("placement")
    return (bool(onboarding.get("complete")) and isinstance(record, dict)
            and not record.get("skipped") and int(record.get("total") or 0) > 0)


def refuse_if_placed(state):
    if placed(state):
        raise EttaError("E_ALREADY_PLACED", "This learner has already been placed.",
                        "Placement runs once. To skip ahead, offer a test-out quiz "
                        "(quiz new CONCEPT --kind testout); a subject's capstone test-out "
                        "places the whole subject.")


def apply_result(home, state, cur, results, now):
    """Seed the learner from the placement answers and finish onboarding, in one commit.

    `results` is [{"concept_id", "correct"}]; a probe that is missing counts as wrong. Refused
    (E_ALREADY_PLACED) after a real placement; after a skip, or a test-out that finished onboarding, it only
    adds seeds. When the learner's start is a concept no probe vouches for, the reply carries
    "start_untested": true."""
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
        record["late"] = True       # taken after a skip, or after a test-out had finished onboarding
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
    if len(passed) >= len(probe_ids) - 1:
        out["say"] += (" The placement check covers little beyond algebra: if you already know more, a "
                       "test-out quiz can place a whole subject at once.")
    return out


def _answers(results):
    """{probe id: answered correctly}. A probe answered both right and wrong counts as wrong."""
    answered = {}
    for result in results or []:
        if not isinstance(result, dict):
            continue
        probe = result.get("concept_id")
        answered[probe] = bool(result.get("correct")) and answered.get(probe, True)
    return answered


def _rung_reached(plan, answered):
    """How many rungs count: the unbroken run of right answers from the bottom. The whole ladder when only one
    rung was missed and the last rung and one more harder answer (a rung or a side probe) are right: that is a
    slip or a single gap, not where the learner stands, and _seeds_earned leaves that one topic out."""
    right = [bool(answered.get(step["probe"])) for step in plan["ladder"] + plan["side"]]
    ladder = right[:len(plan["ladder"])]
    rung = (ladder + [False]).index(False)
    above = ladder[rung + 1:]
    slip = above and all(above) and sum(right[rung + 1:]) >= 2
    return len(ladder) if slip else rung


def _seeds_earned(cur, plan, answered, rung):
    """The concepts the check places. Never a probe answered wrong, whatever else vouches for it."""
    seeds = set()
    for step in plan["ladder"][:rung]:
        seeds.update(_seeds_for(cur, step))
    for step in plan["side"]:
        if answered.get(step["probe"]) and rung >= step["min_rung"]:
            seeds.update(_seeds_for(cur, step))
    return seeds.difference(step["probe"] for step in plan["ladder"] + plan["side"]
                            if not answered.get(step["probe"]))


def _first_step(state, cur, today):
    """(the first thing to study, the check that comes just before it or None). A check measures a placed
    concept; it is not where the learner starts."""
    check = None
    for item in session.build(state, cur, today)["queue"]:
        if item["kind"] == "check":
            check = item
            continue
        return item, (check if check is not None and check.get("for") == item["id"] else None)
    return None, None


def skip(home, state, cur, now):
    """Finish onboarding without a placement quiz, in one commit. A placement can still be taken later."""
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
    """Place a whole subject after a passed test-out on its capstone; `by` is the test-out's quiz id. Never the
    capstone itself: its own quiz is the evidence. Nor a concept whose own question was missed in it.
    Changes `state` only; the caller commits."""
    missed = missed_in(state, {by})
    ids = [cid for cid in subject_credit_ids(state, cur, capstone_id) if cid not in missed]
    day = clock.parse_date(today if isinstance(today, str) else today.isoformat())
    by_domain = {}
    for cid in ids:
        domain = cur.domain(cid)
        by_domain[domain] = by_domain.get(domain, 0) + 1
    mark(state, ids, day, by)
    return {"n": len(ids), "by_domain": by_domain}


def missed_in(state, quiz_ids):
    """The concepts whose kept mistakes include an answer given in one of these quizzes."""
    return {cid for cid in state.get("concepts") or {} for mistake in store.row(state, cid)["mistakes"]
            if any(source.get("quiz") in quiz_ids for source in store.mistake_sources(mistake))}


def subject_credit_ids(state, cur, capstone_id):
    """What credit_subject would place, in course order: the untouched concepts of the capstone's subject,
    every untouched concept those build on, in any subject, and the earlier SCHOOL_SUBJECTS whole. Without the
    last, whoever passed calculus would be sent back to the algebra that calculus happens not to use. A school
    subject whose own capstone test-out was taken and not passed is not placed whole.

    Never a concept of a later subject, nor one that rests on such a subject the learner does not hold, nor
    anything only those concepts build on: the test-out asked nothing about them. Nor a concept missed on an
    earlier test-out that passed: the learner was told that it stays to be taught."""
    rank = cur.domain_rank(capstone_id)
    left = set(subject_left_out(cur, capstone_id, state)["ids"])
    members = [cid for cid in cur.domain_concepts(cur.domain(capstone_id)) if cid not in left]
    for domain in SCHOOL_SUBJECTS:
        own = store.row(state, cur.capstone(domain))
        if cur.domain_rank(domain) < rank and (own["attempts"] > 0 or not own.get("testouts")):
            members += cur.domain_concepts(domain)
    reach = set(members)
    for cid in members:
        reach.update(cur.ancestors(cid))
    reach.discard(capstone_id)
    passed = set()
    for cid in state.get("concepts") or {}:
        row = store.row(state, cid)
        passed.update([row.get("seeded_by")] + list(row.get("seeded_also") or []))
    reach -= missed_in(state, passed)
    return [cid for cid in cur.ids() if cid in reach and cur.domain_rank(cid) <= rank
            and untouched(store.row(state, cid))]


def concept_credit_ids(state, cur, cid):
    """What a passed test-out on one concept that is not a capstone would place besides the concept itself: its
    untouched prerequisites, near and far, in its own subject. It is no evidence for another subject."""
    return [aid for aid in cur.ancestors(cid)
            if untouched(store.row(state, aid)) and cur.domain(aid) == cur.domain(cid)]


def subject_left_out(cur, capstone_id, state):
    """The concepts of a capstone's subject that rest on a LATER subject, the capstone among them when it
    does, unless what they need of it is held already in `state`. A test-out on the capstone credits none of
    them; they are taught once the subjects in "waits_for" are in place."""
    rank = cur.domain_rank(capstone_id)
    ids, waits = [], []
    for cid in cur.domain_concepts(cur.domain(capstone_id)):
        later = [cur.domain(aid) for aid in cur.ancestors(cid) if cur.domain_rank(aid) > rank
                 and not mastery.at_gate(store.row(state, aid)["mastery"])]
        if later:
            ids.append(cid)
            waits.extend(domain for domain in later if domain not in waits)
    ids.sort(key=cur.position)
    waits.sort(key=cur.domain_rank)
    return {"ids": ids, "titles": [cur.meta(cid)["title"] for cid in ids], "waits_for": waits}


# --- internals -------------------------------------------------------------------------

def _plan(cur):
    """The ladder and side probes, read from the placement file beside this curriculum's data and checked. Data
    that cannot be used is E_CURRICULUM_DATA, never a crash."""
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
            rung = step["min_rung"]
            if isinstance(rung, bool) or not isinstance(rung, int) or not 1 <= rung <= len(plan["ladder"]):
                raise ValueError("min_rung %r of probe %r is not a whole number from 1 to %d (the rungs of "
                                 "the ladder)" % (rung, step["probe"], len(plan["ladder"])))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise EttaError("E_CURRICULUM_DATA", "The placement data is unusable: %s." % exc,
                        "Reinstall the skill; its data/%s is missing or damaged." % PLACEMENT_FILE)
    return plan


def _seeds_for(cur, step):
    seeds = set()
    for module_id in step.get("seed_modules") or []:
        seeds.update(cur.module_concepts(module_id))
    seeds.difference_update(step.get("except") or [])
    seeds.update(cur.ancestors(step["probe"]))
    seeds.add(step["probe"])
    return seeds


def _tested(cur, plan):
    found = set()
    for step in plan["ladder"] + plan["side"]:
        found.update(_seeds_for(cur, step))
    return found


def _seed(state, cur, seeds, today):
    chosen = [cid for cid in cur.ids()
              if cid in seeds and untouched(store.row(state, cid))]
    mark(state, chosen, today, BY_PLACEMENT)
    return chosen


def mark(state, ids, today, by):
    """Write the placement onto each row in `ids`. `by` is BY_PLACEMENT or a test-out's quiz id. Changes `state`
    only. The only writer of the mark. A lesson asked for earlier leaves the list of requests: the learner
    has shown another way that they know it."""
    due = clock.add_days(today, C.SEED_REVIEW_DAYS).isoformat()
    for cid in ids:
        row = store.row(state, cid)
        row["seeded"] = True
        row["seeded_by"] = by
        row["mastery"] = max(row["mastery"], C.SEED_MASTERY)
        row["last_correct"] = today.isoformat()
        row["due"] = due
        store.set_row(state, cid, row)
        requestlist.drop(state, cid, "lesson")


def unplace(row):
    """Take a placement off a row that was never quizzed: the fields `mark` sets go back to what a new row
    holds. Changes the row only."""
    for field in ("seeded", "mastery", "last_correct", "due"):
        row[field] = copy.deepcopy(store.ROW_DEFAULTS[field])
    row["seeded_by"] = row["seeded_also"] = None


def _by_domain(cur, ids):
    counts = {}
    for cid in ids:
        domain = cur.domain(cid)
        counts[domain] = counts.get(domain, 0) + 1
    return {domain: counts[domain] for domain in sorted(counts, key=cur.domain_rank)}


def _counted_by_subject(cur, by_domain, more=""):
    """The counts by subject in words: "51 more Algebra, 3 Trigonometry and 1 Pre-Calculus concept"."""
    names = {entry["domain"]: entry["display_name"] for entry in cur.domains()}
    parts = ["%d %s" % (n, names.get(domain, domain)) for domain, n in by_domain.items()]
    if more:
        parts[0] = parts[0].replace(" ", " " + more.strip() + " ", 1)
    listed = parts[0] if len(parts) == 1 else "%s and %s" % (", ".join(parts[:-1]), parts[-1])
    last = list(by_domain.values())[-1]
    return listed + (" concept" if last == 1 else " concepts")


def _placed_only(row):
    return bool(row["seeded"]) and row["attempts"] <= 0


def _unplaced(row):
    return row["attempts"] <= 0 and not row["seeded"]


def untouched(row):
    """Never quizzed, not placed and no lesson begun: the only rows a placement or a test-out's credit
    may mark."""
    return _unplaced(row) and not row.get("lesson_started") and not row.get("lesson_done")


def _start_sentence(cur, start, from_the_top, untested=False):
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
