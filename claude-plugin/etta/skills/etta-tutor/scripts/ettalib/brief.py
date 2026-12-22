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
MISTAKES_KEPT) in a short form. These are:
  relearn   a quizzed concept whose mastery fell under BAND_LOW
  reteach   "teach me again" on a concept already completed
  refresh   a review whose last quiz was not a pass
  after_check  a lesson or review on a placed concept whose check showed it was
            never learned (taught as a first lesson, pitched no higher than mid)

A concept not yet quizzed has no mastery of its own to go by, so its band comes
from what it rests on: mid when every direct prerequisite is held, or when its
last test-out came close (WARM_START_TESTOUT_SHARE); low otherwise. A warm start
(placed past everything it rests on, or that near miss) says the learner is past
the beginner stage, but a concept never quizzed is never pitched above the mid
band. A review or retry after a miss is pitched one band lower than its mastery.

A capstone's lessons and quizzes list the subject's modules and spread across
them; its test-out samples them at the kind's maximum length. A "check" is the
first real test of a placed concept: a measurement, asked without teaching first.

`build` only reads.

This module owns the shape and the wording of the brief, and the choices that exist
only for the tutor: the band a lesson or quiz is pitched at, the mix of questions, and
the notes. It does not own where the learner stands: status, held and due come from
session, mastery bands from mastery, what a test-out credits from placement. It never
changes the state (`_would_unlock` tries a pass on a copy) and never writes a file; of
the learner's files it reads only the quiz records, and only when `home` is given.

What a reviewer should hold this module to:
  - a missing or unreadable quiz record makes the brief say less, never fail (`_Records`);
  - the sections come in a fixed order (see `build`), with the mistakes moved to the
    front for a lesson or review that re-teaches, and the keys inside each section in
    the order they are set: the command line prints them as built;
  - empty values (None, "", [], {}) are dropped at every depth, while 0 and False stay
    (`_without_empty`), so a key set to None on purpose is a key left out;
  - the lists that grow with the learner's record (mistakes, prerequisites, blockers,
    notes, recent quizzes, what a pass would open) are capped by named constants;
  - four rules are stated a second time here and must change together with their first
    statement: `_last_quiz_passed` (session's `_View.last_quiz_passed`),
    `_shaky_prerequisites` (session's `_View.held`, read here from the stored row),
    `_check_first` (the plan's one-check-a-day rule in session's `_plan`), and what a
    single concept's test-out places in `_concept_testout_places` (the quiz flow's
    `_snapshot`).

Reading order: `build`, which gathers the facts and lists the sections; the section
functions under "sections" in the order `build` names them; then `_plan` (a quiz) and
`_lesson_plan` (a lesson), with `_testout_plan` and `_retry_plan` for those two kinds
of quiz. The helpers at the end are small and independent.
"""

import copy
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
FIRST_BAND_MAX = "mid"      # a concept never quizzed is never pitched above this band

MISTAKE_FIELDS = ("date", "day", "q", "a", "correct", "pattern", "note", "count")
RECURRING_SHOWN = 5
LEADS_TO_SHOWN = 6          # concepts listed under concept.leads_to
ALSO_NEEDS_SHOWN = 2        # other missing prerequisites named per leads_to entry (the rest are counted)
PREREQS_SHOWN = 8           # prerequisites listed with their standing
SHAKY_SHOWN = 6             # shaky prerequisites listed (the rest are counted in "shaky_more")
NOTES_IN_BRIEF = 5
STRATEGIES_SHOWN = 3
PERCENT = 100
# A failed test-out with at least this share of answers right shows the learner is past the
# beginner stage: the concept starts at the middle band, with a warm start.
WARM_START_TESTOUT_SHARE = 0.6
HARD_EASE = 2.0             # an ease under this means the concept has proved hard: reviews pitch one band down
RECENT_TRANSFER_QUIZZES = 3     # recorded quizzes read for recent transfer settings, besides the last test-out
RECENT_TRANSFER_SHOWN = 4       # transfer prompts listed under plan.recent_transfer
RECENT_TRANSFER_CHARS = 120     # each of those prompts is cut to this many characters
WOULD_UNLOCK_SHOWN = 6      # titles listed under a test-out's plan.would_unlock (the rest are counted)
RETRY_TARGET = C.QUIZ_KINDS["retry"][0]     # a retry's usual length ...
RETRY_LONGEST = C.QUIZ_KINDS["retry"][2]    # ... and the longest one quiz new accepts
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
# Advice, not a lock: there is no daily limit on quizzes, but a third miss in a row is
# usually a sign that the explanation is not landing.
MISSED_TWICE_NOTE = ("The last two quizzes on this concept, both today, were missed. A third miss in a row "
                     "usually means the explanation is not landing, not that the learner needs more tries. "
                     "Suggest one of: re-teaching it from a different angle (the next rung of the explanation "
                     "ladder), a break, or switching to something else for a while and coming back. Leave the "
                     "choice to the learner: another quiz now is allowed, with fresh questions.")
WARM_START_QUIZ_NOTE = ("Warm start: pitched at the middle band; if the lesson dropped back to the plain "
                        "version, keep to the lower end of this range.")
BAND_DOWN_NOTE = ("Pitched one band down: the last quiz on it was missed (or it has proved hard); "
                  "rebuild confidence before testing.")
BELOW_NOTE = ("Keep the 'below' questions on this concept's own objectives: a miss on a prerequisite question "
              "would count against this concept. Check a shaky prerequisite aloud instead.")
CHECK_BELOW_NOTE = ("All six questions test the placed concept itself, the 'below' one included: a miss on a "
                    "prerequisite question would count against it.")
RETEST_NOTE = "Re-test the listed mistakes that fall within this concept's objectives, as new problems."
STALE_NOTE = ("Write new problems, not new wording: questions from the concept's recent quizzes, close copies "
              "included, are rejected.")


def build(state, cur, cid, purpose, today, home=None, for_concept=None):
    """The brief for one concept and one purpose (see PURPOSES).

    `home` is optional: with it, the learner's quiz records on the concept are
    read (the last quiz's score, the last test-out, recent transfer questions).
    `for_concept` names the concept a "check" is for (the session item's
    "for"); without it, the first concept waiting on this one is named.
    """
    if purpose not in PURPOSES:
        raise EttaError("E_BAD_PURPOSE", "Unknown brief purpose %r." % (purpose,),
                        "Use one of: %s." % ", ".join(PURPOSES))
    concept = cur.concept(cid)
    row = store.row(state, cid)
    info = session.status(state, cur, cid, today)
    records = _Records(home)
    testout = _testout(records, row)
    attempted = row["attempts"] > 0
    after_check = session.failed_check(row)
    band, band_from = _band(state, cur, cid, today, row, testout, after_check)
    capstone = _kind(cur, cid) == "capstone"
    last = _last_quiz(records, row, cid)

    rounded = mastery.round_mastery(row["mastery"])
    relearn = attempted and rounded < C.BAND_LOW and purpose in LESSON_PURPOSES + ("review",)
    reteach = (attempted and not relearn and purpose in LESSON_PURPOSES
               and info["status"] == "completed")
    refresh = (attempted and not relearn and purpose == "review" and not _last_quiz_passed(row))
    lead = relearn or reteach or refresh or (after_check and purpose in LESSON_PURPOSES + ("review",))

    mistakes = _mistakes_shown(row, lead)
    # A prerequisite never started that keeps this concept locked is already
    # named under learner.blocked_by; it is not listed twice.
    shaky = [item for item in _shaky_prerequisites(state, cur, cid, today)
             if not (item["reason"] == "not started" and item["id"] in info["blocked_by"])]
    struggle = session.struggling(state, cur, cid, today)
    # What the plan functions need to know about this brief besides the concept and its row,
    # gathered once: which kind of re-teach it is (relearn, reteach, refresh, after_check),
    # whether the concept is a capstone, what the records say (the last quiz, the last
    # test-out), the concept a check is for, and `places`, where _capstone_places keeps its
    # answers for _learner, _route and the plan to share.
    situation = {"relearn": relearn, "reteach": reteach, "refresh": refresh, "capstone": capstone,
                 "last": last, "for": for_concept, "today": today, "after_check": after_check,
                 "warm_start": _warm_start(state, cur, cid, row, home), "testout": testout,
                 "records": records, "places": {}}

    learner = _learner(state, cur, cid, row, info, band, today, last, purpose, records, testout,
                       situation["places"])
    learner["band_from"] = band_from
    sections = [
        ("purpose", purpose),
        ("concept", _concept(state, cur, cid, concept, today, capstone)),
        ("learner", learner),
        ("mistakes", mistakes),
        ("recurring_patterns", _recurring_patterns(state, cur, cid)),
        ("shaky_prerequisites", shaky[:SHAKY_SHOWN]),
        ("shaky_more", max(0, len(shaky) - SHAKY_SHOWN) or None),
        ("what_worked", _what_worked(state, cur, cid)),
        ("profile", _profile(state)),
        ("struggle", struggle if struggle["flag"] else None),
        ("plan", _plan(state, cur, cid, purpose, band, row, info, mistakes, shaky, situation)),
    ]
    if purpose == "explain":
        sections.append(("route", _route(state, cur, cid, today, situation["places"])))
    if lead:
        # A re-teach starts from what went wrong: the mistakes come first.
        order = ["purpose", "mistakes", "recurring_patterns"]
        sections.sort(key=lambda item: order.index(item[0]) if item[0] in order else len(order))
    return _without_empty(dict(sections))


def _band(state, cur, cid, today, row, testout, after_check):
    """(band, band_from): the mastery band the brief is pitched at and, for a concept never
    quizzed, what the band was read from ("prerequisites", "test-out" or None; see
    _starting_band). A quizzed concept's band is its own mastery's, and band_from is None."""
    if row["attempts"] > 0:
        band = mastery.band(row["mastery"])
        if after_check and band == "high":
            # Never taught, and just measured below the gate at a mid level: pitch it there,
            # not one band above what the check found.
            band = "mid"
        return band, None
    return _starting_band(state, cur, cid, today, testout)


def _mistakes_shown(row, lead):
    """The recorded mistakes the brief lists: the newest MISTAKES_IN_BRIEF in full and, when
    the brief leads with them (`lead`: a re-teach), every older one kept, in a short form."""
    # Rebuilt key by key so the question reads before the answer (saved JSON is alphabetical).
    mistakes = [_mistake(mistake) for mistake in row["mistakes"][:C.MISTAKES_IN_BRIEF]]
    if lead:
        # A re-teach works from every distinct mistake kept, not only the newest few;
        # the older ones come in a short form, to keep the brief small.
        mistakes += [_mistake(mistake, short=True)
                     for mistake in row["mistakes"][C.MISTAKES_IN_BRIEF:C.MISTAKES_KEPT]]
    for shown, mistake in zip(mistakes, row["mistakes"]):
        if session.mistake_settled(row, mistake):
            shown["settled"] = True     # history: passed quizzes have followed it (see _live)
    return mistakes


def _live(mistakes):
    """Is any listed mistake still one to work on (not marked settled)?"""
    return any(not mistake.get("settled") for mistake in mistakes)


def leads_to(state, cur, cid, today):
    """What builds directly on this concept: [{"title", "also_needs"}] in course order, at most
    LEADS_TO_SHOWN. `also_needs` names its other prerequisites the learner does not hold (at
    most ALSO_NEEDS_SHOWN; `also_needs_more` counts the rest), so an empty list means that
    completing this concept opens it. The brief leaves an empty list out, like every empty field.
    """
    dependents = sorted(cur.dependents(cid), key=cur.position)[:LEADS_TO_SHOWN]
    others = []
    for did in dependents:
        others.extend(pid for pid in cur.prereqs(did) if pid != cid and pid not in others)
    held = {pid: session.held(state, cur, pid, today) for pid in others}
    out = []
    for did in dependents:
        missing = [pid for pid in cur.prereqs(did) if pid != cid and not held[pid]]
        entry = {"title": cur.meta(did)["title"],
                 "also_needs": [cur.meta(pid)["title"] for pid in missing[:ALSO_NEEDS_SHOWN]]}
        if len(missing) > ALSO_NEEDS_SHOWN:
            entry["also_needs_more"] = len(missing) - ALSO_NEEDS_SHOWN
        out.append(entry)
    return out


def _mistake(mistake, short=False):
    """One stored mistake for the brief, fields in reading order. `short` keeps the date, the
    pattern and the count; when no pattern was named, the question, the answer given and the
    right answer instead, so an older blank still reads as a mistake to cover."""
    out = {field: mistake.get(field) for field in MISTAKE_FIELDS}
    out["day"] = _day(out["date"])
    if short:
        if out.get("pattern"):
            keep = ("date", "day", "pattern", "count")
        else:
            keep = ("date", "day", "q", "a", "correct", "count")
        out = {field: out[field] for field in keep}
    if not (isinstance(out.get("count"), int) and out["count"] > 1):
        out.pop("count", None)
    return out


# --- sections --------------------------------------------------------------------------

def _concept(state, cur, cid, concept, today, capstone):
    """The "concept" section: what the concept is (from the curriculum), where its
    prerequisites stand for this learner, and what it leads to. A capstone's prerequisites are
    only counted: its plan lists the subject's modules instead."""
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
                                 "mastery": mastery.shown(store.row(state, pid)["mastery"],
                                                          found[pid]["status"] == "completed")}
                                for pid in prerequisites[:PREREQS_SHOWN]]
        if len(prerequisites) > PREREQS_SHOWN:
            out["n_prerequisites"] = len(prerequisites)
    out["leads_to"] = leads_to(state, cur, cid, today)
    return out


def _learner(state, cur, cid, row, info, band, today, last, purpose, records, testout, places):
    """The "learner" section: where the learner stands on this concept.

    The keys are set in the order the tutor reads them, and build adds band_from afterward;
    _without_empty then drops whatever is empty. The schedule fields (streak, ease, days
    since the last quiz, next review) are given only for a concept that has been quizzed.
    For `--for explain`, each blocker comes with what would clear it (_clear_with)."""
    attempted = row["attempts"] > 0
    blocked = info["blocked_by"]
    if purpose == "explain":
        # Why it is locked, and what would clear each blocker.
        shown_blocked = [{"title": cur.meta(pid)["title"], "clear_with": _clear_with(state, cur, cid, pid, places)}
                         for pid in blocked[:SHAKY_SHOWN]]
    else:
        shown_blocked = [cur.meta(pid)["title"] for pid in blocked[:SHAKY_SHOWN]]
    out = {"status": info["status"],
           "unverified": True if info["unverified"] else None,
           "review_due": True if info["review_due"] else None,
           "blocked_by": shown_blocked,
           "blocked_more": max(0, len(blocked) - SHAKY_SHOWN) or None,
           "mastery": mastery.shown(row["mastery"], info["status"] == "completed"),
           "band": band,
           "attempts": row["attempts"]}
    if attempted:
        out["streak"] = row["streak"]
        out["ease"] = _two_places(row["ease"])
        out["days_since_last"] = clock.days_between(row["last_attempt"], today)
        # A placed concept never comes due, so its stored date would only mislead.
        out["next_review"] = row["due"]
    if last is not None:
        out["last_quiz"] = {key: last[key] for key in ("date", "percent") if key in last}
    if testout is not None:
        out["testout"] = {"date": testout["date"],
                          "score": "%d of %d" % (testout["correct"], testout["total"]),
                          "passed": testout["passed"],
                          "needed": _needed_said(testout["total"])}
    if purpose == "check" and row["seeded"]:
        out["placed_by"] = _placed_by(records, cur, row)
    out["recent"] = [_dated(quiz) for quiz in (row.get("recent") or [])
                     if isinstance(quiz, dict)][:C.RECENT_QUIZZES_KEPT]
    out["completed_on"] = row.get("completed_on")
    return out


def _dated(entry):
    """A copy of a dated entry with its day of the week ("Tuesday, January 5") beside its date."""
    out = {"date": entry.get("date"), "day": _day(entry.get("date"))}
    out.update((key, value) for key, value in entry.items() if key not in out)
    return out


def _placed_by(records, cur, row):
    """How a placed concept came to be placed, in words: "placement", "the Trigonometry Capstone
    test-out on January 4" (when `seeded_by` holds the test-out's quiz id), "a test-out", or
    "placement or a test-out" when the row does not say."""
    source = row.get("seeded_by")
    if not source or not isinstance(source, str):
        return "placement or a test-out"
    if source == "placement":
        return "placement"
    if not source.startswith("q-"):
        return "a test-out"
    record = records.get(source)
    title = record.get("title")
    if not title and cur.has(record.get("concept")):
        title = cur.meta(record["concept"])["title"]
    when = _day(record.get("date") or _date_of(source), weekday=False)
    text = "the %s test-out" % title if title else "a test-out"
    return text + (" on %s" % when if when else "")


def _last_quiz(records, row, cid):
    """What is known about the last recorded quiz on this concept, or None.

    {"date", "percent" (when the record is found)}. A sheet covering several
    concepts (mixed, milestone) is read for this concept's questions only, as the
    share of them answered right; a question the quiz left out of its count
    ("set_aside") is left out here as well. Without the record, the date comes from
    the quiz id.
    """
    quiz_id = row.get("last_quiz")
    if not quiz_id:
        return None
    record = records.get(quiz_id)
    out = {"date": record.get("date") or _date_of(quiz_id)}
    if record.get("kind") in MULTI_CONCEPT_KINDS:
        results = {r.get("id"): r for r in record.get("results") or [] if isinstance(r, dict)}
        mine = [q for q in record.get("questions") or [] if isinstance(q, dict) and q.get("concept_id") == cid]
        if mine and all(q.get("id") in results for q in mine):
            mine = [q for q in mine if not results[q["id"]].get("set_aside")]
            right = sum(1 for q in mine if results[q["id"]].get("verdict") == "correct")
            if mine:
                out["percent"] = int(math.floor(PERCENT * right / len(mine) + 0.5))
    if "percent" not in out:
        score = record.get("score") if isinstance(record.get("score"), dict) else {}
        percent = score.get("percent", record.get("percent"))
        if percent is not None:
            out["percent"] = percent
    if out["date"] is None:
        out.pop("date")
    return out


def _testout(records, row):
    """The concept's last test-out, read from its record: {"date", "correct", "total", "passed"},
    or None when there is none or its record cannot be read."""
    quiz_id = row.get("last_testout")
    if not quiz_id:
        return None
    record = records.get(quiz_id)
    score = record.get("score") if isinstance(record.get("score"), dict) else {}
    correct, total = score.get("correct"), score.get("total")
    if not (_count(correct) and _count(total) and total > 0):
        return None
    passed = record.get("passed")
    if not isinstance(passed, bool):
        passed = correct >= _needed(total)
    return {"date": record.get("date") or _date_of(quiz_id), "correct": correct, "total": total,
            "passed": passed}


def _recurring_patterns(state, cur, cid):
    """Error patterns seen at least twice across this concept and its direct prerequisites,
    leaving out a mistake its own concept's later quizzes have settled."""
    counts = {}
    shown = {}
    for rid in [cid] + cur.prereqs(cid):
        row = store.row(state, rid)
        for mistake in row["mistakes"]:
            pattern = " ".join(str(mistake.get("pattern") or "").split())
            if pattern and not session.mistake_settled(row, mistake):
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
            reason = "mastery %.2f" % mastery.shown(row["mastery"], mastery.at_gate(row["mastery"]))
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
    """The "profile" section: the learner's goal, target, interests, the newest teaching notes,
    their stated preferences, and the placement result when a real placement was taken."""
    learner = state.get("learner") or {}
    out = {"goal": learner.get("goal"),
           "target": learner.get("target"),
           "interests": learner.get("interests"),
           "notes": [note.get("text") for note in (learner.get("notes") or [])[:NOTES_IN_BRIEF]
                     if isinstance(note, dict)],
           # How the learner has asked to be taught, newest first: followed in every sitting.
           "preferences": [item.get("text") for item in (learner.get("preferences") or [])[:C.PREFERENCES_KEPT]
                           if isinstance(item, dict)]}
    if placement.placed(state):
        record = state["onboarding"]["placement"]
        out["placement"] = {"rung": record.get("rung"), "correct": record.get("correct"),
                            "total": record.get("total")}
    return out


def _route(state, cur, cid, today, places):
    """For `--for explain`: how far the concept is, counted in concepts not yet held.

    {"to_learn": concepts on the way not held, the concept included; "by_subject": that
    count per subject in course order; "testouts": [{"title", "places"}] for each capstone
    test-out that would place some of them; "after_testouts": lessons left if all of those
    passed; "est_minutes": those lessons at NEW_MINUTES each}. None when nothing is left.
    `places` remembers _capstone_places answers for the rest of the brief.
    """
    held = {}
    for each in cur.ancestors(cid) + [cid]:
        held[each] = session.held(state, cur, each, today)
    wanted = set(each for each, known in held.items() if not known)
    if not wanted:
        return None
    subjects = sorted(set(cur.domain(each) for each in wanted), key=cur.domain_rank)
    by_subject = {}
    for domain in subjects:
        by_subject[_domain_name(cur, domain)] = sum(1 for each in wanted if cur.domain(each) == domain)
    testouts, covered = [], set()
    for domain in subjects:
        capstone = cur.capstone(domain)
        # A test-out on the concept's own subject would place the concept itself: it is listed only
        # when the concept is that capstone.
        if not capstone or (domain == cur.domain(cid) and capstone != cid):
            continue
        settled = _capstone_places(state, cur, capstone, places) & wanted
        if settled:
            testouts.append({"title": cur.meta(capstone)["title"], "places": len(settled)})
            covered |= settled
    after = len(wanted - covered)
    return {"to_learn": len(wanted), "by_subject": by_subject, "testouts": testouts,
            "after_testouts": after, "est_minutes": after * C.NEW_MINUTES}


def _capstone_places(state, cur, capstone, places):
    """What a pass on this capstone's test-out would settle: the concepts it credits, and the
    capstone itself unless it rests on a later subject (then it is neither credited nor quizzed).
    Kept in `places`, by capstone, for the rest of the brief."""
    if capstone not in places:
        found = set(placement.subject_credit_ids(state, cur, capstone))
        if capstone not in placement.subject_left_out(cur, capstone)["ids"]:
            found.add(capstone)
        places[capstone] = found
    return set(places[capstone])


def _clear_with(state, cur, cid, pid, places):
    """What would clear one prerequisite that blocks `cid`: "a lesson", or, for a prerequisite in
    another subject, that subject's capstone test-out when a pass on it would place it."""
    domain = cur.domain(pid)
    capstone = cur.capstone(domain)
    if capstone and domain != cur.domain(cid) and pid in _capstone_places(state, cur, capstone, places):
        return "the %s test-out" % cur.meta(capstone)["title"]
    return "a lesson"


# --- the plan --------------------------------------------------------------------------

def _plan(state, cur, cid, purpose, band, row, info, mistakes, shaky, situation):
    """The brief's plan: for a lesson, _lesson_plan's; for a quiz, its kind, length, mix of
    questions and difficulty, with the notes for the tutor (their order is part of the reply).

    A quiz starts from the kind's usual length and mix and the learner's band, and each
    paragraph below adjusts them for one circumstance: the purpose (a test-out, a check),
    a warm start, a capstone, a review after a miss, a retry. `pitch` is the band the
    difficulty is finally read from.
    """
    notes = []
    if info["status"] == "locked" and purpose not in ("testout",):
        notes.append("Locked: teach or review the prerequisites under blocked_by first"
                     + session.testout_offer(state, cur, cid, situation["today"]))
    missed_twice = session.missed_twice_today(row, situation["today"])
    if missed_twice:
        notes.append(MISSED_TWICE_NOTE)
    if purpose in LESSON_PURPOSES:
        plan = _lesson_plan(state, cur, cid, purpose, band, row, info, mistakes, notes, situation)
        if missed_twice:
            plan["missed_twice_today"] = True
        return plan

    kind = QUIZ_KIND_FOR[purpose]
    mix = dict(QUIZ_MIX[kind])
    n_questions = C.QUIZ_KINDS[kind][0]
    pitch = band
    attempted = row["attempts"] > 0
    plan = {"kind": kind}
    if missed_twice:
        plan["missed_twice_today"] = True
    if purpose == "testout":
        # A test-out claims the concept is already known, so it is never pitched
        # at beginner level, whatever the (empty) record says.
        pitch = _at_least(pitch, "mid")
        n_questions, mix = _testout_plan(state, cur, cid, row, plan, notes, situation, n_questions, mix)
    elif purpose == "check":
        pitch = "mid"       # the concept itself, not beyond it
        target = _check_target(state, cur, cid, situation["for"])
        if target:
            plan["for"] = target
        notes.extend(_check_notes(row, target))
    elif purpose in ("review", "retry") and not attempted:
        notes.append("Never quizzed: quiz new refuses kind %s here. Use a standard quiz." % kind)

    if purpose == "quiz" and not attempted and situation["warm_start"]:
        plan["warm_start"] = True
        pitch = "mid"
        notes.append(WARM_START_QUIZ_NOTE)
    if situation["capstone"] and purpose in ("quiz", "review"):
        pitch = _at_least(pitch, "mid")
        n_questions, mix = _capstone_quiz(cur, cid, purpose, kind, n_questions, plan, notes)
    lower = _one_band_down(pitch, purpose, row, situation["capstone"])
    stepped_down = lower != pitch
    pitch = lower

    recent_transfer = []
    if purpose in ("quiz", "review", "retry"):
        recent_transfer = _recent_transfer(situation["records"], row, cid)
        plan["recent_transfer"] = recent_transfer
    if purpose in ("review", "retry") and attempted:
        # What the coming quiz could do, so the tutor can answer before it is taken.
        plan["outlook"] = mastery.outlook(row["window"], info["status"] == "completed")

    if purpose == "retry":
        n_questions, mix = _retry_plan(row, info, mistakes, notes, bool(recent_transfer))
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
    elif _live(mistakes):
        notes.append(RETEST_NOTE)
    if stepped_down:
        notes.append(BAND_DOWN_NOTE)
    if "below" in mix and purpose == "check":
        if row["seeded"] and not attempted:
            notes.append(CHECK_BELOW_NOTE)
    elif "below" in mix and shaky:
        notes.append(BELOW_NOTE)
    if row.get("last_quiz") or row.get("last_testout") or row.get("quiz_ids"):
        notes.append(STALE_NOTE)
    plan.update({"n_questions": n_questions, "mix": mix, "difficulty": list(DIFFICULTY_BY_BAND[pitch]),
                 "notes": notes})
    return plan


def _capstone_quiz(cur, cid, purpose, kind, n_questions, plan, notes):
    """A capstone's quiz or review: the capstone stands for the whole subject, so the
    questions spread across its modules. Marks `plan`, adds the note and returns
    (n_questions, mix); a quiz (not a review) runs at the standard kind's maximum length."""
    plan["capstone"] = True
    plan["modules"] = _module_titles(cur, cur.domain(cid))
    transfer = QUIZ_MIX[kind]["transfer"]
    if purpose == "quiz":
        n_questions = C.QUIZ_KINDS["standard"][2]
        notes.append("Spread the questions across the modules listed, one each where you can; the transfer "
                     "questions combine modules. Completing the capstone completes the subject.")
    else:
        notes.append("Spread the questions across different modules, with the transfer question combining two.")
    return n_questions, {"across_modules": n_questions - transfer, "transfer": transfer}


def _one_band_down(pitch, purpose, row, capstone):
    """The band a quiz is pitched at once a miss is allowed for: one band under `pitch` for a
    review or retry of a quizzed concept whose last quiz was not a pass, or which has proved
    hard (ease under HARD_EASE); a capstone's review never goes under mid. Otherwise `pitch`."""
    after_a_miss = (purpose in ("review", "retry") and row["attempts"] > 0
                    and (not _last_quiz_passed(row) or row["ease"] < HARD_EASE))
    if not after_a_miss:
        return pitch
    lower = BANDS[max(0, BANDS.index(pitch) - 1)]
    if capstone and purpose == "review":
        lower = _at_least(lower, "mid")
    return lower


def _retry_plan(row, info, mistakes, notes, have_transfer):
    """(n_questions, mix) of a retry, with its notes: k of the n questions are transfer
    questions when the concept cannot be completed without them (mastery.retry_transfer_needed),
    trying the usual length first and then the longest a retry may be."""
    attempted = row["attempts"] > 0
    if not attempted:
        return RETRY_TARGET, dict(QUIZ_MIX["retry"])
    n = RETRY_TARGET
    k = mastery.retry_transfer_needed(row["window"], n)
    if k is None:
        n = RETRY_LONGEST
        k = mastery.retry_transfer_needed(row["window"], n)
    if k is None:
        n = RETRY_TARGET
        mix = dict(QUIZ_MIX["retry"])
        notes.append("No retry of this size can complete it today: offer it as practice before the next review, "
                     "and say so.")
    elif k >= 1:
        mix = {"targeted": n - k, "transfer": k}
        where = " (see recent_transfer)" if have_transfer else ""
        if k == n:
            notes.append("All %d are transfer questions in a setting different from the one missed%s: that is "
                         "where the concept falls short." % (n, where))
        else:
            notes.append("%d of the %d are transfer questions in a setting different from the one missed%s: that "
                         "is where the concept falls short; the rest target the listed mistakes that fall within "
                         "this concept's objectives, as new problems." % (k, n, where))
    else:
        mix = {"targeted": n}
        if mistakes:
            notes.append("One question per listed mistake that falls within this concept's objectives, as a new "
                         "problem; a transfer question is not required.")
        else:
            notes.append("No mistakes on record to target. Use a review instead.")
    if info["status"] == "completed":
        notes.append("Already completed: no retry is needed; a review comes when it is due.")
    return n, mix


def _testout_plan(state, cur, cid, row, plan, notes, situation, n_questions, mix):
    """The test-out part of the plan: what a pass places and opens, and how long it takes.
    Returns (n_questions, mix).

    Four cases, tried in this order: a concept already quizzed (no test-out), a capstone
    (the whole subject), a concept resting on a subject the learner does not hold (quiz new
    would refuse it), and a single concept. `placed` is what a pass would mark as placed,
    or None when no test-out can be taken.
    """
    today = situation["today"]
    placed = None
    if row["attempts"] > 0:
        notes.append("Already quizzed: a test-out is only for a concept never attempted. "
                     "Use a standard quiz or a review.")
    elif situation["capstone"]:
        n_questions, mix, placed = _capstone_testout(state, cur, cid, plan, notes)
    elif session.testout_outside(state, cur, cid, today):
        notes.append("quiz new refuses this test-out (E_TESTOUT_TOO_FAR)"
                     + session.testout_offer(state, cur, cid, today))
    else:
        placed = _concept_testout_places(state, cur, cid, notes)
    if placed is not None:
        plan["est_minutes"] = session.TESTOUT_MINUTES["capstone" if situation["capstone"] else "concept"]
        _say_what_opens(state, cur, cid, placed, today, plan, notes)
    testout = situation["testout"]
    if testout is not None and testout["total"] < C.QUIZ_KINDS["testout"][1]:
        notes.append("Last test-out on %s: %d of %d, too few answers to count (%s needed); write fresh "
                     "questions." % (_day(testout["date"]) or testout["date"], testout["correct"],
                                     testout["total"], _needed_said(testout["total"])))
    elif testout is not None:
        notes.append("Last test-out on %s: %d of %d, %d needed; write fresh questions."
                     % (_day(testout["date"]) or testout["date"], testout["correct"], testout["total"],
                        _needed(testout["total"])))
    opens = session.testout_reopens(state, cur, cid, today) if row["attempts"] == 0 else None
    if opens is not None:
        notes.append("quiz new refuses this test-out until %s (E_TESTOUT_LIMIT): the wait grows after each "
                     "test-out that is not passed. Offer the lesson meanwhile." % opens.isoformat())
    return n_questions, mix


def _capstone_testout(state, cur, cid, plan, notes):
    """A capstone's test-out: it samples the whole subject, at the kind's maximum length.
    Marks `plan` (the modules to sample, the topics to leave out), adds the notes and
    returns (n_questions, mix, the ids a pass would place)."""
    n_questions = C.QUIZ_KINDS["testout"][2]
    transfer = QUIZ_MIX["testout"]["transfer"]
    mix = {"across_modules": n_questions - transfer, "transfer": transfer}
    left = placement.subject_left_out(cur, cid)
    plan["modules"] = _module_titles(cur, cur.domain(cid), skip=left["ids"])
    placed = placement.subject_credit_ids(state, cur, cid)
    notes.append("Sample across the modules listed, one question each where you can; "
                 "the transfer questions should combine modules.")
    leave = [title for each, title in zip(left["ids"], left["titles"]) if each != cid]
    if leave:
        plan["leave_out"] = leave
        notes.append("Ask nothing about the topics under leave_out: they rest on %s, so a pass does not "
                     "credit them, and they are taught once that is in place."
                     % ", ".join(_domain_name(cur, d) for d in left["waits_for"]))
    if placed:
        notes.append(_credit_note(cur, cid, placed))
    if cid in left["ids"]:
        placed = list(placed)       # the capstone itself is not credited by a pass
    else:
        placed = list(placed) + [cid]
    return n_questions, mix, placed


def _concept_testout_places(state, cur, cid, notes):
    """What a pass on one concept's test-out would place: the concept and its prerequisites
    in the same subject that the learner has not started (said in a note when there are any)."""
    # The same test as the quiz flow's (quizflow._snapshot): a lesson begun is not unstarted.
    unstarted = [aid for aid in cur.ancestors(cid)
                 if placement.untouched(store.row(state, aid)) and cur.domain(aid) == cur.domain(cid)]
    if unstarted:
        notes.append("A pass (%d%% or more) also marks %d unstarted %s as placed, unverified."
                     % (_percent(C.PASS_FRACTION), len(unstarted),
                        "prerequisite" if len(unstarted) == 1 else "prerequisites"))
    return unstarted + [cid]


def _say_what_opens(state, cur, cid, placed, today, plan, notes):
    """Put what a pass would open into the plan (would_unlock, would_unlock_more) and into a
    note: the first WOULD_UNLOCK_SHOWN titles, the rest counted. Nothing when it opens nothing."""
    opened = _would_unlock(state, cur, cid, placed, today)
    if opened:
        plan["would_unlock"] = opened[:WOULD_UNLOCK_SHOWN]
        plan["would_unlock_more"] = max(0, len(opened) - WOULD_UNLOCK_SHOWN) or None
        more = "; and %d more" % (len(opened) - WOULD_UNLOCK_SHOWN) if len(opened) > WOULD_UNLOCK_SHOWN else ""
        notes.append("A pass would open: %s%s." % ("; ".join(opened[:WOULD_UNLOCK_SHOWN]), more))


def _credit_note(cur, cid, credited):
    """What a capstone test-out pass places, subject by subject, naming the subjects its sheet
    does not sample (it samples only the capstone's own subject)."""
    own = cur.domain(cid)
    counts = {}
    for each in credited:
        counts[cur.domain(each)] = counts.get(cur.domain(each), 0) + 1
    head = "A pass (%d%% or more) marks %d concepts as placed, unverified: " % (_percent(C.PASS_FRACTION),
                                                                                len(credited))
    if list(counts) == [own]:
        return head + "%d in %s." % (counts[own], _domain_name(cur, own))
    # The capstone's own subject first, then the largest counts.
    order = sorted(counts, key=lambda domain: (domain != own, -counts[domain], cur.domain_rank(domain)))
    parts = ["%s %d" % (_domain_name(cur, domain), counts[domain]) for domain in order]
    return head + "%s; the sheet samples %s only." % (", ".join(parts), _domain_name(cur, own))


def _would_unlock(state, cur, cid, placed, today):
    """Titles of the concepts that would become available if the concepts in `placed` were held
    (a test-out on `cid` passed), worked out on a copy of the state: those in later subjects than
    `cid`'s first, then the rest, each in course order."""
    trial = dict(state)
    trial["concepts"] = copy.deepcopy(state.get("concepts") or {})
    for each in placed:
        row = store.row(trial, each)
        row["seeded"] = True
        row["mastery"] = max(row["mastery"], C.SEED_MASTERY)
        store.set_row(trial, each, row)
    changed = set(placed)
    candidates = set()
    for each in placed:
        candidates.update(did for did in cur.dependents(each) if did not in changed)
    rank = cur.domain_rank(cid)
    candidates = sorted(candidates, key=lambda each: (cur.domain_rank(each) <= rank, cur.position(each)))
    before = session.statuses(state, cur, today, ids=candidates)
    after = session.statuses(trial, cur, today, ids=candidates)
    return [cur.meta(each)["title"] for each in candidates
            if before[each]["status"] == "locked" and after[each]["status"] == "available"]


def _recent_transfer(records, row, cid):
    """The prompts of the transfer questions in the concept's last RECENT_TRANSFER_QUIZZES
    recorded quizzes and its last test-out, newest first, each cut to RECENT_TRANSFER_CHARS.
    A sheet over several concepts gives only this concept's; a record that cannot be read
    gives nothing."""
    ids = [each for each in (row.get("quiz_ids") or []) if isinstance(each, str)][:RECENT_TRANSFER_QUIZZES]
    if not ids and row.get("last_quiz"):
        ids = [row["last_quiz"]]
    if row.get("last_testout"):
        ids.append(row["last_testout"])
    out = []
    # Quiz ids begin q-YYYYMMDD-HHMMSS, so they sort by when the quiz was made.
    for quiz_id in sorted(set(str(each) for each in ids), reverse=True):
        record = records.get(quiz_id)
        sheet = record.get("kind") in MULTI_CONCEPT_KINDS
        for question in record.get("questions") or []:
            if not isinstance(question, dict) or not question.get("is_transfer"):
                continue
            if sheet and question.get("concept_id") != cid:
                continue
            text = " ".join(str(question.get("prompt") or "").split())
            if text:
                out.append(_clip(text, RECENT_TRANSFER_CHARS))
    return out[:RECENT_TRANSFER_SHOWN]


def _lesson_plan(state, cur, cid, purpose, band, row, info, mistakes, notes, situation):
    """The plan for a lesson or an explanation: how deep to pitch it, and what kind of lesson
    it is. `notes` arrives holding the notes _plan has already made and is finished here.

    At most one of relearn, reteach and warm_start is marked, tried in that order (a warm
    start never after a failed check); after_check is marked beside them when it applies.
    Only a warm start moves the depth, one band up and never above FIRST_BAND_MAX."""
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
    elif situation["warm_start"] and not situation["after_check"]:
        # Past the beginner stage: start one band up, but never above the mid band on a
        # concept not yet quizzed, and drop back if the first "your turn" goes wrong.
        plan["warm_start"] = True
        depth_band = _at_most(BANDS[min(len(BANDS) - 1, BANDS.index(band) + 1)], FIRST_BAND_MAX)
    plan["depth"] = DEPTH_BY_BAND[depth_band]
    plan["reinforce"] = True if _live(mistakes) and not (situation["relearn"] or situation["reteach"]
                                                  or situation["after_check"]) else None
    if purpose == "lesson" and info["status"] != "locked":
        first = _check_first(state, cur, cid, row, situation["today"])
        if first:
            plan["check_first"] = first
            notes.append("Check %s first, before lesson start (six questions, no teaching), as the plan "
                         "would; if today's check is already used, give a quick spoken check instead."
                         % first["title"])
    if situation["capstone"]:
        plan["capstone"] = True
        plan["modules"] = _module_titles(cur, cur.domain(cid))
        notes.append("A synthesis lesson: connect the modules listed through problems that need several "
                     "of them; the capstone quiz then samples the whole subject.")
    if purpose == "explain":
        plan["rungs_used"] = (row.get("explain") or {}).get("rungs")
    plan["notes"] = notes
    return plan


def _check_first(state, cur, cid, row, today):
    """{"id", "title"} of the placed, never-quizzed direct prerequisite to check before a lesson
    not yet begun, as the plan would, or None (none such, or one was checked today)."""
    if row["attempts"] > 0 or row["seeded"] or row.get("lesson_started") or row.get("lesson_done"):
        return None
    day = today.isoformat() if hasattr(today, "isoformat") else str(today)
    unchecked = []
    for pid in sorted(cur.prereqs(cid), key=cur.position):
        prow = store.row(state, pid)
        if session.checked_on(prow, day):
            return None     # a prerequisite checked today: the lesson goes ahead without a second check
        if prow["seeded"] and prow["attempts"] == 0:
            unchecked.append(pid)
    if not unchecked:
        return None
    return {"id": unchecked[0], "title": cur.meta(unchecked[0])["title"]}


def _starting_band(state, cur, cid, today, testout):
    """(band, band_from) for a concept not yet quizzed: "mid" from "prerequisites" when it has
    direct prerequisites and every one is held (completed, or placed and never quizzed), or
    from "test-out" when its last test-out came close; otherwise ("low", None). A capstone's
    prerequisites are the subject's final concepts, so the same rule covers it."""
    prerequisites = cur.prereqs(cid)
    if prerequisites:
        found = session.statuses(state, cur, today, ids=prerequisites)
        if all(found[pid]["status"] == "completed" for pid in prerequisites):
            return "mid", "prerequisites"
    if _near_miss(testout):
        return "mid", "test-out"
    return "low", None


def _warm_start(state, cur, cid, row, home):
    """A concept never quizzed whose learner is past the beginner stage: every prerequisite
    was placed (and, if since quizzed, is completed), or its last test-out came close. Never
    after a failed check (the check showed it was not known)."""
    if row["attempts"] > 0 or row["seeded"] or session.failed_check(row):
        return False
    if _near_miss(_testout(_Records(home), row)):
        return True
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


def _near_miss(testout):
    """A failed test-out with at least WARM_START_TESTOUT_SHARE of its answers right."""
    return (testout is not None and not testout["passed"]
            and testout["correct"] >= WARM_START_TESTOUT_SHARE * testout["total"])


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
    """The notes for a check: what it is and what score keeps the concept placed, or, on a
    concept that is not placed or already quizzed, that quiz new will refuse the check."""
    if row["attempts"] > 0 or not row["seeded"]:
        return ["Not a placed, unquizzed concept: quiz new refuses --kind check here. Use --kind standard."]
    total = C.QUIZ_KINDS["check"][0]
    needed = _correct_needed(total)
    after = (" before %s" % target["title"]) if target else ""
    return ["A measurement, not a lesson: ask the questions without teaching first; teach afterward "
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
    """The subject's display name from the curriculum, or its key when it has none."""
    for entry in cur.domains():
        if entry["domain"] == domain:
            return entry.get("display_name") or domain
    return domain


# --- helpers ---------------------------------------------------------------------------

class _Records:
    """The learner's quiz records, each read at most once per brief. A record that is missing
    or cannot be read is an empty dict (the brief then says less, never fails)."""

    def __init__(self, home):
        self.home = home
        self._read = {}

    def get(self, quiz_id):
        """The quiz's record as a dictionary; {} when there is no home, no id, no record, or the
        record cannot be read."""
        if not self.home or not quiz_id:
            return {}
        if quiz_id not in self._read:
            try:
                record = store.load_quiz_record(self.home, quiz_id)
            except EttaError:
                record = {}
            self._read[quiz_id] = record if isinstance(record, dict) else {}
        return self._read[quiz_id]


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


def _needed_said(total):
    """What a test-out of `total` counted answers needed, as the brief says it: "7 of 8", or
    for one left with too few answers to count, "6 answers that count"."""
    fewest = C.QUIZ_KINDS["testout"][1]
    if total < fewest:
        return "%d answers that count" % fewest
    return "%d of %d" % (_needed(total), total)


def _needed(total):
    """The fewest right answers out of `total` that make a pass (PASS_FRACTION)."""
    for right in range(total + 1):
        if right >= C.PASS_FRACTION * total:
            return right
    return total


def _at_least(band, floor):
    """`band`, or `floor` when `band` is lower."""
    return BANDS[max(BANDS.index(band), BANDS.index(floor))]


def _at_most(band, ceiling):
    """`band`, or `ceiling` when `band` is higher."""
    return BANDS[min(BANDS.index(band), BANDS.index(ceiling))]


def _date_of(quiz_id):
    """The date a quiz id carries ("q-YYYYMMDD-..."), as "YYYY-MM-DD", or None."""
    stamp = str(quiz_id)[2:10]
    return "%s-%s-%s" % (stamp[:4], stamp[4:6], stamp[6:8]) if stamp.isdigit() else None


def _day(value, weekday=True):
    """"Tuesday, January 5" for "YYYY-MM-DD" ("January 5" without the weekday); None when it is not a date."""
    when = clock.parse_date(value)
    if when is None:
        return None
    text = "%s %d" % (MONTHS[when.month - 1], when.day)
    return "%s, %s" % (WEEKDAYS[when.weekday()], text) if weekday else text


def _count(value):
    """Is the value a whole number, zero or more (and not a boolean)?"""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _clip(text, limit):
    """`text` cut to `limit` characters, ending in an ellipsis when something was cut."""
    return text if len(text) <= limit else text[:limit - 1] + "\u2026"


def _kind(cur, cid):
    return cur.kind(cid)


def _position(cur, cid):
    return cur.position(cid)


def _two_places(x):
    """Round half up to two decimals, for display."""
    return math.floor(float(x) * 100 + 0.5) / 100


def _percent(fraction):
    """A fraction as a whole percent, a half rounding up."""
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
