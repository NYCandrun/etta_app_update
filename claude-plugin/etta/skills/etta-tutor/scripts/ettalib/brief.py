"""The tutoring brief: what the tutor reads before teaching or quizzing one concept.

One small JSON object gathers what the desktop app used to paste into its
prompts: the concept's objectives and known error patterns, where the learner
stands on it, the mistakes they ACTUALLY made (never the generic list alone),
which prerequisites are shaky, which explanation style has worked for them,
and a plan for the lesson or quiz that fits their level.

The brief is what the tutor reads instead of the learner's files, so it is
kept bounded: lists are capped and empty fields are left out.

Lessons that re-teach put the recorded mistakes first, before everything else:
the newest MISTAKES_IN_BRIEF in full, and every older one kept (up to
MISTAKES_KEPT) as its date, pattern and count. These are:
  relearn   a quizzed concept whose mastery fell under BAND_LOW
  reteach   "teach me again" on a concept already completed
  refresh   a review whose last quiz was not a pass
  after_check  a lesson or review on a placed concept whose check showed it was
            never learned (taught as a first lesson, pitched no higher than mid)
A lesson on a concept the learner was placed past (every prerequisite placed)
is a warm start: pitched one band up. A capstone lesson or test-out lists the
subject's modules, and its test-out samples across them at the kind's maximum
length. A "check" is the first real test of a placed concept: a measurement,
asked without teaching first.

`build` only reads.
"""

import math

from . import clock
from . import constants as C
from . import mastery, placement, session, store
from .errors import EttaError

PURPOSES = ("lesson", "quiz", "review", "retry", "explain", "testout", "check")
QUIZ_KIND_FOR = {"quiz": "standard", "review": "review", "retry": "retry", "testout": "testout",
                 "check": "check"}
LESSON_PURPOSES = ("lesson", "explain")
MULTI_CONCEPT_KINDS = ("mixed", "milestone", "placement")

# How each kind of quiz is made up. The counts add up to the kind's target
# length in constants.QUIZ_KINDS (a test checks this). Mixed and milestone
# sheets are planned by `quiz plan`, not here.
QUIZ_MIX = {
    "standard": {"at_level": 4, "below": 2, "above": 2, "transfer": 2},
    "review": {"at_level": 2, "below": 1, "above": 1, "transfer": 1},
    "retry": {"targeted": 4},
    "testout": {"at_level": 3, "above": 2, "below": 1, "transfer": 2},
    # a measurement of a placed concept: nothing above it, at most CHECK_TRANSFER_MAX transfer
    "check": {"at_level": 4, "below": 1, "transfer": C.CHECK_TRANSFER_MAX},
}
# Question difficulty (1..5) and lesson depth, by mastery band.
BANDS = ("low", "mid", "high")
DIFFICULTY_BY_BAND = {"low": [1, 2], "mid": [2, 3], "high": [3, 5]}
DEPTH_BY_BAND = {"low": "fundamentals", "mid": "standard", "high": "advanced"}

MISTAKE_FIELDS = ("date", "q", "a", "correct", "pattern", "note", "count")
RECURRING_SHOWN = 5
UNLOCKS_SHOWN = 6
PREREQS_SHOWN = 8           # prerequisites listed with their standing
SHAKY_SHOWN = 6             # shaky prerequisites listed (the rest are counted in "shaky_more")
NOTES_IN_BRIEF = 5
STRATEGIES_SHOWN = 3
PERCENT = 100
# Advice, not a lock: there is no daily limit on quizzes, but a third miss in a row is
# usually a sign that the explanation is not landing.
MISSED_TWICE_NOTE = ("The last two quizzes on this concept, both today, were missed. A third miss in a row "
                     "usually means the explanation is not landing, not that the learner needs more tries. "
                     "Suggest one of: re-teaching it from a different angle (the next rung of the explanation "
                     "ladder), a break, or switching to something else for a while and coming back. Leave the "
                     "choice to the learner: another quiz now is allowed, with fresh questions.")


def build(state, cur, cid, purpose, today, home=None, for_concept=None):
    """The brief for one concept and one purpose (see PURPOSES).

    `home` is optional: with it, the learner's last quiz on the concept is read
    from its quiz record (its score, and whether a transfer question was
    missed). `for_concept` names the concept a "check" is for (the session
    item's "for"); without it, the first concept waiting on this one is named.
    """
    if purpose not in PURPOSES:
        raise EttaError("E_BAD_PURPOSE", "Unknown brief purpose %r." % (purpose,),
                        "Use one of: %s." % ", ".join(PURPOSES))
    concept = cur.concept(cid)
    row = store.row(state, cid)
    info = session.status(state, cur, cid, today)
    band = mastery.band(row["mastery"])
    after_check = session.failed_check(row)
    if after_check and band == "high":
        # Never taught, and just measured below the gate at a mid level: pitch it there,
        # not one band above what the check found.
        band = "mid"
    capstone = _kind(cur, cid) == "capstone"
    last = _last_quiz(home, row, cid)

    attempted = row["attempts"] > 0
    rounded = mastery.round_mastery(row["mastery"])
    relearn = attempted and rounded < C.BAND_LOW and purpose in LESSON_PURPOSES + ("review",)
    reteach = (attempted and not relearn and purpose in LESSON_PURPOSES
               and info["status"] == "completed")
    refresh = (attempted and not relearn and purpose == "review" and not _last_quiz_passed(row))
    lead = relearn or reteach or refresh or (after_check and purpose in LESSON_PURPOSES + ("review",))

    # Rebuilt key by key so the question reads before the answer (saved JSON is alphabetical).
    mistakes = [_mistake(mistake) for mistake in row["mistakes"][:C.MISTAKES_IN_BRIEF]]
    if lead:
        # A re-teach works from every distinct mistake kept, not only the newest few;
        # the older ones come as their pattern alone, to keep the brief small.
        mistakes += [_mistake(mistake, short=True)
                     for mistake in row["mistakes"][C.MISTAKES_IN_BRIEF:C.MISTAKES_KEPT]]
    # A prerequisite never started that keeps this concept locked is already
    # named under learner.blocked_by; it is not listed twice.
    shaky = [item for item in _shaky_prerequisites(state, cur, cid, today)
             if not (item["reason"] == "not started" and item["id"] in info["blocked_by"])]
    struggle = session.struggling(state, cur, cid, today)
    situation = {"relearn": relearn, "reteach": reteach, "refresh": refresh, "capstone": capstone,
                 "last": last, "for": for_concept, "today": today, "after_check": after_check}

    sections = [
        ("purpose", purpose),
        ("concept", _concept(state, cur, cid, concept, today, capstone)),
        ("learner", _learner(state, cur, row, info, band, today, last)),
        ("mistakes", mistakes),
        ("recurring_patterns", _recurring_patterns(state, cur, cid)),
        ("shaky_prerequisites", shaky[:SHAKY_SHOWN]),
        ("shaky_more", max(0, len(shaky) - SHAKY_SHOWN) or None),
        ("what_worked", _what_worked(state, cur, cid)),
        ("profile", _profile(state)),
        ("struggle", struggle if struggle["flag"] else None),
        ("plan", _plan(state, cur, cid, purpose, band, row, info, mistakes, shaky, situation)),
    ]
    if lead:
        # A re-teach starts from what went wrong: the mistakes come first.
        order = ["purpose", "mistakes", "recurring_patterns"]
        sections.sort(key=lambda item: order.index(item[0]) if item[0] in order else len(order))
    return _without_empty(dict(sections))


def _mistake(mistake, short=False):
    """One stored mistake for the brief, fields in reading order. `short` keeps only the
    date, the pattern (the question when no pattern was named) and the count."""
    out = {field: mistake.get(field) for field in MISTAKE_FIELDS}
    if short:
        keep = ("date", "pattern", "count") if out.get("pattern") else ("date", "q", "count")
        out = {field: out[field] for field in keep}
    if not (isinstance(out.get("count"), int) and out["count"] > 1):
        out.pop("count", None)
    return out


# --- sections --------------------------------------------------------------------------

def _concept(state, cur, cid, concept, today, capstone):
    out = {"id": cid,
           "title": concept["title"],
           "domain": concept["domain"],
           "module": concept["module_title"],
           "tier": concept["tier"]}
    kind = _kind(cur, cid)
    if kind != "concept":
        out["kind"] = kind
    out["objectives"] = concept["learning_objectives"]
    out["error_patterns"] = concept["error_patterns"]
    prerequisites = concept["prerequisites"]
    if capstone:
        # A capstone rests on most of its subject: the plan lists the modules instead.
        out["n_prerequisites"] = len(prerequisites)
    else:
        found = session.statuses(state, cur, today, ids=prerequisites[:PREREQS_SHOWN])
        out["prerequisites"] = [{"id": pid, "title": cur.meta(pid)["title"],
                                 "status": found[pid]["status"],
                                 "mastery": _two_places(store.row(state, pid)["mastery"])}
                                for pid in prerequisites[:PREREQS_SHOWN]]
        if len(prerequisites) > PREREQS_SHOWN:
            out["n_prerequisites"] = len(prerequisites)
    out["unlocks"] = [cur.meta(did)["title"] for did in cur.dependents(cid)[:UNLOCKS_SHOWN]]
    return out


def _learner(state, cur, row, info, band, today, last):
    attempted = row["attempts"] > 0
    blocked = info["blocked_by"]
    out = {"status": info["status"],
           "unverified": True if info["unverified"] else None,
           "review_due": True if info["review_due"] else None,
           "blocked_by": [cur.meta(pid)["title"] for pid in blocked[:SHAKY_SHOWN]],
           "blocked_more": max(0, len(blocked) - SHAKY_SHOWN) or None,
           "mastery": _two_places(row["mastery"]),
           "band": band,
           "attempts": row["attempts"]}
    if attempted:
        out["streak"] = row["streak"]
        out["ease"] = _two_places(row["ease"])
        out["days_since_last"] = clock.days_between(row["last_attempt"], today)
    if attempted:
        # A placed concept never comes due, so its stored date would only mislead.
        out["next_review"] = row["due"]
    if last is not None:
        out["last_quiz"] = {key: last[key] for key in ("date", "percent") if key in last}
    out["recent"] = [dict(quiz) for quiz in (row.get("recent") or [])
                     if isinstance(quiz, dict)][:C.RECENT_QUIZZES_KEPT]
    out["completed_on"] = row.get("completed_on")
    return out


def _last_quiz(home, row, cid):
    """What is known about the last recorded quiz on this concept, or None.

    {"date", "percent" (when the record is found), "transfer_missed": bool}.
    A sheet covering several concepts (mixed, milestone) is read for this
    concept's questions only. Without the record, the date comes from the quiz
    id and a transfer miss from the mistakes stored that day.
    """
    quiz_id = row.get("last_quiz")
    if not quiz_id:
        return None
    # Quiz ids start q-YYYYMMDD-, so the date is known even without the record.
    stamp = str(quiz_id)[2:10]
    out = {"date": "%s-%s-%s" % (stamp[:4], stamp[4:6], stamp[6:8]) if stamp.isdigit() else None}
    record = {}
    if home:
        try:
            record = store.load_quiz_record(home, quiz_id)
        except EttaError:
            record = {}
        if not isinstance(record, dict):
            record = {}
    out["date"] = record.get("date") or out["date"]
    missed = None
    questions = [q for q in record.get("questions") or [] if isinstance(q, dict)]
    results = {r.get("id"): r for r in record.get("results") or [] if isinstance(r, dict)}
    mine = [q for q in questions if q.get("concept_id") in (None, cid)]
    if mine and all(q.get("id") in results for q in mine):
        missed = any(q.get("is_transfer") and results[q["id"]].get("verdict") != "correct" for q in mine)
        if len(mine) < len(questions):
            points = sum(_score(results[q["id"]]) for q in mine)
            out["percent"] = int(math.floor(PERCENT * points / len(mine) + 0.5))
    if "percent" not in out:
        score = record.get("score") if isinstance(record.get("score"), dict) else {}
        percent = score.get("percent", record.get("percent"))
        if percent is not None:
            out["percent"] = percent
    if missed is None:
        missed = any(isinstance(m, dict) and m.get("transfer") and m.get("date") == out["date"]
                     for m in row.get("mistakes") or [])
    out["transfer_missed"] = bool(missed)
    if out["date"] is None:
        out.pop("date")
    return out


def _score(result):
    score = result.get("score")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        return float(score)
    return 1.0 if result.get("verdict") == "correct" else 0.0


def _recurring_patterns(state, cur, cid):
    """Error patterns seen at least twice across this concept and its direct prerequisites."""
    counts = {}
    shown = {}
    for rid in [cid] + cur.prereqs(cid):
        for mistake in store.row(state, rid)["mistakes"]:
            pattern = " ".join(str(mistake.get("pattern") or "").split())
            if pattern:
                key = pattern.replace("_", " ").lower()
                seen = mistake.get("count")
                seen = seen if isinstance(seen, int) and not isinstance(seen, bool) and seen > 0 else 1
                counts[key] = counts.get(key, 0) + seen
                shown.setdefault(key, pattern)
    often = [key for key in counts if counts[key] >= C.RECURRING_MISTAKE_MIN]
    often.sort(key=lambda key: -counts[key])     # most frequent first; ties keep first-seen order
    return [shown[key] for key in often[:RECURRING_SHOWN]]


def _shaky_prerequisites(state, cur, cid, today):
    """Direct prerequisites the tutor should not take for granted, with the reason."""
    out = []
    for pid in cur.prereqs(cid):
        row = store.row(state, pid)
        overdue = max(0, clock.days_between(row["due"], today) or 0)
        if row["attempts"] == 0:
            reason = "unverified placement" if row["seeded"] else "not started"
        elif row["mastery"] < C.GATE:
            reason = "mastery %.2f" % _two_places(row["mastery"])
        elif overdue > C.OVERDUE_GRACE_DAYS:
            reason = "review overdue %d days" % overdue
        else:
            continue
        out.append({"id": pid, "title": cur.meta(pid)["title"], "reason": reason})
    return out


def _what_worked(state, cur, cid):
    """Explanation strategies that landed: for this concept, and lately on any concept."""
    rows = state.get("concepts") or {}
    used = []
    for rid, row in rows.items():
        strategy = (row.get("explain") or {}).get("worked") if isinstance(row, dict) else None
        if strategy:
            used.append((row.get("lesson_done") or "", _position(cur, rid), strategy))
    # Newest lesson first; on the same day, the concept later in the curriculum first.
    used.sort(key=lambda item: (item[0], item[1]), reverse=True)
    recent = []
    for _, _, strategy in used:
        if strategy not in recent:
            recent.append(strategy)
    return {"this_concept": ((rows.get(cid) or {}).get("explain") or {}).get("worked"),
            "recent": recent[:STRATEGIES_SHOWN]}


def _profile(state):
    learner = state.get("learner") or {}
    out = {"goal": learner.get("goal"),
           "target": learner.get("target"),
           "interests": learner.get("interests"),
           "notes": [note.get("text") for note in (learner.get("notes") or [])[:NOTES_IN_BRIEF]
                     if isinstance(note, dict)]}
    if placement.placed(state):
        record = state["onboarding"]["placement"]
        out["placement"] = {"rung": record.get("rung"), "correct": record.get("correct"),
                            "total": record.get("total")}
    return out


# --- the plan --------------------------------------------------------------------------

def _plan(state, cur, cid, purpose, band, row, info, mistakes, shaky, situation):
    notes = []
    if info["status"] == "locked" and purpose not in ("testout",):
        notes.append("Locked: teach or review the prerequisites under blocked_by first"
                     + session.testout_offer(state, cur, cid, situation["today"]))
    missed_twice = _missed_twice_today(row, situation["today"])
    if missed_twice:
        notes.append(MISSED_TWICE_NOTE)
    if purpose in LESSON_PURPOSES:
        plan = _lesson_plan(state, cur, cid, purpose, band, row, mistakes, notes, situation)
        if missed_twice:
            plan["missed_twice_today"] = True
        return plan

    kind = QUIZ_KIND_FOR[purpose]
    mix = dict(QUIZ_MIX[kind])
    n_questions = C.QUIZ_KINDS[kind][0]
    difficulty = DIFFICULTY_BY_BAND[band]
    attempted = row["attempts"] > 0
    plan = {"kind": kind}
    if missed_twice:
        plan["missed_twice_today"] = True
    if purpose == "testout":
        # A test-out claims the concept is already known, so it is never pitched
        # at beginner level, whatever the (empty) record says.
        if band == "low":
            difficulty = DIFFICULTY_BY_BAND["mid"]
        if attempted:
            notes.append("Already quizzed: a test-out is only for a concept never attempted. "
                         "Use a standard quiz or a review.")
        elif situation["capstone"]:
            # The capstone's test-out samples the whole subject, at the kind's maximum length.
            n_questions = C.QUIZ_KINDS["testout"][2]
            transfer = QUIZ_MIX["testout"]["transfer"]
            mix = {"across_modules": n_questions - transfer, "transfer": transfer}
            left = placement.subject_left_out(cur, cid)
            plan["modules"] = _module_titles(cur, cur.domain(cid), skip=left["ids"])
            credited = len(placement.subject_credit_ids(state, cur, cid))
            notes.append("Sample across the modules listed, one question each where you can; "
                         "the transfer questions should combine modules.")
            leave = [title for each, title in zip(left["ids"], left["titles"]) if each != cid]
            if leave:
                plan["leave_out"] = leave
                notes.append("Ask nothing about the topics under leave_out: they rest on %s, so a pass does not "
                             "credit them, and they are taught once that is in place."
                             % ", ".join(_domain_name(cur, d) for d in left["waits_for"]))
            if credited:
                notes.append("A pass (%d%% or more) places %d concepts (the rest of the subject and what it "
                             "builds on) as placed, unverified." % (_percent(C.PASS_FRACTION), credited))
        elif session.testout_outside(state, cur, cid, situation["today"]):
            notes.append("quiz new refuses this test-out (E_TESTOUT_TOO_FAR)"
                         + session.testout_offer(state, cur, cid, situation["today"]))
        else:
            unstarted = [aid for aid in cur.ancestors(cid)
                         if store.row(state, aid)["attempts"] == 0 and not store.row(state, aid)["seeded"]
                         and cur.domain(aid) == cur.domain(cid)]
            if unstarted:
                notes.append("A pass (%d%% or more) also marks %d unstarted prerequisites as placed, unverified."
                             % (_percent(C.PASS_FRACTION), len(unstarted)))
    elif purpose == "check":
        difficulty = DIFFICULTY_BY_BAND["mid"]      # the concept itself, not beyond it
        target = _check_target(state, cur, cid, situation["for"])
        if target:
            plan["for"] = target
        notes.extend(_check_notes(row, target))
    elif purpose in ("review", "retry") and not attempted:
        notes.append("Never quizzed: quiz new refuses kind %s here. Use a standard quiz." % kind)

    if purpose == "retry":
        last = situation["last"] or {}
        if last.get("transfer_missed"):
            mix = {"targeted": n_questions - 1, "transfer": 1}
            notes.append("The last quiz missed a transfer question: one of the %d is a fresh transfer "
                         "question; the rest target the listed mistakes with fresh numbers." % n_questions)
        elif mistakes:
            notes.append("One question per listed mistake, with fresh numbers; a transfer question is not required.")
        elif attempted:
            notes.append("No mistakes on record to target. Use a review instead.")
        if attempted and info["status"] == "completed":
            notes.append("Already completed: no retry is needed; a review comes when it is due.")
    elif purpose == "review" and situation["after_check"]:
        plan["after_check"] = True
        notes.append("Placed, then its check showed it was never learned: teach it as a first lesson from "
                     "the listed mistakes (brief --for lesson), then quiz.")
    elif purpose == "review" and situation["relearn"]:
        plan["relearn"] = True
        notes.append("Mastery is low: re-teach from the listed mistakes first, then quiz.")
    elif purpose == "review" and situation["refresh"]:
        plan["refresh"] = True
        notes.append("The last quiz was not a pass: briefly re-teach from the listed mistakes, then quiz.")
    elif mistakes:
        notes.append("Re-test the listed mistakes with fresh numbers.")
    if shaky and "below" in mix:
        notes.append("Aim the 'below' questions at the shaky prerequisites.")
    if row.get("last_quiz") or row.get("last_testout"):
        notes.append("Write new questions: questions from the last quiz, or from any quiz on it today, are rejected.")
    plan.update({"n_questions": n_questions, "mix": mix, "difficulty": list(difficulty), "notes": notes})
    return plan


def _lesson_plan(state, cur, cid, purpose, band, row, mistakes, notes, situation):
    depth_band = band
    plan = {}
    if situation["after_check"]:
        plan["after_check"] = True
        notes.append("Placed, but its check showed it was never learned: teach it as a first lesson, "
                     "starting from the mistakes the check recorded, at standard depth; then a quiz.")
    if situation["relearn"]:
        plan["relearn"] = True
        notes.append("Re-teach from the recorded mistakes first: for each one, show where it goes wrong "
                     "and the right method, then a fresh example; then a review quiz.")
    elif situation["reteach"]:
        plan["reteach"] = True
        notes.append("Already completed: teach it again from the recorded mistakes (a repeat lesson earns "
                     "no XP), then offer a review quiz.")
    elif _warm_start(state, cur, cid, row) and not situation["after_check"]:
        # Placed past everything this builds on: start one band up, and drop back
        # if the first "your turn" goes wrong.
        plan["warm_start"] = True
        depth_band = BANDS[min(len(BANDS) - 1, BANDS.index(band) + 1)]
    plan["depth"] = DEPTH_BY_BAND[depth_band]
    plan["reinforce"] = True if mistakes and not (situation["relearn"] or situation["reteach"]
                                                  or situation["after_check"]) else None
    if situation["capstone"]:
        plan["capstone"] = True
        plan["modules"] = _module_titles(cur, cur.domain(cid))
        notes.append("A synthesis lesson: connect the modules listed through problems that need several "
                     "of them; the capstone quiz then samples the whole subject.")
    if purpose == "explain":
        plan["rungs_used"] = (row.get("explain") or {}).get("rungs")
    plan["notes"] = notes
    return plan


def _warm_start(state, cur, cid, row):
    """A concept never started whose every prerequisite was placed (and, if since
    quizzed, is completed): the learner was placed past what it rests on."""
    if row["attempts"] > 0 or row["seeded"]:
        return False
    prerequisites = cur.prereqs(cid)
    if not prerequisites:
        return False
    for pid in prerequisites:
        prow = store.row(state, pid)
        if not prow["seeded"]:
            return False
        if prow["attempts"] > 0 and not mastery.at_gate(prow["mastery"]):
            return False
    return True


def _check_target(state, cur, cid, for_concept):
    """{"id", "title"} of the concept a check is for: the one named, else the first
    concept waiting on this one (never started, not placed)."""
    if for_concept and cur.has(for_concept):
        return {"id": for_concept, "title": cur.meta(for_concept)["title"]}
    for did in sorted(cur.dependents(cid), key=lambda each: _position(cur, each)):
        drow = store.row(state, did)
        if drow["attempts"] == 0 and not drow["seeded"]:
            return {"id": did, "title": cur.meta(did)["title"]}
    return None


def _check_notes(row, target):
    if row["attempts"] > 0 or not row["seeded"]:
        return ["Not a placed, unquizzed concept: quiz new refuses --kind check here. Use --kind standard."]
    total = C.QUIZ_KINDS["check"][0]
    needed = _correct_needed(total)
    after = (" before %s" % target["title"]) if target else ""
    return ["A measurement, not a lesson: ask the questions without teaching first; teach afterwards "
            "from what they show.",
            "%d of %d or better keeps it placed; fewer means it is learned properly%s." % (needed, total, after)]


def _correct_needed(total):
    """The fewest right answers out of `total` that hold a concept on a first quiz,
    counting the worst case: the wrong answers fall on the transfer questions first."""
    transfer = QUIZ_MIX["check"]["transfer"]
    for right in range(total + 1):
        wrong = total - right
        wrong_transfer = min(wrong, transfer)
        answers = ([(n >= wrong_transfer, True) for n in range(transfer)]
                   + [(n >= wrong - wrong_transfer, False) for n in range(total - transfer)])
        window = []
        for correct, is_transfer in answers:
            window = mastery.push_window(window, correct, is_transfer)
        if mastery.at_gate(mastery.composite(window)):
            return right
    return total


def _missed_twice_today(row, today):
    """The two newest quizzes on this concept were both missed, both today (a milestone,
    a look back rather than a test, does not count)."""
    recent = [quiz for quiz in (row.get("recent") or []) if isinstance(quiz, dict)][:2]
    if len(recent) < 2:
        return False
    day = today.isoformat() if hasattr(today, "isoformat") else str(today)
    return all(str(quiz.get("date"))[:10] == day and quiz.get("kind") != "milestone"
               and not session.quiz_passed(quiz) for quiz in recent)


def _module_titles(cur, domain, skip=()):
    """The subject's module titles in order, leaving out a module that holds only its capstone
    (or only concepts in `skip`)."""
    titles = []
    for entry in cur.domains():
        if entry["domain"] != domain:
            continue
        for module in entry["modules"]:
            ids = cur.module_concepts(module["id"])
            if ids and all(_kind(cur, each) == "capstone" or each in skip for each in ids):
                continue
            titles.append(module["title"])
    return titles


def _domain_name(cur, domain):
    for entry in cur.domains():
        if entry["domain"] == domain:
            return entry.get("display_name") or domain
    return domain


# --- helpers ---------------------------------------------------------------------------

def _last_quiz_passed(row):
    """Was the last quiz on this concept a pass? The newest `recent` entry says so when it
    carries "passed" (a mixed sheet's share may pass with one slip); otherwise streak 0
    means it was not, and neither was a newest entry under PASS_FRACTION."""
    recent = row.get("recent") or []
    if recent and isinstance(recent[0], dict) and isinstance(recent[0].get("passed"), bool):
        return recent[0]["passed"]
    if row["streak"] == 0:
        return False
    if recent and isinstance(recent[0], dict):
        percent = recent[0].get("percent")
        if isinstance(percent, (int, float)) and percent < C.PASS_FRACTION * PERCENT:
            return False
    return True


def _kind(cur, cid):
    return cur.kind(cid)


def _position(cur, cid):
    return cur.position(cid)


def _two_places(x):
    """Round half up to two decimals, for display."""
    return math.floor(float(x) * 100 + 0.5) / 100


def _percent(fraction):
    return int(math.floor(fraction * 100 + 0.5))


def _without_empty(value):
    """A copy with None, "", [] and {} removed at every depth. 0 and False are kept."""
    if isinstance(value, dict):
        cleaned = {key: _without_empty(item) for key, item in value.items()}
        return {key: item for key, item in cleaned.items() if item not in (None, "", [], {})}
    if isinstance(value, list):
        cleaned = [_without_empty(item) for item in value]
        return [item for item in cleaned if item not in (None, "", [], {})]
    return value
