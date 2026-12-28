"""The quiz protocol: [plan ->] new -> (the learner answers) -> submit -> (the tutor judges) -> record.

One quiz at a time, kept in pending/quiz.json until it is recorded. No key and no verdict reaches the learner before
`record`: `new` and `status` return redacted questions, and the reply of `submit` is for the tutor alone.
"""

import copy
import json
import math
import re
from typing import Dict, List, Optional, Tuple, Union, cast

from . import chart, clock, curriculum
from . import constants as C
from . import gamify, grading, mastery, placement, projects, quizlog, quizschema, requestlist, session, shape, sm2
from . import store, typed
from .errors import EttaError

FELT = (None, "ok", "hard")
AMEND_BASES = {"key_error": "the answer key was wrong",
               "equivalent_answer": "the answer was equivalent to the key",
               "regrade": "regraded",
               "repeat": "it repeated an earlier question, so it is left out",
               "invalid": "the question or its answer key was wrong, so it is left out",
               "not_transfer": "it did not really use the idea in a new setting, so it counts as an "
                               "ordinary question",
               "relabel": "the mistake was relabeled"}
# The bases on which `quiz amend` does not have to raise the result.
LOWERING_BASES = tuple(grading.SET_ASIDE) + ("not_transfer",)
RELABEL = "relabel"
KEY_WAS_WRONG_LINE = ("**Answer key:** the key for this question was wrong or unclear, so its explanation "
                      "is left out; your answer was counted as right.")
INVALID_LINE = ("**Answer key:** this question or its answer key was wrong, so its explanation is left out; "
                "the question counts neither for nor against you.")
SEE_RUBRIC = "(see rubric)"
# Must match what grading.apply_judgment reads.
JUDGMENT_KEYS = ("score", "verdict", "override", "basis", "feedback", "error_pattern", "note",
                 "set_aside", "not_transfer")
JUDGMENT_KEY_MEANT = {"pattern": "error_pattern", "misconception": "error_pattern", "notes": "note"}
# Must match what _amend_results and _relabel read.
CORRECTION_KEYS = ("basis", "verdict", "score", "feedback")
RELABEL_KEYS = ("basis", "error_pattern", "note", "reason")
CHANGE_KEY_MEANT = dict(JUDGMENT_KEY_MEANT, override="verdict")
ELLIPSIS = "\u2026"
QUIZ_IDS_KEPT = C.QUIZ_IDS_KEPT
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
DATE_WITH_YEAR_AFTER_DAYS = 300
WORD_NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")

TITLES = {"placement": "Placement check", "mixed": "Mixed review", "milestone": "Milestone review"}
SHEET_KINDS = ("mixed", "milestone")             # one sheet across several planned concepts
QUIZ_XP_KINDS = ("standard", "review", "retry", "testout")
REVIEW_XP_KINDS = ("review", "mixed", "check")
CAPSTONE_TESTOUT_MODULE_SHARE = C.CAPSTONE_TESTOUT_MODULE_SHARE

# The row fields that `amend` puts back as they were before the quiz. A field that _update_concept writes and that
# is in neither of these two lists keeps the first grading's value.
SCHEDULE_FIELDS = shape.row_fields(shape.SCHEDULE)
# Each of these is missing from a stored row until it is first set.
TRACKING_FIELDS = shape.row_fields(shape.TRACKING)

INSTRUCTIONS = ("Do not reveal anything yet. Re-derive each to_verify item yourself; if the key is "
                "wrong or the learner's answer is equivalent, override it. Score each to_judge item. "
                "Diagnose the misconception behind every wrong answer. Then call quiz record.")
SHEET_HAS_NO_PASS = {"mixed": "A mixed review has no pass of its own: each topic is judged on its own questions.",
                     "milestone": "A milestone review has no passing score."}
NO_OPTION_NOTE = ("This answer names no option, so the key marked it wrong as typed. Decide which option the "
                  "learner meant; if it is the right one, override with basis equivalent_answer.")
RESTATES_NOTE = ("This answer equals the key in value, and the prompt shows the same expression. It is "
                 "incorrect only if the question asked for that expression to be worked out or rewritten: a "
                 "slope of 3/4 read off y = (3/4)x + 2 is correct.")
REPEATS_NOTE = ("This answer repeats an expression the prompt shows, and the checker could not tell whether it "
                "equals the key.")
DECIMAL_NOTE = ("This decimal agrees with the key to about nine digits, but it may not be the exact value. "
                "If it is not, it is incorrect when the question asked for the exact value, and correct "
                "otherwise.")
RESUME_HINT = ("The learner's answers are in. `quiz submit` with no file returns the judging "
               "lists again; then call quiz record.")
LEFTOVER_WARNING = ("The quiz is recorded, but its copy in progress was not removed (%s). Nothing needs "
                    "recording again: when the folder allows it, clear the copy with quiz discard.")
UNDIAGNOSED_HINT = ("These wrong answers have no error_pattern and no note, so later briefs will show the "
                    "mistake without its cause. Solve each again first: one that is right after all is "
                    "credited with quiz amend, basis equivalent_answer or key_error. For the others add the "
                    "cause with quiz amend, basis relabel, with an error_pattern and a reason.")
EXPIRED_HINT = ("This quiz was left too long and has expired: the answers saved for it were never graded and "
                "do not count. Tell the learner; a fresh quiz (quiz new) replaces it.")
LEFTOVER_HINT = ("This quiz is already in the learner's record: what is left here is a stray copy of it. "
                 "Do not judge it again. Run quiz discard to clear the copy (the recorded result and its "
                 "figures stay); quiz review %s shows the result.")


# --- plan (mixed and milestone sheets) ---------------------------------------------------

def plan(home, state, cur, kind, now):
    """Choose a sheet's concepts and store them as the plan `new` checks the sheet against."""
    if kind not in SHEET_KINDS:
        raise EttaError("E_BAD_KIND", "Only %s sheets are planned, not %s."
                        % (" and ".join(SHEET_KINDS), _as_sent(kind)),
                        "quiz plan --kind mixed, or quiz plan --kind milestone.")
    today = clock.today(state.get("settings"), now)
    old = _live_or_expired(home, now)
    if kind == "mixed":
        chosen = _mixed_concepts(state, cur, today)
    else:
        chosen = _milestone_concepts(state, cur, today)

    dirty, removed = [], []
    if old is not None:
        saved = _log_dropped(home, state, old, "quiz_expired", now)
        dirty, removed = saved["dirty"], saved["removed"]
    earlier = _held_plan(home)
    stored = {"quiz_id": None, "plan": {"kind": kind, "date": today.isoformat(),
                                        "concepts": chosen, "made_at": clock.iso(now)}}
    dirty.append(store.write_pending(home, stored))
    out = {"kind": kind, "title": TITLES[kind], "date": today.isoformat(),
           "concepts": [_planned_concept(state, cur, cid) for cid in chosen],
           "questions": _sheet_size(kind, len(chosen)),
           "dirty": _unique(dirty), "removed": removed}
    if earlier is not None and earlier != stored["plan"]:
        out["plan_replaced"] = _plan_summary(earlier)
    if old is not None and _expired_notice(old):
        out["warnings"] = [_expired_notice(old)]
    if old is not None and old.get("damaged"):
        out["warnings"] = [DAMAGED_WARNING]
    return out


def _held_plan(home):
    """The stored sheet plan that no quiz has used yet, or None."""
    raw = store.read_pending(home) or {}
    kept = raw.get("plan") if not raw.get("sealed") else None
    if isinstance(kept, dict) and kept.get("kind") in SHEET_KINDS and kept.get("concepts"):
        return kept
    return None


def _plan_summary(kept):
    return {"kind": kept["kind"], "date": kept.get("date"), "concepts": list(kept["concepts"])}


def _mixed_concepts(state, cur, today):
    """The concepts of today's mixed sheet: those today's plan offers, or else the plain reviews due.

    The tutor may have offered a sheet from a plan with another time budget (`session --minutes`). Every such sheet
    is the start of session.plain_due, so falling back to that list never refuses a sheet that was offered."""
    built = session.build(state, cur, today)
    option = built.get("mixed_option")
    if option and len(option.get("concepts") or []) >= C.MIXED_MIN_DUE:
        return list(option["concepts"])[:C.MIXED_MAX_CONCEPTS]
    due = session.plain_due(state, cur, today)
    if len(due) >= C.MIXED_MIN_DUE:
        return due[:C.MIXED_MAX_CONCEPTS]
    raise EttaError("E_NOT_ENOUGH_DUE",
                    "A mixed review needs at least %d plain reviews due today; %s. A review that "
                    "follows a quiz under the passing score, or a concept to teach again, does "
                    "not go on the sheet."
                    % (C.MIXED_MIN_DUE, "1 is due" if len(due) == 1 else "%d are due" % len(due)),
                    "Take today's reviews one at a time: quiz new CONCEPT --kind review.")


def _milestone_concepts(state, cur, today):
    """Each subject's completed concept quizzed longest ago, then those quizzed longest ago overall; in course order."""
    info = session.milestone(state, cur, today)
    if not info["due"]:
        if info["completed"] < info["needed"]:
            why = ("it needs %d completed concepts and there are %d so far"
                   % (info["needed"], info["completed"]))
        else:
            why = "the last one was on %s; the next is due on %s" % (info["last"], info["next_on"])
        raise EttaError("E_MILESTONE_NOT_DUE", "The milestone review is not due: %s." % why,
                        "Continue with today's plan; `session` shows the milestone when it is due.")
    attempted = [cid for cid in (state.get("concepts") or {})
                 if cur.has(cid) and store.row(state, cid)["attempts"] > 0]
    found = session.statuses(state, cur, today, ids=attempted)
    pool = [cid for cid in attempted if found[cid]["status"] == "completed"]
    pool.sort(key=lambda cid: (store.row(state, cid)["last_attempt"] or "", cur.position(cid)))
    chosen, subjects = [], set()
    for cid in pool:
        if cur.domain(cid) not in subjects:
            subjects.add(cur.domain(cid))
            chosen.append(cid)
    chosen = chosen[:C.MILESTONE_MAX_CONCEPTS]
    for cid in pool:
        if len(chosen) >= C.MILESTONE_MAX_CONCEPTS:
            break
        if cid not in chosen:
            chosen.append(cid)
    return sorted(chosen, key=cur.position)


def _planned_concept(state, cur, cid):
    concept = cur.concept(cid)
    row = store.row(state, cid)
    # "source" and "also" are only for corrections.
    mistakes = [{name: value for name, value in mistake.items() if name not in ("source", "also")}
                for mistake in row["mistakes"] if not session.mistake_settled(row, mistake)][:1]
    return {"id": cid, "title": concept["title"], "objectives": concept["learning_objectives"],
            "error_patterns": concept["error_patterns"], "mistakes": mistakes}


def _sheet_size(kind, n_concepts):
    fewest, most = quizschema.per_concept_range(kind)
    target = quizschema.PER_CONCEPT_TARGET[kind]
    _target, minimum, maximum = C.QUIZ_KINDS[kind]
    return {"per_concept": target, "per_concept_range": [fewest, most],
            "total": min(maximum, max(minimum, n_concepts * target)),
            "min": max(minimum, n_concepts * fewest), "max": min(maximum, n_concepts * most)}


def _stored_plan(home, kind, today):
    raw = store.read_pending(home) or {}
    kept = raw.get("plan") if not raw.get("sealed") else None
    if (not isinstance(kept, dict) or kept.get("kind") != kind
            or kept.get("date") != today.isoformat() or not kept.get("concepts")):
        raise EttaError("E_NO_PLAN", "There is no %s plan for today." % kind,
                        "Run quiz plan --kind %s, write the sheet for the concepts it names, "
                        "then call quiz new --kind %s again." % (kind, kind))
    return list(kept["concepts"])


# --- new -------------------------------------------------------------------------------

def new(home, state, cur, concept, kind, raw, now, accept_warnings=True):
    """Start a quiz: check the tutor's questions, draw their figures, seal the key, and return the learner's view.

    `concept` is None for kinds placement, mixed and milestone. Without `accept_warnings`, a quiz that draws a
    warning is refused (E_QUIZ_WARNINGS). An expired or damaged quiz in progress is replaced; a live one is not."""
    if kind not in C.QUIZ_KINDS:
        raise EttaError("E_BAD_KIND", "Unknown quiz kind %s." % _as_sent(kind),
                        "Use one of: %s." % ", ".join(C.QUIZ_KINDS))
    today = clock.today(state.get("settings"), now)
    old = _live_or_expired(home, now)
    # The learner already took a quiz being replayed, so what newer checks find is only a warning.
    fresh = not store.replaying()

    planned = None
    if kind == "placement":
        placement.refuse_if_placed(state)
        concept, title = None, TITLES[kind]
        probes = [probe["id"] for probe in placement.probes(cur)]
        questions, warnings = quizschema.validate(raw, kind, probes, _phase_lookup(cur, None),
                                                  repeats_refused=fresh)
    elif kind in SHEET_KINDS:
        if concept:
            raise EttaError("E_USAGE", "A %s sheet covers the concepts quiz plan chose, not one concept."
                            % kind, "Leave the concept out: quiz new --kind %s --file QUIZ.json." % kind)
        title = TITLES[kind]
        planned = _stored_plan(home, kind, today)
        questions, warnings = quizschema.validate(raw, kind, planned, _phase_lookup(cur, None),
                                                  repeats_refused=fresh)
    else:
        title = _refuse_unless_allowed(state, cur, concept, kind, today)
        questions, warnings = quizschema.validate(raw, kind, None, _phase_lookup(cur, concept),
                                                  tagged=_taggable(state, cur, concept, kind),
                                                  repeats_refused=fresh)
        if kind == "testout" and cur.kind(concept) == "capstone":
            warnings.extend(_capstone_testout_warnings(state, cur, concept, questions))
    digest = quizschema.content_hash(questions)
    unread = _refuse_stale(home, state, planned or ([concept] if concept else []), digest,
                           questions, today)
    if unread and fresh:
        warnings.append(_unread_warning(unread))
    if warnings and not accept_warnings:
        raise EttaError("E_QUIZ_WARNINGS",
                        "The quiz was not sealed. It draws %d warning(s):\n%s"
                        % (len(warnings), "\n".join("- " + text for text in warnings)),
                        "Correct the quiz for each warning that applies, write the whole quiz to a new "
                        "file, and call quiz new again. If none applies, call quiz new again with "
                        "--accept-warnings.")

    local = clock.local_now(state.get("settings"), now)
    quiz_id = _new_quiz_id(home, local, concept or kind)
    # Raises E_BUSY, before any file is written, when the save would be refused.
    store.refuse_if_stale(home, state)
    # Drawn first: a figure that cannot be drawn stops here, before anything is saved.
    dirty = _draw_figures(home, questions, quiz_id)
    removed = []
    if old is not None:
        saved = _log_dropped(home, state, old, "quiz_expired", now)
        dirty += saved["dirty"]
        removed += saved["removed"]
        if old.get("damaged"):
            warnings.append(DAMAGED_WARNING)
        if _expired_notice(old):
            warnings.append(_expired_notice(old))
    public = quizschema.redact(questions)
    pending = {
        "quiz_id": quiz_id, "kind": kind, "concept": concept, "title": title,
        "created_at": clock.iso(now), "date": today.isoformat(),
        "public": public, "sealed": store.seal(questions), "hash": digest,
        "answers": None, "objective": None,
    }
    if planned:
        pending["concepts"] = planned
    # A stored plan is kept in the same file, so this quiz replaces one it does not use.
    unused = None if planned else _held_plan(home)
    if unused is not None:
        warnings.append("this replaced today's stored %s plan (%s); run quiz plan --kind %s again "
                        "before writing that sheet" % (unused["kind"], ", ".join(unused["concepts"]),
                                                       unused["kind"]))
    dirty.append(store.write_pending(home, pending))
    payload = {"quiz_id": quiz_id, "kind": kind, "concept": concept, "n": len(questions)}
    if planned:
        payload["concepts"] = planned
    saved = store.commit(home, state, "quiz_new", payload, now)
    out = {"quiz_id": quiz_id, "kind": kind, "concept": _concept_ref(pending), "title": title,
           "n": len(questions), "questions": public, "warnings": warnings,
           "say": how_to_answer(set(q["type"] for q in questions),
                                (state.get("settings") or {}).get("quiz_style")),
           "dirty": _unique(dirty + saved["dirty"]), "removed": _unique(removed + saved["removed"])}
    if planned:
        out["concepts"] = planned
    if unused is not None:
        out["plan_replaced"] = _plan_summary(unused)
    return out


def _capstone_testout_warnings(state, cur, capstone, questions: List[typed.Question]):
    warnings = []
    most = C.QUIZ_KINDS["testout"][2]
    if len(questions) < most:
        warnings.append("a pass on a subject's capstone places the whole subject, so ask the "
                        "test-out's full %d questions, sampling every module" % most)
    warnings.extend(_coverage_warnings(state, cur, capstone, questions))
    return warnings


ANSWER_FORMS = (("multiple_choice", "the letter for a multiple-choice question"),
                ("fill_in_blank", "a number for a fill-in"),
                ("free_response", "your work for a written answer"))


def how_to_answer(types, quiz_style=None):
    """How to answer, for the learner. Built from the question types alone, so that it cannot give an answer away."""
    forms = ", ".join(text for qtype, text in ANSWER_FORMS if qtype in types)
    if quiz_style == "one":
        start = "Answer one question per reply, in order"
    else:
        start = "Answer all of them in one reply, numbered to match the questions"
    return ("%s: %s. Work on paper is welcome, and a photo of it is fine. If you're unsure, give "
            "it your best try: a blank counts as wrong." % (start, forms))


def _coverage_warnings(state, cur, capstone, questions: List[typed.Question]):
    """Warnings for a capstone's test-out whose questions name no concept, or sit in fewer than
    CAPSTONE_TESTOUT_MODULE_SHARE of the modules they could reach (a subject may have more modules than questions)."""
    warnings = []
    domain = cur.domain(capstone)
    untagged = [q["id"] for q in questions if not q.get("concept_id")]
    if untagged:
        warnings.append('%s %s no "concept_id": give each test-out question the concept it tests, so that '
                        "a miss is kept as a mistake on that concept and the spread across the subject "
                        "can be checked" % (_names(untagged), "names" if len(untagged) == 1 else "name"))
    left = set(placement.subject_left_out(cur, capstone, state)["ids"])
    modules = []
    for cid in cur.domain_concepts(domain):
        module = cur.meta(cid)["module"]
        if cur.kind(cid) != "capstone" and cid not in left and module not in modules:
            modules.append(module)
    covered = []
    for q in questions:
        cid = q.get("concept_id")
        if cid and cur.has(cid) and cur.domain(cid) == domain and cur.meta(cid)["module"] not in covered:
            covered.append(cur.meta(cid)["module"])
    tagged = len(questions) - len(untagged)
    within_reach = min(len(modules), tagged)
    if tagged and len(covered) < within_reach * CAPSTONE_TESTOUT_MODULE_SHARE:
        warnings.append("the questions that name a concept sit in %d of the subject's %d modules: a pass "
                        "places the whole subject, so spread the questions across more of its modules"
                        % (len(covered), len(modules)))
    return warnings


def _taggable(state, cur, concept, kind):
    """The concepts a capstone test-out's questions may name: those of the subject and those a pass would place.
    None for any other quiz."""
    if kind != "testout" or not concept or cur.kind(concept) != "capstone":
        return None
    return set(cur.domain_concepts(cur.domain(concept))) | set(placement.subject_credit_ids(state, cur, concept))


def _refuse_unless_allowed(state, cur, concept, kind, today):
    """Raise unless the learner may take this quiz. Returns the concept's title."""
    if not concept:
        raise EttaError("E_NO_CONCEPT", "A %s quiz needs a concept." % kind,
                        "Name the concept: quiz new CONCEPT --kind %s --file QUIZ.json." % kind)
    title = cur.meta(concept)["title"]
    row = store.row(state, concept)
    attempts = row["attempts"]
    if kind == "testout":
        if attempts > 0:
            raise EttaError("E_ALREADY_ATTEMPTED",
                            "%s has already been quizzed, so there is nothing to test out of." % title,
                            "Use --kind standard (or review).")
        opens = session.testout_waits(state, cur, concept, today)
        if opens:
            fix = "Learn it with a lesson, or test out %s with fresh questions." % _when(opens, today)
            if session.counted_today(row, session.TESTOUT_KIND, today) >= C.TESTOUTS_PER_DAY:
                raise EttaError("E_TESTOUT_LIMIT",
                                "%s was already tested out of today (%d a day)." % (title, C.TESTOUTS_PER_DAY),
                                fix)
            waits = [str(days) for days in C.TESTOUT_WAIT_DAYS]
            raise EttaError("E_TESTOUT_LIMIT",
                            "%s was last tested out of on %s without a pass, and its next test-out opens %s "
                            "(the wait grows with each one: %s day, then %s)."
                            % (title, row["testouts"]["date"], _when(opens, today), waits[0],
                               ", then ".join(waits[1:])), fix)
        outside = session.testout_outside(state, cur, concept, today)
        if outside:
            names = [_subject_name(cur, domain) for domain in outside]
            raise EttaError("E_TESTOUT_TOO_FAR",
                            "A test-out on %s would vouch for %s, which the learner does not hold yet; a "
                            "test-out credits only its own subject." % (title, _names(names)),
                            "%s; a preview of %s is not recorded."
                            % (session.testout_way_in(state, cur, concept, outside[0], today), title))
        return title
    if kind == "check":
        if attempts > 0 or not row["seeded"]:
            why = "has already been quizzed" if attempts > 0 else "was not placed as known"
            raise EttaError("E_NOT_PLACED", "%s %s, so there is no placement to check." % (title, why),
                            "Use --kind review." if attempts > 0 else "Use --kind standard.")
        return title
    info = session.status(state, cur, concept, today)
    # A lock only keeps a learner from starting a concept.
    if info["status"] == "locked" and attempts == 0:
        needs = ", ".join(cur.meta(pid)["title"] for pid in info["blocked_by"])
        raise EttaError("E_LOCKED",
                        "%s is locked: the learner does not yet hold %s." % (title, needs),
                        "Teach or review the prerequisite first"
                        + session.testout_offer(state, cur, concept, today) + session.start_anyway(concept))
    if kind in ("review", "retry") and attempts == 0:
        raise EttaError("E_NOT_ATTEMPTED",
                        "A %s quiz follows an earlier quiz, and %s has none yet." % (kind, title),
                        "Use --kind %s." % ("check (%d questions)" % C.QUIZ_KINDS["check"][0] if row["seeded"]
                                            else "standard"))
    return title


def _refuse_stale(home, state, concepts, digest, questions=(), today=None):
    """Refuse (E_STALE_QUIZ) questions that repeat an earlier quiz, whose review showed the learner the answers. A
    repeat is the same word for word, or has the same numbers or options and the same answer.

    Earlier quizzes are those the concepts' rows name, those of `today`, and the placement check. A replay checks only
    quizzes filed under these concepts, because the quiz may have been recorded before the others were checked.
    Returns the ids of quizzes that a row names but whose record is not in the folder, as on a working copy."""
    wanted = set(concepts)
    ids = _row_quiz_ids(state, concepts)
    if today is not None and wanted:
        ids.extend((quiz_id, False) for quiz_id in store.quiz_ids_on(home, today))
    by_question = not store.replaying()
    if by_question and wanted:
        ids.extend((quiz_id, False) for quiz_id in _placement_quiz_ids(home, state))
    exact, loose, unread = {}, {}, []
    for old in _earlier_quizzes(home, ids, wanted, unread, by_question):
        source = curriculum.the(_quiz_name(old))
        if old.get("hash") is not None and old.get("hash") == digest:
            raise EttaError("E_STALE_QUIZ",
                            "These are the same questions as %s." % source,
                            "Write fresh questions to a new file: the review of that quiz showed the learner "
                            "those answers.")
        earlier = [q for q in old.get("questions") or [] if isinstance(q, dict)]
        for mark in quizschema.question_fingerprints(earlier):
            exact.setdefault(mark, source)
        for mark in quizschema.loose_fingerprints(earlier):
            if mark:
                loose.setdefault(mark, source)
    if not exact and not loose:
        return unread
    found = []
    for q, mark, near in zip(questions, quizschema.question_fingerprints(questions),
                             quizschema.loose_fingerprints(questions)):
        if mark in exact:
            found.append("%s repeats a question word for word from %s." % (q["id"], exact[mark]))
        elif near and near in loose:
            found.append("%s has the same numbers or options and the same answer as a question from %s: "
                         "change the numbers; a new setting alone is not enough." % (q["id"], loose[near]))
    if found:
        raise EttaError("E_STALE_QUIZ", " ".join(found),
                        "Write fresh questions in their place, with new numbers, and the whole quiz to a new "
                        "file: the review of that quiz showed the learner those answers. You may ask again "
                        "for the same derivation in other words, with its formulas left out of the prompt.")
    return unread


def _unread_warning(quiz_ids):
    paths = []
    for quiz_id in quiz_ids:
        try:
            paths.append(store.quiz_record_path(quiz_id))
        except EttaError:
            paths.append(str(quiz_id))
    return ("the fresh-questions check could not read %d earlier quiz record%s (%s), so these questions were "
            "not compared with %s: on a working copy, copy %s in from the learner's folder and call quiz "
            "new again" % (len(paths), "" if len(paths) == 1 else "s", ", ".join(paths),
                           "it" if len(paths) == 1 else "them",
                           "that file" if len(paths) == 1 else "those files"))


def _row_quiz_ids(state, concepts):
    """The quizzes these concepts' rows name, as (quiz id, True) pairs. True means that the quiz is known to be about
    one of the concepts. An id may be listed twice, and may be None."""
    ids = []
    for cid in concepts:
        row = store.row(state, cid)
        kept = row.get("quiz_ids")
        recorded = list(kept) if isinstance(kept, list) else [row.get("last_quiz")]
        short = row.get("short_testouts")
        recorded += [row.get("last_testout")] + (list(short) if isinstance(short, list) else [])
        ids.extend((quiz_id, True) for quiz_id in recorded)
    return ids


def _earlier_quizzes(home, ids, wanted, unread, by_question=False):
    """Yield the record of each quiz in `ids` that is about a `wanted` concept. `ids` holds (quiz id, known) pairs: a
    quiz not `known` to be about one is read to find out. The id of a known quiz with no record is added to `unread`.

    With `by_question`, a quiz on another concept that asked about a wanted one is yielded too, with only those
    questions and without its hash."""
    seen = set()
    for quiz_id, known in ids:
        if not isinstance(quiz_id, str) or not quiz_id or quiz_id in seen:
            continue
        old = _recorded(home, quiz_id)
        if not known and not (wanted & ({old.get("concept")} | set(old.get("concepts") or []))):
            asked = [q for q in old.get("questions") or []
                     if isinstance(q, dict) and q.get("concept_id") in wanted] if by_question else []
            if not asked:
                continue
            old = dict(old, questions=asked, hash=None)
        seen.add(quiz_id)
        if old:
            yield old
        elif known:
            unread.append(quiz_id)


def _placement_quiz_ids(home, state):
    """The ids of the learner's placement check, which no row remembers."""
    placed = (state.get("onboarding") or {}).get("placement")
    if not isinstance(placed, dict) or not placed.get("total"):
        return []
    day = clock.parse_date(placed.get("date"))
    if day is None:
        return []
    return [quiz_id for quiz_id in store.quiz_ids_on(home, day) if "-placement" in quiz_id]


def _quiz_name(record: Union[typed.QuizRecord, typed.PartialRecord]):
    title = record.get("title") or "earlier"
    kind = record.get("kind")
    if kind == "testout":
        title += " test-out"
    elif kind not in SHEET_KINDS and kind != "placement":
        title += " quiz"
    return "%s of %s" % (title, record.get("date") or "an earlier day")


def _phase_lookup(cur, concept):
    """phase_of(concept_id) for quizschema's warnings; no id means the quiz's own concept."""
    phases = {entry["domain"]: entry.get("phase") for entry in cur.domains()}

    def phase_of(cid):
        cid = cid or concept
        return phases.get(cur.domain(cid)) if cur.has(cid) else None
    return phase_of


def _draw_figures(home, questions: List[typed.Question], quiz_id):
    """Draw each question's chart and give the question its "figure": {"path", "table"}. Returns the files written."""
    written = []
    for q in questions:
        if q.get("chart") is not None:
            q["figure"] = chart.figure(home, q["chart"], "%s-%s" % (quiz_id, q["id"]))
            written.append(q["figure"]["path"])
    return written


def _new_quiz_id(home, local, name):
    """q-YYYYMMDD-HHMMSS-<name> in the learner's local time, never the id of a recorded quiz."""
    base = "q-%s-%s" % (local.strftime("%Y%m%d-%H%M%S"), name)
    quiz_id, n = base, 1
    while _recorded(home, quiz_id):
        n += 1
        quiz_id = "%s-%d" % (base, n)
    return quiz_id


def _recorded(home, quiz_id):
    """The stored record of a quiz, or {} when none can be read."""
    try:
        return store.load_quiz_record(home, quiz_id)
    except EttaError:
        return {}


# --- the pending quiz ------------------------------------------------------------------

def status(home, state, now):
    if _damaged(home):
        return dict(DAMAGED)
    pending = _pending(home)
    if pending is None:
        kept = _held_plan(home)
        if kept is None:
            return {"pending": False}
        today = clock.today(state.get("settings"), now).isoformat()
        out = {"pending": True, "phase": "planned", "quiz_id": None, "kind": kept["kind"],
               "plan": _plan_summary(kept)}
        if kept.get("date") == today:
            out["next_step"] = ("Write the sheet for these concepts, then quiz new --kind %s --file QUIZ.json. "
                                "Any other quiz new replaces this plan." % kept["kind"])
        else:
            out["stale"] = True
            out["next_step"] = "This plan was for another day: run quiz plan --kind %s again." % kept["kind"]
        return out
    if _expired(pending, now):
        out = {"pending": False, "expired": pending["quiz_id"]}
        kept = _saved_answers(pending)
        if kept:
            out.update({"title": pending.get("title"), "started": pending.get("date"), "saved": len(kept),
                        "next_step": EXPIRED_HINT})
        return out
    answers = pending.get("answers")
    saved = _saved_answers(pending) if answers is None else {}
    out = {"pending": True, "quiz_id": pending["quiz_id"], "kind": pending["kind"],
           "concept": _concept_ref(pending), "title": pending.get("title"),
           "age_hours": _age_hours(pending, now),
           "phase": "awaiting_answers" if answers is None else "awaiting_judgment",
           "questions": pending["public"],
           "answered": [q["id"] for q in pending["public"] if (answers or saved).get(q["id"])]}
    if saved:
        out["saved_answers"] = {q["id"]: saved[q["id"]] for q in pending["public"] if q["id"] in saved}
    if pending.get("concepts"):
        out["concepts"] = list(pending["concepts"])
    if _in_record(home, state, pending):
        # `record` was cut short before it deleted this copy, or a synced folder brought an older one back.
        out["already_recorded"] = True
        out["next_step"] = LEFTOVER_HINT % pending["quiz_id"]
    elif answers is not None:
        out["next_step"] = RESUME_HINT
    return out


def _saved_answers(pending: Union[typed.PendingQuiz, typed.DamagedQuiz]):
    saved = pending.get("saved_answers")
    return dict(saved) if isinstance(saved, dict) else {}


def discard(home, state, now):
    """Drop the quiz in progress and its figures. Refused once the learner's answers are in (E_ANSWERS_IN), unless
    it is a stray copy of a recorded quiz."""
    if _damaged(home):
        store.clear_pending(home, state)
        saved = store.commit(home, state, "quiz_discard", {"quiz_id": None, "damaged": True}, now)
        return {"discarded": None, "damaged": True, "dirty": saved["dirty"], "removed": saved["removed"]}
    pending = _pending(home)
    if pending is None:
        raise _no_pending()
    if pending.get("answers") is not None and not _in_record(home, state, pending):
        raise EttaError("E_ANSWERS_IN",
                        "The learner's answers to %s are in, so it cannot be discarded: a measurement "
                        "that was taken is recorded, whatever it shows." % pending["quiz_id"],
                        "quiz submit with no file shows the judging lists again; judge them and call "
                        "quiz record.")
    saved = _log_dropped(home, state, pending, "quiz_discard", now)
    return {"discarded": pending["quiz_id"], "dirty": saved["dirty"], "removed": saved["removed"]}


DAMAGED = {"pending": True, "damaged": True, "quiz_id": None, "phase": "damaged",
           "next_step": ("The quiz in progress cannot be read: its file is damaged, so its questions and "
                         "any answers are lost. Tell the learner, then run quiz discard (quiz new also "
                         "clears it).")}


def _in_record(home, state, pending: typed.PendingQuiz):
    """Whether this quiz is already recorded, so that the pending file is a stray copy."""
    if not _recorded(home, pending["quiz_id"]):
        return False
    if pending.get("kind") == "placement":
        return placement.placed(state)
    concepts = list(pending.get("concepts") or []) + ([pending["concept"]] if pending.get("concept") else [])
    return (any(store.row(state, cid).get("last_quiz") == pending["quiz_id"] for cid in concepts)
            or (pending["quiz_id"], True) in _row_quiz_ids(state, concepts))


def _damaged(home):
    """Whether the pending file cannot be read, or holds a quiz without a field that the commands need. A stored plan
    is not damaged."""
    if store.pending_damaged(home):
        return True
    pending = store.read_pending(home)
    if pending is None or not pending.get("sealed"):
        return False
    public = pending.get("public")
    return not (isinstance(pending.get("quiz_id"), str) and isinstance(pending.get("kind"), str)
                and isinstance(pending["sealed"], str) and isinstance(public, list)
                and all(isinstance(q, dict) and isinstance(q.get("id"), str) for q in public)
                and isinstance(pending.get("answers"), (dict, type(None)))
                and isinstance(pending.get("concepts"), (list, type(None)))
                and (not pending.get("concept") or "title" in pending))


def _pending(home) -> Optional[typed.PendingQuiz]:
    """The quiz in progress, or None. A stored plan is not a quiz."""
    pending = store.read_pending(home)
    if pending is None or not pending.get("sealed"):
        return None
    return pending


def _live_or_expired(home, now):
    """The expired or damaged quiz that a new start replaces, or None; a live one is refused."""
    if _damaged(home):
        return dict(DAMAGED_OLD)
    old = _pending(home)
    if old is not None and not _expired(old, now):
        raise EttaError("E_QUIZ_PENDING",
                        "A quiz is already in progress (%s, started %s hours ago)."
                        % (old["quiz_id"], _age_hours(old, now)),
                        "Finish it (quiz status shows it again) or drop it with quiz discard.")
    return old


def _open(home, now) -> typed.PendingQuiz:
    if _damaged(home):
        raise EttaError("E_PENDING_CORRUPT",
                        "The quiz in progress cannot be read: its file is damaged, so its questions and "
                        "any answers are lost.",
                        "Tell the learner their answers were lost, then run quiz discard and write a fresh quiz.")
    pending = _pending(home)
    if pending is None:
        raise _no_pending()
    if _expired(pending, now):
        raise EttaError("E_QUIZ_EXPIRED",
                        "The quiz %s was left for more than %d days and has expired, without penalty."
                        % (pending["quiz_id"], C.PENDING_QUIZ_TTL_HOURS // 24),
                        "Write a fresh quiz and call quiz new; that clears the expired one.")
    return pending


def _submitted(home, now) -> typed.PendingQuiz:
    pending = _open(home, now)
    if pending.get("answers") is None:
        raise EttaError("E_NOT_SUBMITTED",
                        "The learner's answers to %s have not been submitted yet." % pending["quiz_id"],
                        "Collect the answers and call quiz submit first.")
    return pending


def _no_pending():
    return EttaError("E_NO_PENDING_QUIZ", "There is no quiz in progress.",
                     "Start one with quiz new.")


def _expired_notice(old):
    count = len(_saved_answers(old))
    if not count:
        return None
    return ("the quiz started on %s (%s) expired with %d saved answer%s, which %s never graded: tell the "
            "learner before presenting this one"
            % (old.get("date"), old.get("title"), count, "" if count == 1 else "s", "was" if count == 1 else "were"))


DAMAGED_WARNING = ("the quiz in progress could not be read (its file was damaged) and was replaced; "
                   "its questions and any answers are lost, so tell the learner")
# Stands in for a damaged pending file that is being replaced (_live_or_expired).
DAMAGED_OLD: typed.DamagedQuiz = {"quiz_id": None, "kind": None, "concept": None, "damaged": True}


def _log_dropped(home: str, state, pending, event_type, now):
    """Log a quiz that will not be recorded, and delete its figures unless a quiz record uses the same files. The
    pending file of a discarded quiz is deleted too; that of an expired one is about to be overwritten."""
    kept_by_record = bool(_recorded(home, pending.get("quiz_id")))
    for q in pending.get("public") or []:
        figure = q.get("figure") if isinstance(q, dict) else None
        if isinstance(figure, dict) and figure.get("path") and not kept_by_record:
            store.remove_file(home, figure["path"], state)
    if event_type == "quiz_discard":
        store.clear_pending(home, state)
    payload: typed.QuizDroppedPayload = {"quiz_id": pending["quiz_id"], "kind": pending["kind"],
                                         "concept": pending.get("concept")}
    if pending.get("damaged"):
        payload["damaged"] = True
    return store.commit(home, state, event_type, payload, now)


def _expired(pending: typed.PendingQuiz, now):
    """Whether the quiz is PENDING_QUIZ_TTL_HOURS old, counted from `quiz new`. One whose answers are in never
    expires."""
    if pending.get("damaged"):
        return True
    if pending.get("answers") is not None:
        return False
    hours = _hours_since(pending.get("created_at"), now)
    return hours is None or hours >= C.PENDING_QUIZ_TTL_HOURS


def _age_hours(pending: typed.PendingQuiz, now):
    hours = _hours_since(pending.get("created_at"), now)
    return None if hours is None else math.floor(hours * 10 + 0.5) / 10


def _hours_since(stamp, now):
    then = clock.parse_iso(stamp)
    return None if then is None else (now - then).total_seconds() / 3600.0


def _concept_ref(quiz):
    if not quiz.get("concept"):
        return None
    return {"id": quiz["concept"], "title": quiz["title"]}


# --- save --------------------------------------------------------------------------------

def save(home, state, answers, now):
    """Keep the answers given so far, unchecked against the key, when the learner stops partway."""
    pending = _open(home, now)
    if pending.get("answers") is not None:
        raise EttaError("E_ANSWERS_IN",
                        "The learner's answers to %s are already submitted, so there is nothing to save."
                        % pending["quiz_id"],
                        "quiz submit with a file replaces the answers; otherwise judge them and call "
                        "quiz record.")
    public = pending["public"]
    given = _by_question(_answers_given(answers), public, "answers")
    kept = _saved_answers(pending)
    added = []
    for q in public:
        if q["id"] in given:
            text = _answer_text(q["id"], given[q["id"]])
            if text:
                kept[q["id"]] = text
                added.append(q["id"])
    pending["saved_answers"] = kept
    store.refuse_if_stale(home, state)      # E_BUSY before the quiz file is touched
    dirty = [store.write_pending(home, pending)]
    answered = [q["id"] for q in public if q["id"] in kept]
    # The history keeps which questions were saved, never the learner's words.
    saved = store.commit(home, state, "quiz_save",
                         {"quiz_id": pending["quiz_id"], "saved": added, "answered": len(answered)}, now)
    return {"quiz_id": pending["quiz_id"], "saved": added, "answered": answered,
            "missing": [q["id"] for q in public if q["id"] not in kept],
            "dirty": _unique(dirty + saved["dirty"]), "removed": saved["removed"]}


# --- submit ----------------------------------------------------------------------------

def submit(home, state, cur, answers, now, blank_rest=False):
    """Check the learner's answers to the whole quiz against the key. The reply is for the tutor only. An answer in
    the file replaces a saved one; submitting again replaces them all."""
    pending = _open(home, now)
    questions = store.unseal(pending["sealed"])
    saved = _saved_answers(pending) if pending.get("answers") is None else {}
    given = _answers(answers, questions, blank_rest, saved)
    objective = {q["id"]: grading.grade_objective(q, given[q["id"]]) for q in questions}
    pending["answers"] = given
    pending.pop("saved_answers", None)
    pending["objective"] = store.seal(objective)   # sealed too: it spells out the key
    pending["submitted_at"] = clock.iso(now)
    store.refuse_if_stale(home, state)      # E_BUSY before the quiz file is touched
    dirty = [store.write_pending(home, pending)]
    blank = sum(1 for text in given.values() if not text)
    payload = {"quiz_id": pending["quiz_id"], "answered": len(given) - blank, "blank": blank}
    saved = store.commit(home, state, "quiz_submit", payload, now)
    out = _judging_lists(pending, questions, objective)
    out["dirty"] = dirty + saved["dirty"]
    return out


def judging(home, now):
    """The tutor's judging lists again: what `quiz submit` with no file returns."""
    pending = _submitted(home, now)
    questions = store.unseal(pending["sealed"])
    return _judging_lists(pending, questions, _checked_now(pending, questions))


def _checked_now(pending: typed.PendingQuiz,
                 questions: List[typed.Question]) -> Dict[str, Optional[typed.KeyedResult]]:
    """The key's verdict on every submitted answer, worked out now: the checker may have been corrected since
    `submit` sealed its own."""
    return {q["id"]: grading.grade_objective(q, _given(pending)[q["id"]]) for q in questions}


def _as_first_credited(checked: Dict[str, Optional[typed.KeyedResult]],
                       key_credited) -> Dict[str, Optional[typed.KeyedResult]]:
    """For a replay: `checked`, with the answers in `key_credited` marked correct. The checker is stricter now and
    would lower a result the learner already has (quizlog.KEY_CREDITED)."""
    out = dict(checked)
    for qid in key_credited:
        keyed = out.get(qid)
        if keyed is not None and keyed["verdict"] != "correct" and keyed["learner_answer"] != grading.BLANK:
            out[qid] = grading.credited(keyed)
    return out


def _given(pending: typed.PendingQuiz) -> Dict[str, str]:
    return cast(Dict[str, str], pending["answers"])


def _credited_then(pending: typed.PendingQuiz):
    """Ids of the answers the checker credited when they were submitted."""
    sealed = store.unseal(pending["objective"])
    return [qid for qid, keyed in sealed.items() if isinstance(keyed, dict) and keyed.get("verdict") == "correct"]


def _answers_given(obj):
    """The answers in an answers file: {"answers": {...}} or the bare {"q1": ...}. Anything beside "answers" is
    refused, except in a replay, which sends what was once accepted."""
    if not isinstance(obj, dict) or "answers" not in obj:
        return obj
    inner = obj["answers"]
    if store.replaying():
        return inner if isinstance(inner, dict) else obj
    if not isinstance(inner, dict):
        raise EttaError("E_BAD_FILE",
                        'The answers file holds "answers": %s, which is not a JSON object keyed by '
                        "question id." % _as_sent(inner, 120),
                        'Write {"answers": {"q1": ..., "q2": ...}}, or the bare {"q1": ..., "q2": ...}, '
                        "and run the command again. Nothing was changed.")
    beside = ['"%s"' % key for key in obj if key != "answers"]
    if beside:
        raise EttaError("E_BAD_FILE",
                        'The answers file holds "answers" and, beside it, %s: beside "answers" nothing '
                        "is read, so %s would be dropped." % (_names(beside), _names(beside)),
                        'Put every answer inside "answers", and remove a key that is not a question '
                        'id; or write the bare {"q1": ..., "q2": ...} with no "answers" key. Then run '
                        "the command again. Nothing was changed.")
    return inner


def _answers(obj, questions: List[typed.Question], blank_rest, saved=None):
    given = dict(saved or {})
    given.update(_by_question(_answers_given(obj), questions, "answers"))
    missing = [q["id"] for q in questions if q["id"] not in given]
    if missing and not blank_rest:
        raise EttaError("E_INCOMPLETE", "No answer for: %s." % ", ".join(missing),
                        "Ask the learner once for the missing answers. If they want to leave them, "
                        "submit again with --blank-rest (a blank counts as wrong).")
    return {q["id"]: _answer_text(q["id"], given.get(q["id"])) for q in questions}


def _answer_text(qid, value):
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise EttaError("E_BAD_ANSWERS", "The answer to %s must be text or a number." % qid,
                        'Write each answer as a string, for example {"%s": "x = 4"}.' % qid)
    text = value.strip() if isinstance(value, str) else quizschema.number_text(value)
    if len(text) > C.ANSWER_MAX_CHARS:
        # Refused, never cut: the tutor would judge something the learner did not write.
        raise EttaError("E_BAD_ANSWERS",
                        "The answer to %s is %d characters long; an answer holds at most %d."
                        % (qid, len(text), C.ANSWER_MAX_CHARS),
                        "Nothing was saved. Send the learner's work and final answer for %s again "
                        "without what does not count toward it (the question copied out, crossed-out "
                        "attempts), keeping every step and the conclusion as they wrote them." % qid)
    return text


def _by_question(mapping, questions: Union[List[typed.Question], List[typed.PublicQuestion]], what):
    """`mapping` re-keyed by canonical question id ("Q3" and "3" both mean "q3")."""
    if not isinstance(mapping, dict):
        raise EttaError("E_BAD_FILE", "The %s must be a JSON object keyed by question id." % what,
                        'For example {"q1": ..., "q2": ...}.')
    known = set(q["id"] for q in questions)
    out: Dict[str, object] = {}
    written: Dict[str, str] = {}        # {question id: the key as the file spelled it}
    unknown: List[str] = []
    twice: List[str] = []
    for key, value in mapping.items():
        qid = str(key).strip().lower()
        if qid.isascii() and qid.isdigit():     # "3" and "03"; not other digit characters
            qid = "q" + (qid.lstrip("0") or "0")
        if qid not in known:
            unknown.append(str(key))
        elif qid in out:
            twice.append('%s ("%s" and "%s")' % (qid, written[qid], key))
        else:
            out[qid], written[qid] = value, str(key)
    if unknown:
        raise EttaError("E_UNKNOWN_QUESTION",
                        "The %s name questions this quiz does not have: %s." % (what, ", ".join(unknown)),
                        "This quiz has q1 to q%d." % len(questions))
    if twice:
        raise EttaError("E_BAD_FILE",
                        "The %s name a question more than once: %s." % (what, ", ".join(twice)),
                        "Give each question one entry, keyed q1 to q%d, and run the command again. "
                        "Nothing was changed." % len(questions))
    return out


def _judging_lists(pending: typed.PendingQuiz, questions: List[typed.Question],
                   objective: Dict[str, Optional[typed.KeyedResult]]):
    auto_correct, blank, to_verify, to_judge = [], [], [], []
    for q in questions:
        qid = q["id"]
        keyed = objective[qid]
        answer = _given(pending)[qid]
        if not answer:
            blank.append(qid)
        elif keyed is None or keyed["verdict"] == "uncertain":
            item: Dict[str, object] = {"id": qid, "type": q["type"], "concept_id": q.get("concept_id"),
                                       "prompt": q["prompt"], "learner_answer": answer}
            if keyed is None:
                item["rubric"] = q["rubric"]
            else:
                item["accepted"] = q["blanks"]
                item["tolerance"] = q.get("tolerance")
                item["misconception"] = keyed["misconception"]
            item["explanation"] = q["explanation"]
            if keyed is not None and grading.restates_prompt(q, answer):
                item["note"] = RESTATES_NOTE if grading.equals_key(q, answer) else REPEATS_NOTE
            elif keyed is not None and grading.equals_key(q, answer):
                item["note"] = DECIMAL_NOTE
            to_judge.append(_without_empty(item))
        elif keyed["verdict"] == "correct":
            auto_correct.append(qid)
        else:
            item = {
                "id": qid, "type": q["type"], "concept_id": q.get("concept_id"), "prompt": q["prompt"],
                "learner_answer": keyed["learner_answer"], "key": keyed["correct_answer"],
                "tolerance": q.get("tolerance"),
                "explanation": q["explanation"], "misconception": keyed["misconception"]}
            if q["type"] == "multiple_choice" and grading.names_no_option(q, answer):
                item["options"] = [{"id": option["id"], "text": option["text"]} for option in q["options"]]
                item["key_id"] = next((option["id"] for option in q["options"] if option.get("isCorrect")), None)
                item["note"] = NO_OPTION_NOTE
            to_verify.append(_without_empty(item))
    return {"quiz_id": pending["quiz_id"], "auto_correct": auto_correct, "blank": blank,
            "to_verify": to_verify, "to_judge": to_judge, "instructions": INSTRUCTIONS}


# --- record ----------------------------------------------------------------------------

def record(home: str, state, cur, judgments, felt, now):
    pending = _submitted(home, now)
    # Judgments being replayed were accepted when they were first sent, so newer refusals are skipped.
    fresh = not store.replaying()
    if fresh:
        _refuse_two_forms(judgments)
    key_credited = [] if fresh else quizlog.key_credited(judgments)
    judgments, felt = _judgments(judgments, felt)
    questions = store.unseal(pending["sealed"])
    today = clock.today(state.get("settings"), now)
    if fresh:
        _refuse_unread_keys(_by_question(judgments, questions, "judgments"))
    checked = _as_first_credited(_checked_now(pending, questions), key_credited)
    quiz: typed.QuizBeingGraded = {
        "quiz_id": pending["quiz_id"], "kind": pending["kind"], "concept": pending["concept"],
        "title": pending["title"], "date": today.isoformat(),
        "created_at": pending["created_at"], "recorded_at": clock.iso(now),
        "hash": pending["hash"], "felt": felt, "questions": questions,
        "answers": _given(pending),
        "results": _results(questions, _given(pending), checked,
                            judgments, credited_then=_credited_then(pending)),
    }
    if pending.get("concepts"):
        quiz["concepts"] = list(pending["concepts"])
    if fresh:
        # After _results: when a free response is judged by a bare number, its message asks for {"score": ...}.
        _refuse_unread_judgments(_by_question(judgments, questions, "judgments"))
        _refuse_unmeant_judgments(questions, checked, _by_question(judgments, questions, "judgments"),
                                  quiz["results"])
    _refuse_empty(quiz, "E_BAD_JUDGMENT")
    _set_score(quiz)
    quizlog.begin(quiz, _by_question(judgments, questions, "judgments"), felt)
    if quiz["kind"] == "placement":
        out = _record_placement(home, state, cur, quiz, now)
    else:
        touched = _touched(quiz)
        for cid in touched:
            # A failed test-out, and a capstone left for later, are on the row only as its `last_testout`.
            if quiz["quiz_id"] in (store.row(state, cid).get("last_quiz"),
                                   store.row(state, cid).get("last_testout")):
                raise EttaError("E_ALREADY_RECORDED",
                                "The quiz %s is already in the learner's record." % quiz["quiz_id"],
                                "Clear the leftover copy with quiz discard; quiz review %s shows the result."
                                % quiz["quiz_id"])
        for cid in touched:
            _part(quiz, cid)["before"] = store.row(state, cid)
        was = _snapshot(state, cur, quiz, today, touched)
        out = _grade_and_save(home, state, cur, quiz, was, "quiz_record", now, touched)
    # The quiz in progress is deleted only once the result is saved. If deleting fails, the reply warns.
    out["removed"] = _unique(out.get("removed", []))
    try:
        out["removed"] = _unique(out["removed"] + store.clear_pending(home))
    except EttaError as exc:
        out["warnings"] = list(out.get("warnings") or []) + [LEFTOVER_WARNING % exc.message]
    return out


def _refuse_two_forms(obj):
    """Refuse (E_BAD_JUDGMENT) a judgments file in neither of the two forms _judgments reads."""
    if not isinstance(obj, dict) or "judgments" not in obj:
        return
    if not isinstance(obj["judgments"], dict):
        raise EttaError("E_BAD_JUDGMENT",
                        'The judgments file holds "judgments": %s, which is not a JSON object keyed by '
                        "question id." % _as_sent(obj["judgments"], 120),
                        'Write {"judgments": {"q1": {...}, "q2": {...}}}, or the bare {"q1": {...}, "q2": '
                        "{...}}; when nothing needs judging, call quiz record with no file. Nothing was "
                        "recorded.")
    beside = ['"%s"' % key for key in obj if key not in ("judgments", "felt")]
    if beside:
        raise EttaError("E_BAD_JUDGMENT",
                        'The judgments file holds "judgments" and, beside it, %s: beside "judgments" only '
                        '"felt" is read, so %s would be dropped.' % (_names(beside), _names(beside)),
                        'Put every question\'s judgment inside "judgments", and remove a key that is '
                        'not a question id; or write the bare {"q1": {...}, "q2": {...}} with no '
                        '"judgments" key. Then call quiz record again. Nothing was recorded.')


def _judgments(obj, felt):
    """(judgments by question, felt) from a judgments file: {"judgments": {...}, "felt": ...}
    or the bare {question id: judgment} object. The `felt` argument wins over the file's."""
    obj = dict(obj) if isinstance(obj, dict) else ({} if obj is None else obj)
    if isinstance(obj, dict):
        from_file = obj.pop("felt", None)     # always taken out: not a question id
        felt = felt or from_file
        if "judgments" in obj:
            obj = obj["judgments"] or {}
    if felt not in FELT:
        raise EttaError("E_BAD_FELT", "felt must be \"hard\" or \"ok\", not %s." % _as_sent(felt),
                        "Leave it out unless the learner struggled.")
    return obj, felt


def _refuse_unread_keys(judged):
    """Refuse (E_BAD_JUDGMENT) a key grading does not read, such as "pattern" for "error_pattern"."""
    unread = []
    for qid, judgment in judged.items():
        for key in judgment if isinstance(judgment, dict) else ():
            if key not in JUDGMENT_KEYS:
                meant = JUDGMENT_KEY_MEANT.get(key)
                unread.append('%s "%s"%s' % (qid, key, ' (write "%s")' % meant if meant else ""))
    if unread:
        raise EttaError("E_BAD_JUDGMENT",
                        "These judgments hold keys that are not read: %s." % ", ".join(unread),
                        "A judgment holds only: %s. Correct the names and call quiz record again. "
                        "Nothing was recorded." % ", ".join(JUDGMENT_KEYS))


def _refuse_unread_judgments(judged):
    """Refuse (E_BAD_JUDGMENT) a judgment that is not a JSON object. None is no judgment."""
    for qid, judgment in judged.items():
        if judgment is not None and not isinstance(judgment, dict):
            raise EttaError("E_BAD_JUDGMENT",
                            "%s: a judgment is a JSON object, not %s." % (qid, _as_sent(judgment)),
                            'Write it as {"%s": {"error_pattern": "...", "note": "..."}}, with the keys '
                            "that apply, and call quiz record again. Nothing was recorded." % qid)


_SAYS_A_VERDICT = ("verdict", "override")
_VERDICTS = ("correct", "incorrect")
_TEXT_KEYS = ("feedback", "error_pattern", "note")


def _refuse_unmeant_judgments(questions: List[typed.Question], keyed: Dict[str, Optional[typed.KeyedResult]],
                              judged, results: List[typed.Result]) -> None:
    """Refuse (E_BAD_JUDGMENT) a judgment that grading would read as something other than it says: an unread value,
    two verdicts, a "score" at odds with the result, or a "basis" with no "override".

    `keyed` is the key's result for each answer. These checks are not in grading.apply_judgment, because
    quizlog.first_judgments runs that on judgments accepted before the checks existed."""
    final = {result["id"]: result for result in results}
    for q in questions:
        qid = q["id"]
        judgment = judged.get(qid)
        if not isinstance(judgment, dict):
            continue
        _refuse_unread_values(qid, judgment)
        said = _said(judgment)
        if len({verdict for _words, verdict in said}) > 1:
            raise EttaError("E_BAD_JUDGMENT",
                            "%s: its judgment says two things: %s." % (qid, ", and ".join(
                                words for words, _verdict in said)),
                            "Decide which is meant and send only what says it; for a written answer the "
                            '"score" alone decides. Then call quiz record again. Nothing was recorded.')
        key_said = keyed[qid]
        if key_said is None or key_said["verdict"] not in _VERDICTS:
            continue        # the judgment decided it
        blank = key_said["learner_answer"] == grading.BLANK
        stands = final[qid]["verdict"]
        credit = ('To credit it write {"override": "correct", "basis": "key_error" or "equivalent_answer"}; '
                  "if the answer is wrong, remove %s. Then call quiz record again. Nothing was recorded.")
        leave_out = ('If the key was wrong, so that this answer should not have been credited, write '
                     '"set_aside": "invalid" instead; otherwise remove %s. Then call quiz record again. '
                     "Nothing was recorded.")
        where = ("%s was left blank" if blank else "%s matched the answer key" if key_said["verdict"] == "correct"
                 else "%s was marked incorrect by the answer key") % qid
        for words, verdict in said:
            if verdict != stands:           # only a "score" can still differ here
                raise EttaError("E_BAD_JUDGMENT",
                                "%s, and its judgment gives %s: %s, so it would stay %s."
                                % (where, words, "there is nothing to credit" if blank
                                   else "only a written answer is scored", stands),
                                ('Remove "score" from this judgment and call quiz record again. Nothing was '
                                 "recorded.") if blank
                                else (leave_out if stands == "correct" else credit) % '"score"')
        if (judgment.get("basis") is not None and judgment.get("override") is None
                and judgment.get("set_aside") is None):
            if key_said["verdict"] == "correct":
                raise EttaError("E_BAD_JUDGMENT",
                                '%s, and its judgment gives a "basis" with no "override": a basis is read '
                                "only with an override." % where, leave_out % '"basis"')
            raise EttaError("E_BAD_JUDGMENT",
                            '%s, and its judgment gives a "basis" with no "override", so it would stay '
                            "incorrect." % where,
                            ('Remove "basis" from this judgment and call quiz record again. Nothing was '
                             "recorded.") if blank else credit % '"basis"')


def _refuse_unread_values(qid, judgment) -> None:
    """Refuse (E_BAD_JUDGMENT) a value grading does not read. Null counts as absent."""
    takes = None
    for key in _SAYS_A_VERDICT + ("basis", "score") + _TEXT_KEYS:
        value = judgment.get(key)
        if value is None:
            continue
        if key in _SAYS_A_VERDICT and value not in _VERDICTS:
            takes = '"correct" or "incorrect"'
        elif key == "basis" and not (isinstance(value, str) and value in grading.OVERRIDE_BASES):
            takes = " or ".join('"%s"' % basis for basis in grading.OVERRIDE_BASES)
        elif key == "score" and not grading.usable_score(value):
            takes = "a number from 0 to 1"
        elif key in _TEXT_KEYS and not isinstance(value, str):
            takes = "text"
        if takes:
            raise EttaError("E_BAD_JUDGMENT",
                            '%s: "%s" takes only %s, not %s.' % (qid, key, takes, _as_sent(value)),
                            "Write it in those exact words (lower case, in quotes), or leave it out, and "
                            "call quiz record again. Nothing was recorded." if key in _SAYS_A_VERDICT + ("basis",)
                            else "Correct it, or leave it out, and call quiz record again. Nothing was "
                                 "recorded.")


def _said(judgment):
    """What a judgment, or a change of `quiz amend`, says the answer is: [(its words as sent, "correct" or
    "incorrect")]."""
    said = [('"%s": "%s"' % (key, judgment[key]), judgment[key]) for key in _SAYS_A_VERDICT
            if isinstance(judgment.get(key), str) and judgment[key] in _VERDICTS]
    score = judgment.get("score")
    if grading.usable_score(score):
        verdict = "correct" if score >= C.FREE_RESPONSE_PASS else "incorrect"
        words = '"score": %s, which counts as %s' % (json.dumps(score), verdict)
        if len({v for _w, v in said} | {verdict}) > 1:
            words += " (a written answer counts as right from %s)" % _decimal(C.FREE_RESPONSE_PASS)
        said.append((words, verdict))
    return said


def _results(questions: List[typed.Question], answers: Dict[str, str],
             objective: Dict[str, Optional[typed.KeyedResult]], judgments, credited_then=()) -> List[typed.Result]:
    """One final result per question: the key's verdict with the tutor's judgment merged in. E_MISSING_JUDGMENT
    names every question that cannot be settled yet."""
    judged = _by_question(judgments, questions, "judgments")
    problems = [grading.judgment_problem(q, objective[q["id"]], judged.get(q["id"]))
                or _unseen_problem(q, objective[q["id"]], answers[q["id"]], judged.get(q["id"]), credited_then)
                for q in questions]
    problems = [problem for problem in problems if problem]
    if problems:
        raise EttaError("E_MISSING_JUDGMENT", "; ".join(problems) + ".",
                        "Add these to the judgments file and call quiz record again.")
    results: List[typed.Result] = []
    for q in questions:
        keyed = objective[q["id"]]          # None for a free response that was answered
        graded = grading.apply_judgment(q, keyed, judged.get(q["id"]))
        result: typed.Result = {
            **graded,
            "id": q["id"],
            "learner_answer": keyed["learner_answer"] if keyed else answers[q["id"]],
            "correct_answer": keyed["correct_answer"] if keyed else None}
        results.append(result)
    return results


def _unseen_problem(question: typed.Question, keyed: Optional[typed.KeyedResult], answer, judgment, credited_then):
    """Why an answer credited at `submit` that the checker now marks wrong cannot be recorded yet, or None. The tutor
    saw it only in `auto_correct`, so it needs an override or an error pattern first."""
    if (question["id"] not in credited_then or not answer or keyed is None
            or keyed["verdict"] != "incorrect"):
        return None
    judgment = judgment if isinstance(judgment, dict) else {}
    if judgment.get("override") is not None or grading.sanitize_pattern(judgment.get("error_pattern")):
        return None
    return ("%s was credited when the answers were submitted, and the checker, corrected since, now marks "
            "it wrong: run quiz submit with no file for the lists as they stand now, re-derive it, and "
            'give its "error_pattern", or override it with a basis if the answer is right' % question["id"])


def _refuse_empty(quiz: typed.EitherQuiz, code):
    """Refuse when every question of the quiz, or of one concept on a sheet, was set aside. Refuse any "set_aside" or
    "not_transfer" on a placement check."""
    marked = [result["id"] for result in quiz["results"]
              if result.get("set_aside") or result.get("not_transfer")]
    if quiz["kind"] == "placement" and marked:
        raise EttaError(code, "%s: a placement check takes no \"set_aside\" or \"not_transfer\"." % _names(marked),
                        "Remove them and call the command again.")
    for cid in _touched(quiz) or [None]:
        if not _pairs(quiz, cid):
            where = (" on %s" % cid) if cid and quiz["kind"] in SHEET_KINDS else ""
            raise EttaError(code, "Every question%s was set aside, so nothing would be left to record." % where,
                            "Set aside only the questions that repeated an earlier quiz or whose answer "
                            "key was wrong; a quiz that was all repeats is better discarded and written "
                            "again before it is answered.")


def _set_score(quiz: typed.EitherQuiz) -> None:
    quiz["score"] = _score(_pairs(quiz))
    quiz["passed"] = sm2.is_pass(quiz["score"]["correct"], quiz["score"]["total"])
    if _testout_short(quiz):
        quiz["passed"] = False


def _testout_short(quiz: typed.EitherQuiz) -> bool:
    """Whether questions set aside left a test-out too short for a pass or to count against the daily limit."""
    return quiz["kind"] == "testout" and len(_pairs(quiz)) < C.QUIZ_KINDS["testout"][1]


def _score(pairs: List[Tuple[typed.Question, typed.Result]]) -> typed.Score:
    """The score over these pairs. Partial credit is listed, never added in: the percent is answers counted right."""
    total = len(pairs)
    correct = sum(1 for _q, result in pairs if result["verdict"] == "correct")
    out: typed.Score = {"correct": correct, "total": total,
                        "percent": int(math.floor(100.0 * correct / total + 0.5)) if total else 0}
    part: List[typed.PartialCredit] = [
        {"question": _number(result["id"]), "score": result["score"],
         "counted": "right" if result["verdict"] == "correct" else "wrong"}
        for _q, result in pairs if result["score"] is not None and 0 < result["score"] < 1]
    if part:
        out["partial_credit"] = part
    return out


def _number(qid):
    digits = "".join(ch for ch in str(qid) if ch.isdigit())
    return int(digits) if digits else 0


def _record_placement(home, state, cur, quiz: typed.QuizBeingGraded, now):
    placement.refuse_if_placed(state)
    today = clock.today(state.get("settings"), now)
    open_before = projects.available_ids(state, cur, today)
    concept_of = {q["id"]: q["concept_id"] for q in quiz["questions"]}
    answers = [{"concept_id": concept_of[result["id"]], "correct": result["verdict"] == "correct"}
               for result in quiz["results"]]
    quiz["review"] = _review(quiz)
    dirty = _save_files(home, cur, _whole(quiz))
    placed = placement.apply_result(home, state, cur, answers, now)   # commits
    out = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "title": quiz["title"],
           "score": quiz["score"], "review": quiz["review"]}
    out.update(placed)
    out["projects_unlocked"] = projects.unlocked_by(open_before, state, cur, today)
    out["dirty"] = dirty + placed["dirty"]
    out["removed"] = list(placed.get("removed") or [])
    return out


# --- grading a quiz into the learner's state (record and amend) --------------------------

def _whole(quiz: typed.EitherQuiz) -> typed.QuizRecord:
    """A cast for the type checker. Use it once every field that a typed.QuizBeingGraded may lack is set."""
    return cast(typed.QuizRecord, quiz)


def _touched(quiz: typed.EitherQuiz):
    if quiz["kind"] in SHEET_KINDS:
        return list(quiz.get("concepts") or [])
    return [quiz["concept"]] if quiz.get("concept") else []


def _part(quiz: typed.EitherQuiz, cid):
    """The dict with one concept's "before", "after" and "quality": the quiz itself, or its part of a sheet."""
    if quiz["kind"] in SHEET_KINDS:
        return quiz.setdefault("per_concept", {}).setdefault(cid, {})
    return quiz


def _pairs(quiz: typed.EitherQuiz, cid=None, every=False) -> List[Tuple[typed.Question, typed.Result]]:
    """(question, result) pairs in question order, without questions set aside unless `every`; with `cid`, only that
    concept's on a sheet."""
    by_id = {q["id"]: q for q in quiz["questions"]}
    pairs = [(by_id[result["id"]], result) for result in quiz["results"]
             if every or not result.get("set_aside")]
    if cid is not None and quiz["kind"] in SHEET_KINDS:
        pairs = [(q, result) for q, result in pairs if q.get("concept_id") == cid]
    return pairs


def _as_transfer(q: typed.Question, result: typed.Result):
    return bool(q["is_transfer"]) and not result.get("not_transfer")


def _passed_on(quiz: typed.EitherQuiz, cid):
    """Whether the learner passed this concept's part of the quiz. On a sheet its own share decides, not the quiz's
    "passed"."""
    if quiz["kind"] not in SHEET_KINDS:
        return quiz["passed"]
    score = _score(_pairs(quiz, cid))
    return sm2.is_pass(score["correct"], score["total"], share=quiz["kind"] == "mixed")


def _shares(quiz: typed.QuizRecord, cur=None):
    """Each concept's share of a sheet: [{"id", "title", "score", "passed"}], [] for any other quiz. A milestone's
    share has no "passed": two questions are not a pass or a fail."""
    if quiz["kind"] not in SHEET_KINDS:
        return []
    out = []
    for cid in _touched(quiz):
        share = {"id": cid}
        if cur is not None and cur.has(cid):
            share["title"] = cur.meta(cid)["title"]
        share["score"] = _score(_pairs(quiz, cid))
        if quiz["kind"] != "milestone":
            share["passed"] = _passed_on(quiz, cid)
        out.append(share)
    return out


def _snapshot(state, cur, quiz: typed.EitherQuiz, today, cids):
    """How things stand before the command changes them, for the reply to compare with. "seeds" are the prerequisites
    that a passed test-out will mark as placed."""
    seeds = []
    cid = quiz.get("concept")
    if quiz["kind"] == "testout" and quiz["passed"] and cur.kind(cid) != "capstone":
        seeds = placement.concept_credit_ids(state, cur, cid)
    found = session.statuses(state, cur, today)
    return {"statuses": {key: info["status"] for key, info in found.items()},
            "rows": {key: store.row(state, key) for key in cids},
            "level": gamify.level(_xp_total(state))["level"],
            "seeds": seeds,
            "projects": projects.available_ids(state, cur, today)}


def _grade_and_save(home, state, cur, quiz: typed.EitherQuiz, was, event_type, now, cids, owed=None):
    """Apply a graded quiz to the learner's state, save it all in one commit, and build the reply.

    The rows of `cids` must be as they were before the quiz. With `owed` (quizlog.owed) the amendment is already in
    the history, so only the quiz's files are written and `state` is not saved."""
    today = clock.today(state.get("settings"), now)
    quiz_day = clock.parse_date(quiz["date"])
    kind = quiz["kind"]
    first = event_type == "quiz_record"

    earned, credited = [], None
    asked = requestlist.unquizzed(state, cur) if first else []    # before any row changes
    counted = quiz["passed"] or kind != "testout"   # a failed test-out leaves the concept as it was
    _keep_tagged_mistakes(state, quiz)              # before _credit, which leaves out the topics missed here
    left = _left_for_later(state, cur, quiz) if counted and kind == "testout" else None
    if counted:
        # Places the prerequisites never started. _stand_behind handles the ones placed earlier.
        placement.mark(state, was["seeds"], quiz_day, quiz["quiz_id"])
        quiz["seeded"] = quiz.get("seeded", []) + was["seeds"]
        _update_concepts(state, cur, quiz, cids, quiz_day, left)
        if kind == "testout":
            credited = _credit(state, cur, quiz, was["seeds"], quiz_day)
            _stand_behind(state, cur, quiz)
            _finish_onboarding(state, quiz, credited)
        if kind == "milestone" and first:
            _count_milestone(state, quiz_day)
        earned = _award_xp(state, cur, quiz, cids, quiz_day, today, first)
    else:
        _note_failed_testout(state, cur, quiz, cids)
        if first:
            event_type = "testout_failed"
    gamify.touch_streak(state, quiz_day)
    for cid in cids:
        _part(quiz, cid)["after"] = store.row(state, cid)
    quiz["xp"] = quiz.get("xp", []) + earned
    event = {"kind": kind, "percent": quiz["score"]["percent"]}
    if not counted and _testout_short(quiz):
        del event["percent"]        # "5 of 5" on a test-out too short to count is no perfect score
    badges = gamify.check_badges(state, cur, today, event=event)
    quiz["badges"] = quiz.get("badges", []) + [badge["id"] for badge in badges]
    quiz["review"] = _review(quiz)
    quiz = _whole(quiz)
    if first:
        requestlist.drop_met(state, cur, asked, taken=quiz.get("concept") if kind == "testout" else None)

    # `quiz record` writes the files first: if the commit fails, the pending quiz is still there to record again.
    # `quiz amend` writes them last, because the record file is what marks a question as amended: if that write
    # fails, the same amend sent again writes only the files (`owed`).
    dirty = _save_files(home, cur, quiz) if first else []
    payload = _graded_payload(quiz, cids, first)
    if not first:
        payload.update(quizlog.event_fields(quiz))
    if owed is not None:
        if not quizlog.same_amendment(payload, owed):
            raise _owed_first(quiz, owed)       # before any file is written
        written: List[str] = []                 # already saved the first time
        removed: List[str] = []
    else:
        saved = store.commit(home, state, event_type, payload, now)
        written, removed = saved["dirty"], saved["removed"]
    if not first:
        dirty = _save_files(home, cur, quiz)

    reply = _reply(home, state, cur, quiz, was, cids, counted, earned, credited, badges, today)
    if owed is not None:
        reply["saved_earlier"] = owed["event"].get("at")
    reply["dirty"] = dirty + written
    reply["removed"] = removed
    return reply


def _update_concepts(state, cur, quiz: typed.EitherQuiz, cids, quiz_day, left):
    """Fold a counted quiz into the row of each concept in `cids`. `left`: see _left_for_later."""
    for cid in cids:
        if left and cid in left["ids"]:
            # Not credited, but the test-out counts for the daily limit and the fresh-questions check.
            row = store.row(state, cid)
            _note_testout_sat(row, quiz)
            store.set_row(state, cid, row)
            continue
        _part(quiz, cid)["quality"] = _update_concept(state, cur, quiz, cid, quiz_day)


def _graded_payload(quiz: typed.QuizRecord, cids, first) -> typed.GradedPayload:
    kind, score = quiz["kind"], quiz["score"]
    payload: typed.GradedPayload = {
        "quiz_id": quiz["quiz_id"], "kind": kind, "concept": quiz.get("concept"),
        "n_correct": score["correct"], "total": score["total"], "percent": score["percent"],
        "quality": quiz.get("quality"),
        "questions": [_without_empty({"id": result["id"], "verdict": result["verdict"],
                                      "pattern": result["pattern"],
                                      "set_aside": result.get("set_aside"),
                                      "not_transfer": result.get("not_transfer")})
                      for result in quiz["results"]]}
    if kind in SHEET_KINDS:
        payload["concepts"] = cids
        payload["quality"] = {cid: _part(quiz, cid).get("quality") for cid in cids}
    if not first and quiz.get("amended"):
        payload["amended"] = {qid: {"basis": change["basis"], "was": change["was"]}
                              for qid, change in quiz["amended"].items()}
    return payload


def _note_failed_testout(state, cur, quiz: typed.EitherQuiz, cids):
    """Note a failed test-out and its mistakes on the concept's row. A capstone's mistakes go to the concepts its
    questions name (_keep_tagged_mistakes)."""
    for cid in cids:
        row = store.row(state, cid)
        _note_testout_sat(row, quiz)
        if cur.kind(cid) != "capstone":
            row["mistakes"] = store.merge_mistakes(_mistakes(quiz, _own(quiz, cid)), row["mistakes"])
        store.set_row(state, cid, row)


def _note_testout_sat(row, quiz: typed.EitherQuiz):
    """Note on the concept's row a test-out that did not count as a quiz on it (failed, or a capstone left for
    later). Calling this again for the same quiz does not count it twice.

    One too short to count stays out of `quiz_ids` and `testouts`, from which session.testout_waits works out the
    wait. Its questions are still not asked again (_row_quiz_ids)."""
    if _testout_short(quiz):
        row["last_testout"] = quiz["quiz_id"]
        row["short_testouts"] = _newest_first(quiz["quiz_id"], row.get("short_testouts"))
        return
    if row.get("last_testout") != quiz["quiz_id"]:
        row["testouts"] = session.count_one_more(row.get("testouts"), quiz["date"])
    # Set last_testout first: _with_quiz may start its list from it, and the old value may be a short test-out.
    row["last_testout"] = quiz["quiz_id"]
    row["quiz_ids"] = _with_quiz(row, quiz["quiz_id"])


def _with_quiz(row, quiz_id):
    """The row's `quiz_ids` with this quiz first. A row without a list starts it from its last quiz and test-out."""
    earlier = row.get("quiz_ids")
    if not isinstance(earlier, list):
        earlier = [row.get("last_quiz"), row.get("last_testout")]
    return _newest_first(quiz_id, earlier)


def _newest_first(quiz_id, earlier):
    earlier = earlier if isinstance(earlier, list) else []
    ids = [quiz_id] + [qid for qid in earlier if isinstance(qid, str) and qid and qid != quiz_id]
    return ids[:QUIZ_IDS_KEPT]


def _own(quiz: typed.EitherQuiz, cid, pairs: Optional[List[Tuple[typed.Question, typed.Result]]] = None):
    """The pairs that are about `cid` itself: a question of a capstone's test-out may name another concept."""
    pairs = _pairs(quiz, cid) if pairs is None else pairs
    return [(q, result) for q, result in pairs if q.get("concept_id") in (None, cid)]


def _keep_tagged_mistakes(state, quiz: typed.EitherQuiz):
    """Note each wrong answer to a capstone test-out's question about another concept as a mistake on that concept.
    quiz["tagged"] keeps those concepts' mistakes before and after, so that an amendment can undo this."""
    if quiz["kind"] in SHEET_KINDS:
        return
    own = quiz.get("concept")
    by_concept: Dict[str, List[Tuple[typed.Question, typed.Result]]] = {}
    for q, result in _pairs(quiz):
        tagged = q.get("concept_id")
        if tagged and tagged != own:
            by_concept.setdefault(tagged, []).append((q, result))
    if not by_concept:
        return
    kept = quiz.setdefault("tagged", {})
    for cid, pairs in by_concept.items():
        row = store.row(state, cid)
        before = row["mistakes"]
        row["mistakes"] = store.merge_mistakes(_mistakes(quiz, pairs), row["mistakes"])
        kept[cid] = {"before": before, "after": row["mistakes"]}
        store.set_row(state, cid, row)


def _take_back_tagged_mistakes(state, quiz: typed.QuizRecord):
    """Undo _keep_tagged_mistakes before an amendment grades again; mistakes noted since are kept."""
    for cid, part in (quiz.get("tagged") or {}).items():
        _restore_mistakes_of(state, quiz["quiz_id"], cid, part)


def _finish_onboarding(state, quiz: typed.EitherQuiz, credited):
    """A test-out passed before placement finishes onboarding. Placement counts as skipped and can still be taken."""
    onboarding = state.get("onboarding") or {}
    if onboarding.get("complete"):
        placed = onboarding.get("placement")
        if isinstance(placed, dict) and placed.get("by_testout") == quiz["quiz_id"]:
            # The same test-out, graded again by an amendment: add what this grading placed.
            placed["seeded"] = int(placed.get("seeded") or 0) + int((credited or {}).get("n") or 0)
        return
    state["onboarding"] = {"complete": True, "placement": {
        "date": quiz["date"], "correct": 0, "total": 0, "passed": [], "rung": 0,
        "seeded": int((credited or {}).get("n") or 0), "skipped": True,
        "by_testout": quiz["quiz_id"]}}


def _left_for_later(state, cur, quiz: typed.EitherQuiz):
    """What a passed capstone test-out does not credit, because it builds on a later subject, or None."""
    cid = quiz.get("concept")
    if not cid or cur.kind(cid) != "capstone":
        return None
    left = placement.subject_left_out(cur, cid, state)
    return left if left["ids"] else None


def _credit(state, cur, quiz: typed.EitherQuiz, seeds, quiz_day):
    """Count what a passed test-out places as unverified: {"n", "by_domain"}. For a capstone, place it here too: the
    whole subject and what it builds on, except topics whose own question was missed."""
    cid = quiz["concept"]
    if cur.kind(cid) == "capstone":
        got = placement.credit_subject(state, cur, cid, quiz_day, by=quiz["quiz_id"])
        quiz["subject_credit"] = cur.domain(cid)
        quiz.pop("left_for_later", None)        # from an earlier grading
        left = _left_for_later(state, cur, quiz)
        if left:
            quiz["left_for_later"] = left
    else:
        by_domain: Dict[str, int] = {}
        for sid in seeds:
            by_domain[cur.domain(sid)] = by_domain.get(cur.domain(sid), 0) + 1
        got = {"n": len(seeds), "by_domain": by_domain}
    if got["n"]:
        kept = quiz.setdefault("credited", {"n": 0, "by_domain": {}})
        kept["n"] += got["n"]
        for domain, n in got["by_domain"].items():
            kept["by_domain"][domain] = kept["by_domain"].get(domain, 0) + n
    return got


def _stand_behind(state, cur, quiz: typed.EitherQuiz):
    """Add a passed test-out to `seeded_also` of each concept it covers that an earlier test-out had placed.

    `seeded_by` and `seeded_also` together name every test-out that supports a placement, for _take_back_placements. A
    row that the placement check placed is left alone, since that is never taken back."""
    cid, quiz_id = quiz["concept"], quiz["quiz_id"]
    if cur.kind(cid) == "capstone":
        # An empty state gives everything the pass covers, begun or not.
        missed = placement.missed_in(state, {quiz_id})
        vouched = [aid for aid in placement.subject_credit_ids({}, cur, cid) if aid not in missed]
    else:
        vouched = [aid for aid in cur.ancestors(cid) if cur.domain(aid) == cur.domain(cid)]
    for aid in vouched:
        row = store.row(state, aid)
        also = list(row.get("seeded_also") or [])
        if (row["seeded"] and _by_a_testout(row.get("seeded_by")) and row["seeded_by"] != quiz_id
                and quiz_id not in also):
            row["seeded_also"] = also + [quiz_id]
            store.set_row(state, aid, row)


def _by_a_testout(seeded_by):
    return isinstance(seeded_by, str) and seeded_by.startswith("q-")


def _update_concept(state, cur, quiz: typed.EitherQuiz, cid, quiz_day):
    """Apply the quiz to one concept's row, with one schedule update. Returns the schedule's quality."""
    row = store.row(state, cid)
    # A second quiz on the concept the same day uses up today's retry.
    repeat = quiz["kind"] == "retry" or row.get("last_attempt") == quiz["date"]
    # Already complete before this quiz. If the row has no `completed_on`, the day is unknown and stays unset.
    done_before = row["attempts"] > 0 and _status(state, cur, cid, quiz_day) == "completed"
    mine = _pairs(quiz, cid)
    right = [result["verdict"] == "correct" for _q, result in mine]
    window = row["window"]
    for (q, result), correct in zip(mine, right):
        window = mastery.push_window(window, correct, _as_transfer(q, result))
    new_mastery = mastery.composite(window)
    if _passed_on(quiz, cid) and (session.one_pass_completes(row) or _strong_testout(quiz, right)):
        # A passed quiz never makes a complete concept incomplete.
        new_mastery = max(new_mastery, C.GATE)
    fields, quality = _schedule_update(row, quiz, right, quiz_day, new_mastery)
    row.update(fields)
    row["window"] = window
    row["mastery"] = new_mastery
    row["mistakes"] = store.merge_mistakes(_mistakes(quiz, _own(quiz, cid, mine)), row["mistakes"])
    entry = {"date": quiz["date"], "kind": quiz["kind"], "percent": _score(mine)["percent"],
             "quiz_id": quiz["quiz_id"]}
    if quiz["kind"] != "milestone":
        # The percent alone cannot tell: a mixed sheet's share may pass with one slip.
        entry["passed"] = _passed_on(quiz, cid)
    session.push_recent(row, entry)
    if quiz["kind"] == "check":
        # `recent` remembers only the last few quizzes.
        row["checked_on"] = quiz["date"]
    if repeat:
        row["retries"] = session.count_one_more(row.get("retries"), quiz["date"])
    row["quiz_ids"] = _with_quiz(row, quiz["quiz_id"])   # before last_quiz, which it may start from
    row["last_quiz"] = quiz["quiz_id"]
    store.set_row(state, cid, row)
    if (not row.get("completed_on") and not done_before
            and _status(state, cur, cid, quiz_day) == "completed"):
        row["completed_on"] = quiz["date"]
        store.set_row(state, cid, row)
    return quality


def _strong_testout(quiz: typed.EitherQuiz, right):
    """Whether this test-out has at most TESTOUT_SLIPS wrong. A pass then completes the concept, even if a missed
    transfer question leaves its mastery just under C.GATE."""
    return quiz["kind"] == "testout" and right.count(False) <= C.TESTOUT_SLIPS


def _schedule_update(row, quiz: typed.EitherQuiz, right, quiz_day, new_mastery):
    if quiz["kind"] == "milestone":
        return sm2.update_milestone(row, all(right), quiz_day, new_mastery)
    return sm2.update_etta2(row, sum(right), len(right), quiz.get("felt"),
                            quiz_day, new_mastery, share=quiz["kind"] == "mixed")


def _mistakes(quiz: typed.EitherQuiz, pairs: List[Tuple[typed.Question, typed.Result]]):
    """These wrong answers as stored mistakes. "source" is how a correction or a relabel finds one on the row."""
    wrong = [(q, result) for q, result in pairs if result["verdict"] != "correct"]
    # Answered before blank, a transfer miss first: store.merge_mistakes keeps the first example of a pattern.
    wrong.sort(key=lambda pair: (pair[1]["learner_answer"] == grading.BLANK, not _as_transfer(*pair)))
    return [_without_empty({
        "date": quiz["date"],
        "q": _clip(q["prompt"], C.MISTAKE_Q_MAX_CHARS),
        "a": _clip(result["learner_answer"], C.MISTAKE_ANSWER_MAX_CHARS),
        "correct": _clip(result["correct_answer"] or SEE_RUBRIC, C.MISTAKE_ANSWER_MAX_CHARS),
        "pattern": result["pattern"],
        "note": _clip(result["note"], C.MISTAKE_NOTE_MAX_CHARS),
        "transfer": _as_transfer(q, result),
        "source": {"quiz": quiz["quiz_id"], "q": q["id"]}}) for q, result in wrong]


def _count_milestone(state, quiz_day):
    record = state.get("milestones") if isinstance(state.get("milestones"), dict) else {}
    count = record.get("count")
    count = int(count) if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0
    state["milestones"] = {"last": quiz_day.isoformat(), "count": count + 1}


def _award_xp(state, cur, quiz: typed.EitherQuiz, cids, quiz_day, today, first):
    """Award this quiz's XP, once the rows are updated, and return the grants. Grading again repeats none: the state
    notes each one, except a milestone's, which needs `first`."""
    day = quiz_day.isoformat()
    kind = quiz["kind"]
    earned = []
    for cid in cids:
        if kind in QUIZ_XP_KINDS:
            earned.append(gamify.award_once_concept(state, cid, "q", C.QUIZ_XP, "quiz:" + cid, day))
        if kind in REVIEW_XP_KINDS:
            earned.append(gamify.award_review(state, cid, _part(quiz, cid)["before"],
                                              _passed_on(quiz, cid), day))
        if _status(state, cur, cid, today) == "completed":
            earned.append(gamify.award_once_concept(state, cid, "m", C.MASTERED_XP, "mastered:" + cid, day))
            earned.extend(gamify.check_completions(state, cur, cid, today))
    if kind == "milestone" and first:
        earned.append(gamify.award(state, C.MILESTONE_XP, "milestone", day))
    return [grant for grant in earned if grant]


# --- the reply -----------------------------------------------------------------------------

def _reply(home, state, cur, quiz: typed.QuizRecord, was, cids, counted, earned, credited, badges, today):
    now_status = {key: info["status"] for key, info in session.statuses(state, cur, today).items()}
    unlocked, relocked = _opened_and_closed(cur, was["statuses"], now_status, cids)
    outcomes = [_outcome(state, cur, quiz, was, cid, now_status, counted, today) for cid in cids]

    reply = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "concept": _concept_ref(quiz),
             "title": quiz["title"], "score": quiz["score"], "passed": quiz["passed"],
             "review": _brief_review(quiz)}
    bare = [q["id"] for q, result in _pairs(quiz)
            if result["verdict"] == "incorrect" and result["learner_answer"] != grading.BLANK
            and not result["pattern"] and not result["note"]]
    if bare:
        # Not refused: a refusal would invite an invented label.
        reply["undiagnosed"] = {"ids": bare, "next_step": UNDIAGNOSED_HINT}
    if quiz["kind"] in SHEET_KINDS:
        reply["concepts"] = outcomes
    elif outcomes:
        mine = outcomes[0]
        for key in ("mastery", "schedule", "gate", "outlook", "retry", "struggle", "missed_twice_today"):
            if key in mine:
                reply[key] = mine[key]
    if quiz["kind"] == "testout" and counted:
        reply["credited"] = credited
        if credited and credited["n"]:
            reply["seeded"] = credited["n"]
    if was.get("taken_back"):
        reply["taken_back"] = was["taken_back"]
    reply["xp"] = earned
    level = gamify.level(_xp_total(state))
    if level["level"] != was["level"]:
        reply["level"] = level
    reply["unlocked"] = [_ref(cur, cid) for cid in unlocked]
    if relocked:
        reply["relocked"] = [_ref(cur, cid) for cid in relocked]
    reply["projects_unlocked"] = projects.unlocked_by(was["projects"], state, cur, today, home)
    reply["badges"] = badges
    if quiz["kind"] == "milestone":
        info = session.milestone(state, cur, today)
        reply["milestone"] = {"count": (state.get("milestones") or {}).get("count"),
                              "next_on": info["next_on"]}
    reply["next_up"] = session.next_up(state, cur, today, exclude=cids)
    ahead = session.go_on(state, cur, today)
    if ahead and ahead["id"] != (reply["next_up"] or {}).get("id"):
        reply["go_on"] = ahead
    reply.update(today_minutes(state, today))
    if quiz["kind"] in SHEET_KINDS:
        text = _say_sheet(quiz, outcomes, today, reply.get("milestone"))
    else:
        text = _say(state, cur, quiz, outcomes[0], counted, credited, reply.get("relocked", []),
                    reply.get("next_up"), was, today)
    reply["say"] = text + _say_news(reply)
    return reply


def _opened_and_closed(cur, before, now_status, quizzed):
    """(concepts the quiz opened, concepts it locked again), in course order. A `quizzed` concept is never listed as
    opened."""
    unlocked = [cid for cid in cur.ids()
                if before.get(cid) == "locked" and now_status[cid] in ("available", "in_progress")
                and cid not in quizzed]
    relocked = [cid for cid in cur.ids()
                if before.get(cid) not in (None, "locked") and now_status[cid] == "locked"]
    return unlocked, relocked


def today_minutes(state, today):
    minutes = store.minutes_on(state, today.isoformat() if hasattr(today, "isoformat") else today)
    goal = int((state.get("settings") or {}).get("daily_goal_minutes") or C.GOAL_DEFAULT)
    return {"minutes_today": minutes, "goal_met": minutes >= goal}


def _outcome(state, cur, quiz: typed.QuizRecord, was, cid, now_status, counted, today):
    row = store.row(state, cid)
    pairs = _pairs(quiz, cid)
    status_before, status_after = was["statuses"].get(cid), now_status[cid]
    cleared = status_after == "completed"
    before_row = was["rows"][cid]
    out = {"id": cid, "title": cur.meta(cid)["title"], "score": _score(pairs),
           "passed": _passed_on(quiz, cid),
           "mastery": {"before": _shown(before_row["mastery"], status_before == "completed"),
                       "after": _shown(row["mastery"], cleared),
                       "status_before": status_before, "status_after": status_after}}
    if counted:
        out["mastery"]["why"] = _mastery_why(quiz, cid, before_row, row, status_before == "completed",
                                             cleared, pairs)
        # A review date already past (a quiz corrected days later) is given as today.
        out["schedule"] = {"quality": _part(quiz, cid).get("quality"), "interval_days": row["interval"],
                           "next_review": row["due"] and max(row["due"], today.isoformat())}
        if quiz["kind"] == "milestone":
            out["schedule"]["ease"] = row["ease"]
    gate = {"cleared": cleared,
            "newly": cleared and (status_before != "completed" or before_row["attempts"] == 0),
            "mastery": _shown(row["mastery"], cleared)}
    if not cleared:
        gate["why"] = _gate_why(row, counted, bool(was.get("taken_back")))
    out["gate"] = gate
    look = (mastery.outlook(row["window"], cleared, one_pass=session.one_pass_completes(row))
            if counted and not cleared else None)
    if look is not None:
        out["outlook"] = look
    out["retry"] = _retry(state, cur, cid, today, look)
    struggle = session.struggling(state, cur, cid)
    if struggle["flag"]:
        out["struggle"] = struggle
    if counted and session.missed_twice_today(row, today):
        out["missed_twice_today"] = True
    return out


def _retry(state, cur, cid, today, look):
    """The short retry the reply describes, with the mix of questions from mastery.outlook. "best" is the mastery a
    perfect retry gives."""
    out = {"available": session.retry_available(state, cur, cid, today),
           "n": C.QUIZ_KINDS["retry"][0], "n_transfer": 0, "needs_transfer": False, "can_complete": False}
    if look is not None:
        out.update({"n": look["retry"]["n"], "n_transfer": look["retry"]["n_transfer"],
                    "needs_transfer": look["retry"]["n_transfer"] >= 1,
                    "can_complete": look["retry"]["completes"], "best": look["retry"]["best"]})
    return out


def _mastery_why(quiz: typed.QuizRecord, cid, before_row, row, was_complete, cleared,
                 pairs: List[Tuple[typed.Question, typed.Result]]):
    added = len(pairs)
    added_right = sum(1 for _q, result in pairs if result["verdict"] == "correct")
    old = list((_part(quiz, cid).get("before") or before_row)["window"])[-C.WINDOW:]
    new = list(row["window"])[-C.WINDOW:]
    dropped = max(0, len(old) + added - len(new))
    before = mastery.percent_shown(before_row["mastery"], was_complete)
    after = mastery.percent_shown(row["mastery"], cleared)
    if quiz.get("amended"):
        return ("With the correction, this quiz counts %d answers (%d right), so mastery %s%s." % (
            added, added_right, _moved(before, after), _lowering_rise(quiz, cid, new, before, after)))
    if not old:
        source = "an estimate from placement" if before_row.get("seeded") else "not yet measured"
        return ("Mastery was %s; these are your first %d answers on it (%d right), so it is now %d%%."
                % (source, added, added_right, after))
    moved = _moved(before, after)
    if row["mastery"] > mastery.composite(new):
        reason, moved = "", moved + ", the least a complete topic keeps after a passed quiz"
    else:
        reason = _beyond_the_counts(old, new, before, after, before_row["mastery"] > mastery.composite(old))
    if dropped:
        left_right = sum(1 for answer in old[:dropped] if answer & mastery.CORRECT_BIT)
        return ("This quiz added %d answers (%d right) and %d older answers left your last %d (%d right)%s, "
                "so mastery %s." % (added, added_right, dropped, C.WINDOW, left_right, reason, moved))
    if after < before and any(_as_transfer(q, r) and r["verdict"] != "correct" for q, r in pairs):
        reason = ("; the missed question in a new setting counts again in the quarter of mastery "
                  "that is about new settings")
    return ("This quiz added %d answers (%d right). Nothing has dropped out of your last %d yet%s, "
            "so mastery %s." % (added, added_right, C.WINDOW, reason, moved))


def _beyond_the_counts(old, new, before, after, was_kept_up):
    """A clause to explain a mastery change that the plain share of right answers does not, or "" when not needed."""
    share_moved = mastery.share_right(new) - mastery.share_right(old)
    if before == after or len(old) < C.MIN_EVIDENCE_ROWS or share_moved * (after - before) > 0:
        return ""
    if was_kept_up and after < before:
        return "; the quizzes passed before this one had kept it at %d%%" % before
    return "; the quarter of mastery that is about new settings went %s" % ("up" if after > before else "down")


def _lowering_rise(quiz: typed.QuizRecord, cid, window, before, after):
    """A clause to explain why mastery rose although an answer was set aside or made ordinary, or "" when not needed:
    too few transfer answers are left to be scored on their own."""
    lowered = any(result.get("set_aside") or result.get("not_transfer")
                  for _q, result in _pairs(quiz, cid, every=True))
    left = sum(1 for answer in window if answer & mastery.TRANSFER_BIT)
    if after <= before or not lowered or left >= C.MIN_TRANSFER_ROWS:
        return ""
    if left == 0:
        return "; no answer in a new setting is left, so mastery follows the plain share of answers right"
    return ("; only %d answer%s in a new setting %s left, too few to score on %s own, so mastery follows "
            "the plain share of answers right" % (left, "" if left == 1 else "s", "is" if left == 1 else "are",
                                                  "its" if left == 1 else "their"))


def _moved(before, after):
    if after > before:
        return "rose from %d%% to %d%%" % (before, after)
    if after < before:
        return "fell from %d%% to %d%%" % (before, after)
    return "stayed at %d%%" % after


def _gate_why(row, counted, taken_back=False):
    if taken_back:
        return "With the correction the test-out is not a pass, so it is back where it was before the test-out."
    if not counted:
        return "The test-out was not passed, so nothing about it has changed."
    return "%s: mastery is %d%%, and %d%% completes the topic." % (
        _why_phrase(row), mastery.percent_shown(row["mastery"], False), _percent(C.GATE))


def _why_phrase(row):
    window = list(row["window"])[-C.WINDOW:]
    n = len(window)
    right = sum(1 for answer in window if answer & mastery.CORRECT_BIT)
    if n < C.MIN_EVIDENCE_ROWS:
        return ("There are %d answers on it so far, and it takes %d before it can count as complete"
                % (n, C.MIN_EVIDENCE_ROWS))
    transfer = [answer for answer in window if answer & mastery.TRANSFER_BIT]
    transfer_right = sum(1 for answer in transfer if answer & mastery.CORRECT_BIT)
    counts = "%d of your last %d answers on it were right" % (right, n)
    if n and len(transfer) >= C.MIN_TRANSFER_ROWS and transfer_right / len(transfer) < right / n:
        return ("%s, but questions that use the idea in a new setting count extra (%d of the last %d right)"
                % (counts, transfer_right, len(transfer)))
    if len(transfer) == 1:
        counts += ", and the one in a new setting was %s" % ("right" if transfer_right else "missed")
    elif transfer and transfer_right == len(transfer):
        counts += ", and all %d in a new setting" % len(transfer)
    elif transfer:
        counts += ", and %d of the %d in a new setting" % (transfer_right, len(transfer))
    return counts


def _score_said(score):
    said = "%d of %d right" % (score["correct"], score["total"])
    partial = [str(item["question"]) for item in score.get("partial_credit") or []
               if item["counted"] == "wrong"]
    if partial:
        said += " (partial credit on question%s %s)" % ("" if len(partial) == 1 else "s", _names(partial))
    return said


def _say(state, cur, quiz: typed.QuizRecord, outcome, counted, credited, relocked, next_item, was, today):
    title = quiz["title"]
    said = _score_said(quiz["score"])
    needed = _percent(C.PASS_FRACTION)
    if not counted and _testout_short(quiz):
        one = sum(1 for result in quiz["results"] if result.get("set_aside")) == 1
        said = ("%s, but a test-out needs %d answers that count and this one has %d with %s set aside, so"
                % (said, C.QUIZ_KINDS["testout"][1], quiz["score"]["total"], _set_aside_said(quiz, one)))
        if was.get("taken_back"):
            return _say_taken_back(said, title, None, was["taken_back"])
        # `quiz new` refuses by this same function, so the day given here holds.
        opens = session.testout_waits(state, cur, quiz["concept"], today)
        return ("%s it is not a pass. Nothing has changed: %s stays where it was in the course. A fresh "
                "test-out on it can be taken %s, with new questions."
                % (said, title, _when(opens, today) if opens else "right away"))
    if not counted and was.get("taken_back"):
        return _say_taken_back(said, title, needed, was["taken_back"])
    if not counted:
        text = ("%s - not enough to test out of %s (%d%% needed). Nothing has changed: it stays "
                "where it was in the course." % (said, title, needed))
        opens = session.testout_waits(state, cur, quiz["concept"], today)
        if opens:
            text += " Another test-out on it opens %s, with new questions." % _when(opens, today)
        return text
    back = _comes_back(title, outcome["schedule"]["next_review"], today)
    gate = outcome["gate"]
    if quiz["kind"] == "check":
        return _say_check(state, cur, quiz, outcome, said, relocked, next_item, was, today)
    if quiz.get("left_for_later") and quiz["passed"]:
        return _say_left_for_later(cur, quiz, said, credited) + _say_not_placed(state, cur, quiz, credited, today)
    later = _retry_offer(title, outcome["retry"], _when(outcome["schedule"]["next_review"], today))
    if not quiz["passed"]:
        completed_once = bool(store.row(state, quiz["concept"]).get("completed_on"))
        return _say_not_passed(title, said, needed, outcome, back, later, today, completed_once)
    if gate["cleared"]:
        again = " again" if gate["newly"] and was["rows"][quiz["concept"]].get("completed_on") else ""
        text = "%s - a pass, and %s %s complete%s. %s." % (
            said, title, "is now" if gate["newly"] else "stays", again, back)
    else:
        text = "%s - a pass, but %s is not complete yet. %s One more passed quiz completes it. %s" % (
            said, title, gate["why"], later)
    if credited and credited["n"]:
        if quiz.get("subject_credit"):
            text += " " + _credited_sentence(cur, credited)
        else:
            text += " %d earlier %s now marked as placed (not yet verified by a quiz)." % (
                credited["n"], "concept is" if credited["n"] == 1 else "concepts are")
    return text + _say_not_placed(state, cur, quiz, credited, today)


def _say_not_passed(title, said, needed, outcome, back, later, today, completed_once):
    """The text for a quiz under the passing score. Such a quiz can still complete the topic: 6 of 8 with both
    transfer questions right is 81%."""
    gate = outcome["gate"]
    text = "%s, under the %d%% passing score for one quiz." % (said, needed)
    if gate["cleared"] and gate["newly"]:
        text += " %s is now complete: its mastery is %d%%, and %d%% completes the topic." % (
            title, mastery.percent_shown(gate["mastery"], True), _percent(C.GATE))
    elif gate["cleared"]:
        text += " %s stays complete: its mastery is %d%%." % (
            title, mastery.percent_shown(gate["mastery"], True))
    elif completed_once:
        text += " %s is no longer complete: its mastery is %d%%. One passed quiz makes it complete again." % (
            title, mastery.percent_shown(gate["mastery"], False))
    else:
        text += " The topic completes when its mastery reaches %d%%; it is %d%% now." % (
            _percent(C.GATE), mastery.percent_shown(gate["mastery"], False))
    if outcome.get("missed_twice_today"):
        return text + " " + _two_misses_advice(title, _when(outcome["schedule"]["next_review"], today))
    return text + " " + (back + "." if gate["cleared"] else later)


def _say_taken_back(said, title, needed, taken_back):
    """The text for a passed test-out that a correction turned into a fail. `needed` is None when too few answers are
    left to count, and `said` already says so."""
    if needed is None:
        text = "%s with the correction it is no longer a pass. %s goes back to where it was before the " \
               "test-out" % (said, title)
    else:
        text = ("%s - not enough to test out of %s (%d%% needed), so with the correction it is no longer a "
                "pass. %s goes back to where it was before the test-out" % (said, title, needed, title))
    n, kept = taken_back["n"], taken_back["kept"]
    if n:
        text += ", and the %d %s it had marked as placed %s no longer placed" % (
            n, "concept" if n == 1 else "concepts", "is" if n == 1 else "are")
    text += "."
    if kept:
        text += " %d placed %s quizzed since %s own result." % (
            kept, "concept" if kept == 1 else "concepts", "keeps its" if kept == 1 else "keep their")
    backed = taken_back.get("backed") or 0
    if backed:
        text += " %d %s placed, because another test-out that was passed also covers %s." % (
            backed, "concept stays" if backed == 1 else "concepts stay", "it" if backed == 1 else "them")
    return text


def _set_aside_said(quiz: typed.QuizRecord, one):
    reasons = {result["set_aside"] for result in quiz["results"] if result.get("set_aside")}
    plural = "" if one else "s"
    if reasons == {"invalid"}:
        return "the question%s whose answer key was wrong" % plural
    if "invalid" in reasons:
        return "the questions that repeated an earlier one or had a wrong answer key"
    return "the repeated question%s" % plural


def _say_check(state, cur, quiz: typed.QuizRecord, outcome, said, relocked, next_item, was, today):
    title, cid = quiz["title"], quiz["concept"]
    who = _placed_by(cur, was["rows"][cid].get("seeded_by"), today)
    if outcome["gate"]["cleared"]:
        return "%s - %s holds up, so %s was right about it. %s." % (
            said, title, who, _comes_back(title, outcome["schedule"]["next_review"], today))
    row = store.row(state, cid)
    if session.check_short(row):
        short = C.MIN_EVIDENCE_ROWS - len(row["window"][-C.WINDOW:])
        text = ("%s - nothing here says %s was wrong about %s, but with %s set aside "
                "the check is %d answer%s short of the %d it takes to count it as complete. %s"
                % (said, who, title, _set_aside_said(quiz, short == 1), short, "" if short == 1 else "s",
                   C.MIN_EVIDENCE_ROWS,
                   _retry_offer(title, outcome["retry"], _when(outcome["schedule"]["next_review"], today))))
        if relocked:
            text += " Until then %s wait%s." % (_names([item["title"] for item in relocked]),
                                               "s" if len(relocked) == 1 else "")
        return text
    text = "%s - %s needs some work: %s counted it as known, but this check says otherwise." % (said, title, who)
    if relocked:
        builds = _names([item["title"] for item in relocked])
        one = len(relocked) == 1
        text += (" You'll want %s first, because %s %s on it, though you can go straight on if you'd rather."
                 % (title, builds, "builds" if one else "build"))
    else:
        text += " You'll want it solid before anything builds on it."
    if session.failed_check(row):
        text += " If we stop here, %s comes back as a lesson next time." % title
    else:       # its lesson was given before the check
        text += " If we stop here, %s comes back next time, re-taught before it is quizzed again." % title
    begun = [did for did in cur.dependents(cid)
             if store.row(state, did)["attempts"] == 0
             and (store.row(state, did).get("lesson_started") or store.row(state, did).get("lesson_done"))]
    if begun:
        return text + " Next time: a short lesson on %s first, then the quiz on %s you started." % (
            title, cur.meta(begun[0])["title"])
    if next_item and next_item.get("id") == cid:
        return text         # its lesson, said above
    return text + _next_sentence(next_item, today)


NEXT_PHRASES = {"new": "a lesson on %s", "continue": "back to the lesson on %s",
                "finish_lesson": "finishing the lesson on %s", "take_quiz": "the quiz on %s",
                "check": "a quick check of %s", "relearn": "a lesson on %s",
                "review": "a review of %s", "retry": "a short retry on %s",
                "testout": "the test-out on %s"}


def _next_sentence(item, today):
    if not item:
        return ""
    text = " Next: " + NEXT_PHRASES.get(item.get("kind"), "%s") % item["title"]
    if item.get("on") and clock.days_between(today, item["on"]):
        text += ", " + _when(item["on"], today)
    return text + "."


def _placed_by(cur, seeded_by, today):
    """Who counted a placed concept as known. A test-out is named from its quiz id."""
    if seeded_by == placement.BY_PLACEMENT:
        return "placement"
    match = re.match(r"^q-(\d{4})(\d{2})(\d{2})-\d{6}-(.+?)(-\d+)?$", str(seeded_by or ""))
    if match and cur.has(match.group(4)):
        day = "%s-%s-%s" % match.group(1, 2, 3)
        return "%s %s" % (curriculum.the(cur.meta(match.group(4))["title"] + " test-out"), _when(day, today))
    return "placement or a test-out"


def _credited_sentence(cur, credited):
    by_domain = sorted(((domain, n) for domain, n in (credited.get("by_domain") or {}).items() if n),
                       key=lambda pair: cur.domain_rank(pair[0]))
    text = "%d %s now marked as placed (not yet verified by a quiz)" % (
        credited["n"], "concept is" if credited["n"] == 1 else "concepts are")
    if len(by_domain) == 1:
        return text + ", all in %s." % _subject_name(cur, by_domain[0][0])
    if by_domain:
        return text + ": %s." % _names(["%d in %s" % (n, _subject_name(cur, domain)) for domain, n in by_domain])
    return text + "."


def _say_not_placed(state, cur, quiz: typed.QuizRecord, credited, today):
    """What a passed capstone test-out leaves to be taught, or ""."""
    missed = placement.missed_in(state, {quiz["quiz_id"]})
    partly = [domain for domain in sorted((credited or {}).get("by_domain") or {}, key=cur.domain_rank)
              if domain != cur.domain(quiz["concept"]) and session.subject_testout(state, cur, domain)
              and not all(cid in missed or session.held(state, cur, cid, today)
                          for cid in cur.domain_concepts(domain))]
    text = ""
    if partly:
        text = (" Only the part of %s that this rests on is placed; a subject's own test-out places the rest "
                "of it, whenever you like." % _names([_subject_name(cur, domain) for domain in partly]))
    left = [cid for cid in sorted(missed, key=cur.position) if placement.untouched(store.row(state, cid))]
    if left:
        text += " Answered wrong, so not placed: %s. %s in the usual order, or next if you ask." % (
            _names([cur.meta(cid)["title"] for cid in left]),
            "It comes up as a lesson" if len(left) == 1 else "They come up as lessons")
        # A topic that builds on an unlearned topic of another subject has no test-out open.
        if not any(session.testout_outside(state, cur, cid, today) for cid in left):
            text += " If a miss was only a slip, a short test-out on that topic settles it."
    known = [cid for cid in sorted(missed, key=cur.position) if store.row(state, cid)["seeded"]
             and not store.row(state, cid)["attempts"]]
    if known:
        text += " Answered wrong, though already counted as known: %s. Ask for a lesson or a short check on %s to " \
                "make sure." % (_names([cur.meta(cid)["title"] for cid in known]), "it" if len(known) == 1 else "each")
    return text


def _say_left_for_later(cur, quiz: typed.QuizRecord, said, credited):
    left = quiz["left_for_later"]
    text = "%s - a pass." % said
    if credited and credited["n"]:
        text += " " + _credited_sentence(cur, credited)
    later = [_subject_name(cur, domain) for domain in left["waits_for"]]
    titles = [title for cid, title in zip(left["ids"], left["titles"]) if cur.kind(cid) != "capstone"]
    text += (" %s %s for %s: %s, and the capstone itself, %s left for later and taught once %s "
             "is in place." % (_names(titles), "waits" if len(titles) == 1 else "wait", _names(later),
                               "it" if len(titles) == 1 else "they", "is" if len(titles) == 1 else "are",
                               _names(later)))
    return text


def _subject_name(cur, domain):
    for entry in cur.domains():
        if entry["domain"] == domain:
            return entry.get("display_name") or domain
    return domain


def _retry_offer(title, retry, when):
    review = "%s also comes back for a short review %s." % (title, when)
    if not retry["available"]:
        return "Another quiz now is fine if you'd like one, with fresh questions, and " + review
    k = retry["n_transfer"]
    focus = ""
    if k:
        focus = " (%s using the idea in a new setting)" % (
            "one of them" if k == 1 else "%s of them" % _word(k))
    if retry["can_complete"]:
        return ("A short %d-question retry%s is available now if you'd like another go: %d of %d on it would "
                "complete %s. %s" % (retry["n"], focus, retry["n"], retry["n"], title, review))
    text = ("A short %d-question retry%s is available now as practice, but even a perfect one cannot "
            "complete %s today" % (retry["n"], focus, title))
    if retry.get("best") is not None:
        text += ": it would bring mastery to about %d%%, so it would still need its next review" % (
            mastery.percent_shown(retry["best"], False))
    return text + ". " + review


def _word(n):
    return WORD_NUMBERS[n] if 0 <= n < len(WORD_NUMBERS) else str(n)


def _two_misses_advice(title, when):
    return ("That is two misses on %s today, and a third try right away rarely helps: it "
            "usually means it needs explaining a different way, not more tries. We could go "
            "through it again from a different angle, take a break, or switch to something else "
            "for a while and come back to it. Your choice: another quiz now is fine too, with "
            "fresh questions, and %s also comes back for a short review %s."
            % (title, title, when))


def _say_sheet(quiz: typed.QuizRecord, outcomes, today, milestone):
    said = _score_said(quiz["score"])
    if quiz["kind"] == "milestone":
        count = (milestone or {}).get("count")
        text = "%s on the milestone review%s." % (said, " (number %d)" % count if count else "")
    else:
        text = "%s on the mixed review." % said
    held = [item for item in outcomes if item["passed"] and not _no_longer_complete(item)]
    slipped = [item for item in outcomes if item not in held]
    slips = [item["title"] for item in held
             if quiz["kind"] == "mixed" and item["score"]["correct"] < item["score"]["total"]]
    slip_text = " (one slip on %s)" % _names(slips) if slips else ""
    # After a correction `outcomes` has only the topics graded again, so check the whole sheet here.
    if not slipped and all(_passed_on(quiz, cid) for cid in _touched(quiz)):
        return text + " Everything held up%s." % slip_text
    if held:
        text += " Held up: %s%s." % (_names([item["title"] for item in held]), slip_text)
    if slipped:
        text += " Needs another look: %s." % _names([_slipped_note(item, today) for item in slipped])
    return text


def _no_longer_complete(item):
    return item["mastery"]["status_before"] == "completed" and not item["gate"]["cleared"]


def _slipped_note(item, today):
    score, when = item["score"], _when(item["schedule"]["next_review"], today)
    if _no_longer_complete(item):
        return ("%s (%d of %d; no longer complete: mastery %d%%, under the %d%% it needs; back %s)"
                % (item["title"], score["correct"], score["total"],
                   mastery.percent_shown(item["gate"]["mastery"], False), _percent(C.GATE), when))
    return "%s (%d of %d, back %s)" % (item["title"], score["correct"], score["total"], when)


def _say_news(reply):
    text = ""
    if reply.get("unlocked"):
        text += " Unlocked: %s." % _names([item["title"] for item in reply["unlocked"]])
    if reply.get("relocked") and reply.get("taken_back"):
        text += " Locked again: %s." % _names([item["title"] for item in reply["relocked"]])
    elif reply.get("relocked") and reply["kind"] != "check":
        text += " Waiting again until this is solid: %s." % _names([item["title"] for item in reply["relocked"]])
    for grant in reply.get("xp") or []:
        reason = str(grant.get("reason") or "")
        placed, of = grant.get("placed"), grant.get("of")
        if (reason.startswith(("module:", "domain:")) and isinstance(placed, int) and isinstance(of, int)
                and placed * 2 > of):
            text += " %s bonus for %s: %d of its %d concepts are placed, not yet checked." % (
                "Module" if reason.startswith("module:") else "Subject", grant.get("title") or reason.split(":", 1)[1],
                placed, of)
    if reply.get("projects_unlocked"):
        opened = [item["title"] for item in reply["projects_unlocked"]]
        text += " New %s open: %s." % ("project" if len(opened) == 1 else "projects", _names(opened))
    if reply.get("level"):
        text += " Level %d: %s." % (reply["level"]["level"], reply["level"]["title"])
    if reply.get("badges"):
        earned = [badge["name"] for badge in reply["badges"]]
        text += " %s earned: %s." % ("Badge" if len(earned) == 1 else "Badges", _names(earned))
    return text


def _names(items):
    return session.names_of(items, session.NAMES_SAID_MAX)


def _when(day, today):
    """"today", "tomorrow", "yesterday" or "on Monday, January 11", in English whatever the computer's language."""
    date = clock.parse_date(day) if not hasattr(day, "isoformat") else day
    days = clock.days_between(today, date) if date is not None else None
    if days is None or days == 0:
        return "today"
    if days == 1:
        return "tomorrow"
    if days == -1:
        return "yesterday"
    text = "on %s, %s %d" % (WEEKDAYS[date.weekday()], MONTHS[date.month - 1], date.day)
    if abs(days) > DATE_WITH_YEAR_AFTER_DAYS:
        text += ", %d" % date.year
    return text


def _comes_back(title, due, today):
    return "%s comes back for review %s" % (title, _when(due, today))


# --- what the learner sees ---------------------------------------------------------------

def review(home, quiz_id, cur=None):
    """The learner-facing review of a recorded quiz. Refused (E_BAD_AMEND) while the record file is not the learner's
    result: the grading was never saved, or a saved correction has not reached the file."""
    quiz = store.load_quiz_record(home, quiz_id)
    _refuse_unrecorded(home, store.load(home), quiz_id)
    waiting = quizlog.owed(home, quiz)
    if waiting is not None:
        raise _owed_first(quiz, waiting)
    return _without_empty({"quiz_id": quiz["quiz_id"], "kind": quiz["kind"],
                           "concept": _concept_ref(quiz), "title": quiz.get("title"),
                           "concepts": _shares(quiz, cur) or quiz.get("concepts"), "date": quiz["date"],
                           "score": quiz["score"], "passed": quiz["passed"],
                           "review": quiz["review"]})


def _review(quiz: typed.EitherQuiz) -> List[typed.ReviewEntry]:
    """One entry per question. The key's answer appears only for a wrong objective answer."""
    entries = []
    for q, result in _pairs(quiz, every=True):
        wrong = result["verdict"] != "correct"
        entry = {"id": q["id"], "concept_id": q.get("concept_id"), "prompt": q["prompt"],
                 "figure": q.get("figure"),
                 "verdict": result["verdict"], "your_answer": result["learner_answer"],
                 "counted": _counted_note(result)}
        if wrong and q["type"] != "free_response":
            entry["correct_answer"] = result["correct_answer"]
        entry["feedback"] = result["feedback"]
        if wrong:
            entry["feedback"] = result["feedback"] or grading.explanation_feedback(q)
            entry["pattern"] = result["pattern"]
        entries.append(_without_empty(entry))
    return entries


def _brief_review(quiz: typed.QuizRecord) -> List[typed.ReviewEntry]:
    """The review as the record reply gives it: an answer the key marked right and no one judged is cut to its id and
    verdict."""
    short = {}
    for q, result in _pairs(quiz):
        if (result["verdict"] == "correct" and q["type"] != "free_response"
                and not result.get("overridden") and not result.get("feedback")
                and not result.get("not_transfer")):
            short[q["id"]] = _without_empty({"id": q["id"], "concept_id": q.get("concept_id"),
                                             "verdict": "correct"})
    return [short.get(entry["id"], entry) for entry in quiz["review"]]


def _save_files(home, cur, quiz: typed.QuizRecord):
    """Write the learner's report and then the quiz record, and return both paths. The record goes last because it
    marks a question as amended: whichever write fails, the same command sent again writes both."""
    report_path = store.quiz_record_path(quiz.get("quiz_id"))[:-len(".json")] + ".md"
    depth = report_path.count("/")
    report = store.write_text(home, report_path, _report(quiz, "../" * depth, cur))
    return store.save_quiz_record(home, quiz) + [report]


def _report(quiz: typed.QuizRecord, to_home="", cur=None) -> str:
    """The learner's copy of a recorded quiz, as markdown. `to_home` leads from its folder to the home, for links."""
    score = "**Score: %d of %d right (%d%%)**" % (quiz["score"]["correct"], quiz["score"]["total"],
                                                  quiz["score"]["percent"])
    if quiz["kind"] != "placement" and quiz["kind"] not in SHEET_KINDS:
        score += " - " + ("Pass" if quiz["passed"] else "Not a pass yet")
    title = "Quiz: " + quiz["title"] if quiz.get("concept") else quiz["title"]
    parts = ["# " + title,
             "%s \u00b7 %s quiz \u00b7 %s" % (quiz["date"], quiz["kind"], quiz["quiz_id"]),
             score]
    if quiz["kind"] in SHEET_KINDS:
        parts.append(SHEET_HAS_NO_PASS[quiz["kind"]])
        shares = _shares(quiz, cur)
        if shares:
            parts.append("\n".join(_share_line(share) for share in shares))
    if quiz["score"].get("partial_credit"):
        parts.append(_partial_credit_line(quiz["score"]["partial_credit"]))
    for number, (q, result) in enumerate(_pairs(quiz, every=True), start=1):
        parts.extend(_report_question(quiz, number, q, result, to_home))
    return "\n\n".join(parts) + "\n"


def _share_line(share):
    line = "- %s: %d of %d right" % (share.get("title") or share["id"], share["score"]["correct"],
                                     share["score"]["total"])
    if "passed" in share:
        line += " - " + ("passed" if share["passed"] else "not passed yet")
    return line


def _report_question(quiz: typed.QuizRecord, number, q: typed.Question, result: typed.Result, to_home):
    parts = []
    correct = result["verdict"] == "correct"
    invalid = result.get("set_aside") == "invalid"
    verdict = "Not counted" if invalid else "Correct" if correct else "Incorrect"
    heading = "## Question %d - %s" % (number, verdict)
    if result.get("set_aside"):
        heading += " (%s)" % grading.SET_ASIDE[result["set_aside"]]
    parts.append(heading)
    parts.append(q["prompt"])
    figure = q.get("figure")
    if isinstance(figure, dict) and figure.get("path"):
        parts.append("![Figure for question %d](%s%s)" % (number, to_home, figure["path"]))
        if figure.get("table"):
            parts.append(figure["table"])
    if q.get("options"):
        parts.append("\n".join("- %s) %s" % (option["id"], option["text"]) for option in q["options"]))
    parts.append("**Your answer:** " + result["learner_answer"])
    if not correct and not invalid and result["correct_answer"]:
        parts.append("**Correct answer:** " + result["correct_answer"])
    if invalid:
        parts.append(INVALID_LINE)
    elif correct and _key_was_wrong(quiz, q["id"]):
        parts.append(KEY_WAS_WRONG_LINE)
    elif q["explanation"]:
        parts.append("**Explanation:** " + q["explanation"])
    if result["feedback"]:
        parts.append("**Feedback:** " + result["feedback"])
    if result["pattern"]:
        watch = result["pattern"].replace("_", " ")
        if result["note"]:
            watch += " - " + result["note"]
        parts.append("**Pattern to watch:** " + watch)
    if result.get("not_transfer"):
        parts.append("**Note:** %s, not one in a new setting." % grading.NOT_TRANSFER_NOTE.capitalize())
    change = (quiz.get("amended") or {}).get(q["id"])
    if change and change["basis"] in LOWERING_BASES:
        parts.append("**Amended:** after a second look, %s." % AMEND_BASES[change["basis"]])
    elif change:
        parts.append("**Amended:** result raised after a second look (%s)." % AMEND_BASES[change["basis"]])
    relabel = (quiz.get("relabeled") or {}).get(q["id"])
    if relabel:
        parts.append("**Relabeled:** the mistake was first labeled %s; %s." % (
            (relabel["was"].get("pattern") or "without a pattern").replace("_", " "), relabel["reason"]))
    return parts


def _key_was_wrong(quiz: typed.QuizRecord, qid):
    change = (quiz.get("amended") or {}).get(qid)
    if change and change["basis"] == "key_error":
        return True
    return quizlog.override_basis(quiz, qid) == "key_error"


def _counted_note(result: typed.Result):
    if result.get("set_aside"):
        return grading.SET_ASIDE[result["set_aside"]]
    if result.get("not_transfer"):
        return grading.NOT_TRANSFER_NOTE
    return None


def _partial_credit_line(partial_credit):
    each = ["question %d earned %s of its credit (counted as %s)" % (
        item["question"], _credit_shown(item["score"]), item["counted"]) for item in partial_credit]
    return ("Partial credit: %s. A written answer counts as right from %s. Partial credit shows how much of "
            "its credit an answer earned; it does not change the count or the pass."
            % ("; ".join(each), _decimal(C.FREE_RESPONSE_PASS)))


def _decimal(value):
    """0.5 as "0.5", 0.75 as "0.75", 1.0 as "1"."""
    return ("%.2f" % value).rstrip("0").rstrip(".")


def _credit_shown(score):
    """A written answer's score to two decimal places, but never as a mark it did not reach: 0.699 is "just under
    0.7"."""
    shown = float(_decimal(score))
    for mark in (C.FREE_RESPONSE_PASS, 1):
        if score < mark <= shown:
            return "just under %s" % _decimal(mark)
    if score > 0 >= shown:
        return "just over 0"
    return _decimal(score)


def _as_sent(value, limit=80):
    """A value the tutor sent, as a refusal quotes it: JSON, cut to `limit` characters."""
    return _clip(json.dumps(value), limit)


def _score_named(score):
    """A score as a refusal names it: to two decimal places when that is the very number, else in full (0.699 as
    "0.70" would name the passing score)."""
    short = "%.2f" % score
    return short if float(short) == float(score) else repr(float(score))


# --- amend -------------------------------------------------------------------------------

def amend(home: str, state, cur, quiz_id, changes, now):
    """Correct a recorded quiz and work its effect out again, or relabel a mistake (_relabel).

    A correction raises a result, leaves an answer out of the count (repeat, invalid) or counts a question as an
    ordinary one (not_transfer). Only a concept's most recent quiz can be corrected, each question once."""
    quiz = store.load_quiz_record(home, quiz_id)
    _refuse_unrecorded(home, state, quiz_id)
    if quiz.get("kind") == "placement" or not _touched(quiz):
        raise EttaError("E_AMEND_TOO_LATE", "A placement check cannot be corrected or relabeled.",
                        "If the learner knows a concept placement did not credit, offer a test-out: "
                        "quiz new CONCEPT --kind testout. If placement credited a concept they do not "
                        "know, teach that concept and quiz it (lesson start CONCEPT, then quiz new CONCEPT "
                        "--kind standard): that quiz's result replaces the placement. Nothing was changed.")
    if not quizlog.has_log(quiz):
        raise _no_log(quiz_id)
    named = _by_question(changes, quiz["questions"], "changes")
    _refuse_unsaveable(named)
    relabels = [qid for qid, change in named.items()
                if isinstance(change, dict) and change.get("basis") == RELABEL]
    if relabels and len(relabels) != len(named):
        raise _bad_amend("A relabel changes no result, so it is sent on its own, not with a correction.")
    # A change saved without its files is finished first, by the same command sent again. Any other change waits.
    owed = quizlog.owed(home, quiz)
    if owed is not None:
        if not quizlog.same_command(quiz, owed, "relabeled" if relabels else "amended", named):
            raise _owed_first(quiz, owed)
        # Use the feedback, note and reason sent the first time, which the history holds.
        named = copy.deepcopy(owed["changes"])
    elif not store.replaying():
        # A change already accepted (owed, or replayed) skips these checks.
        _refuse_unread_change_keys(named)
        _refuse_unmeant_changes(quiz, named)
    if relabels:
        return _relabel(home, state, cur, quiz, named, now, owed)
    if owed is not None:
        earlier = store.state_before(home, owed["event"]["seq"])
        now = clock.parse_iso(owed["event"].get("at")) or now
        if earlier is None:
            # The history here does not reach back far enough, as on a working copy. The state already holds the
            # amendment, so the files are worked out from a copy of it that is thrown away.
            state = copy.deepcopy(state)
            _as_saved(quiz, owed["event"])
        else:
            state = earlier
    cids, untouched = _concepts_to_amend(state, cur, quiz, quiz_id, named, in_time=owed is not None)
    was_a_pass = quiz["kind"] == "testout" and bool(quiz.get("passed"))
    amended = _amend_results(quiz, named, now)
    _refuse_empty(quiz, "E_BAD_AMEND")
    _set_score(quiz)
    quizlog.add(quiz, quizlog.AMEND, named, clock.iso(now))
    today = clock.today(state.get("settings"), now)
    was = _snapshot(state, cur, quiz, today, cids)
    _take_back_tagged_mistakes(state, quiz)
    for cid in cids:
        if untouched:
            _restore_testout_sat(state, quiz, cid)
            _restore_mistakes(state, quiz, cid)
        else:
            _restore(state, quiz, cid)
            # _restore leaves `testouts` and `last_testout`, which still note a test-out first recorded as failed.
            _restore_testout_sat(state, quiz, cid)
    if was_a_pass and not quiz["passed"]:
        was["taken_back"] = _take_back_placements(state, quiz, cids)
    out = _grade_and_save(home, state, cur, quiz, was, "quiz_amend", now, cids, owed)
    out["amended"] = amended
    return out


def _no_log(quiz_id):
    return EttaError("E_AMEND_TOO_LATE",
                     "The record of %s does not hold the log of what was sent when it was recorded "
                     "(its file was changed or damaged), so the quiz cannot be corrected or "
                     "relabeled." % quiz_id,
                     "Explain the correction to the learner instead; the next quiz on the concept "
                     "records where they stand. Nothing was changed.")


def _refuse_unrecorded(home, state, quiz_id):
    """Refuse (E_BAD_AMEND) while this quiz still waits to be recorded: `quiz record` wrote its record file but could
    not save, so the history does not have that grading."""
    pending = _pending(home)
    if pending is not None and pending.get("quiz_id") == quiz_id and not _in_record(home, state, pending):
        raise EttaError("E_BAD_AMEND",
                        "The first grading of %s was not saved: the quiz is still waiting to be recorded, "
                        "so there is no result to show or correct yet." % quiz_id,
                        "Run quiz record again first (quiz submit with no file shows the judging lists "
                        "again). Then send this command again. Nothing was changed.")


def _refuse_unsaveable(changes):
    """Refuse (E_BAD_AMEND) a number that is not finite (1e999, NaN). The record file is written after the save and
    takes no such number, so the change would be saved and never written."""
    for qid, change in changes.items():
        try:
            json.dumps(change, allow_nan=False)
        except (TypeError, ValueError):
            raise EttaError("E_BAD_AMEND",
                            "The change to %s holds a number that cannot be saved: NaN, or one too large "
                            "to be a number (such as 1e999)." % qid,
                            "Write every number in the changes file as an ordinary number and send it "
                            "again. Nothing was changed.")


def _known_basis(basis):
    """Whether `basis`, which may be any JSON value, is one of AMEND_BASES."""
    return isinstance(basis, str) and basis in AMEND_BASES


def _refuse_unread_change_keys(changes):
    """Refuse (E_BAD_AMEND) changes that hold a key `quiz amend` does not read. A change with no known basis is left
    to the refusal that asks for one."""
    unread = []
    for qid, change in changes.items():
        if not isinstance(change, dict) or not _known_basis(change.get("basis")):
            continue
        for key in change:
            if key not in (RELABEL_KEYS if change["basis"] == RELABEL else CORRECTION_KEYS):
                meant = CHANGE_KEY_MEANT.get(key)
                unread.append('%s "%s"%s' % (qid, key, ' (write "%s")' % meant if meant else ""))
    if unread:
        raise EttaError("E_BAD_AMEND",
                        "These changes hold keys that are not read: %s." % ", ".join(unread),
                        "A correction holds only: %s. A relabel holds only: %s. Correct the names and "
                        "send the changes again. Nothing was changed."
                        % (", ".join(CORRECTION_KEYS), ", ".join(RELABEL_KEYS)))


def _refuse_unmeant_changes(quiz: typed.QuizRecord, changes) -> None:
    """Refuse (E_BAD_AMEND) a correction that _amend_results would apply as something other than it says. A question
    can be corrected only once, so what was meant could not be sent afterward."""
    kinds = {q["id"]: q["type"] for q in quiz["questions"]}
    results = {result["id"]: result for result in quiz["results"]}
    for qid, change in changes.items():
        if not isinstance(change, dict) or not _known_basis(change.get("basis")) or change["basis"] == RELABEL:
            continue
        feedback, score = change.get("feedback"), change.get("score")
        if feedback is not None and not isinstance(feedback, str):
            raise _bad_amend('%s: "feedback" takes only text, not %s.' % (qid, _as_sent(feedback)))
        result = results[qid]
        if change["basis"] in LOWERING_BASES:
            given, stands = [], result["verdict"]
            if change.get("verdict") not in (None, result["verdict"]):
                given.append('"verdict": %s' % _as_sent(change["verdict"], 40))
            if score is not None and not (grading.usable_score(score) and float(score) == result["score"]):
                given.append('"score": %s' % _as_sent(score, 40))
                stands += ", score %s" % _score_named(result["score"])
            if given:
                raise EttaError("E_BAD_AMEND",
                                "%s: basis %s changes neither the verdict nor the score, and the change gives "
                                "%s for an answer that stands as %s."
                                % (qid, change["basis"], " and ".join(given), stands),
                                "A question is corrected only once, so send the one change that is meant: a "
                                "correction that raises the result (basis key_error, equivalent_answer or "
                                'regrade) without this basis, or this basis with "verdict" and "score" left '
                                "out. Nothing was changed.")
        elif kinds[qid] != "free_response" and score is not None:
            if not grading.usable_score(score):
                raise _bad_amend('%s: "score" takes only a number from 0 to 1, not %s.'
                                 % (qid, _as_sent(score, 40)))
            said = _said(change)
            if len({verdict for _words, verdict in said}) > 1:
                raise EttaError("E_BAD_AMEND",
                                "%s: its change says two things: %s." % (qid, ", and ".join(
                                    words for words, _verdict in said)),
                                '%s is not a written answer, so only its "verdict" is read: leave "score" '
                                "out, or send no change for it if the answer is wrong. Nothing was changed."
                                % qid)


def _concepts_to_amend(state, cur, quiz: typed.QuizRecord, quiz_id, named, in_time=False):
    """(the concepts that a correction to the questions `named` grades again, _left_row_untouched). Raises
    E_AMEND_TOO_LATE when one has had a later quiz, unless `in_time`: the correction is already in the history."""
    if quiz["kind"] in SHEET_KINDS:
        concept_of = {q["id"]: q.get("concept_id") for q in quiz["questions"]}
        cids = [cid for cid in _touched(quiz) if any(concept_of[qid] == cid for qid in named)]
        late = [cid for cid in cids if store.row(state, cid).get("last_quiz") != quiz_id]
        if late and not in_time:
            raise EttaError("E_AMEND_TOO_LATE",
                            "%s %s been quizzed since %s, so %s part can no longer be amended."
                            % (_names(["%s (%s)" % (cur.meta(cid)["title"], cid) for cid in late]),
                               "has" if len(late) == 1 else "have", quiz_id,
                               "its" if len(late) == 1 else "their"),
                            "Explain the correction to the learner; the next quiz or review on the concept "
                            "records where they really stand.")
        return cids, False
    cids = _touched(quiz)
    row = store.row(state, cids[0])
    untouched = _left_row_untouched(quiz, quiz_id, row)
    if row.get("last_quiz") != quiz_id and not untouched and not in_time:
        raise EttaError("E_AMEND_TOO_LATE",
                        "%s is not the most recent quiz on its concept, so it can no longer be amended."
                        % quiz_id,
                        "Explain the correction to the learner; the next quiz or review on the concept "
                        "records where they really stand.")
    return cids, untouched


def _left_row_untouched(quiz: typed.QuizRecord, quiz_id, row):
    """Whether this is a test-out that did not count as a quiz on its concept (failed, or a capstone left for later)
    and is still the newest one on the row. It can be amended until the concept is quizzed."""
    return (quiz["kind"] == "testout" and row.get("attempts") == 0
            and (not quiz["passed"] or bool(quiz.get("left_for_later")))
            and row.get("last_testout") in (None, quiz_id))


def _as_saved(quiz: typed.QuizRecord, event):
    """Set the record's "after" copies to the rows as a saved correction left them, from its event's patch.

    Used when an owed correction is worked out from the current state (see `amend`), because _restore compares with
    "after" to tell what was noted since. "xp", "badges", "seeded" and "credited" cannot be worked out this way and
    stay as they were."""
    patch = event.get("patch") if isinstance(event.get("patch"), dict) else {}
    concepts = patch.get("concepts")
    rows = concepts if isinstance(concepts, dict) else {}
    for cid in _touched(quiz):
        part = _part(quiz, cid)
        if isinstance(rows.get(cid), dict) and isinstance(part.get("after"), dict):
            part["after"] = store.row({"concepts": rows}, cid)
    for cid, kept in (quiz.get("tagged") or {}).items():
        if isinstance(rows.get(cid), dict) and isinstance(kept, dict) and isinstance(kept.get("after"), list):
            kept["after"] = store.row({"concepts": rows}, cid)["mistakes"]


def records_behind(home):
    """The recorded quizzes whose record file is behind the history (quizlog.owed), oldest change first. One without
    a record file here is left out: a working copy holds only the records it needs."""
    behind = []
    for quiz_id, events in quizlog.logged_changes(home).items():
        try:
            quiz = store.load_quiz_record(home, quiz_id)
        except EttaError:
            continue
        owed = quizlog.owed_among(quiz, events)
        if owed is not None:
            behind.append({"quiz_id": quiz_id, "questions": owed["ids"],
                           "change": "relabel" if owed["key"] == "relabeled" else "correction",
                           "saved_at": owed["event"].get("at")})
    return sorted(behind, key=lambda item: str(item["saved_at"]))


def _owed_first(quiz: typed.QuizRecord, owed):
    """The refusal of any other change while a saved one still waits for its files."""
    payload = owed["event"]["payload"]
    if owed["key"] == "relabeled":
        labels = {item.get("id"): item.get("now") for item in payload.get("relabeled") or []
                  if isinstance(item, dict)}
        what = "; ".join("%s, relabeled as %s" % (qid, labels.get(qid)) for qid in owed["ids"])
        kind = "relabel"
    else:
        bases = payload.get("amended") or {}
        sent = owed.get("changes") or {}
        what = "; ".join("%s, basis %s%s" % (qid, (bases.get(qid) or {}).get("basis"), _score_sent(sent.get(qid)))
                         for qid in owed["ids"])
        what += "; the result became %s of %s, %s%%" % (payload.get("n_correct"), payload.get("total"),
                                                       payload.get("percent"))
        kind = "correction"
    return EttaError("E_BAD_AMEND",
                     "A %s to %s was saved at %s (%s), but the quiz's record file could not be written "
                     "then, so that file is behind the learner's record."
                     % (kind, quiz["quiz_id"], owed["event"].get("at"), what),
                     "Send that same %s again first, on its own and exactly as it was sent then: it "
                     "writes the quiz's record and report and saves nothing a second time. Then send "
                     "any other change. Nothing was changed." % kind)


def _score_sent(change: Optional[typed.Change]):
    """", score 0.75" for a saved correction that scored a written answer, else "". The score is named in full: only
    that very number is taken for the saved correction."""
    score = change.get("score") if isinstance(change, dict) else None
    if not grading.usable_score(score):
        return ""
    number = cast(float, score)
    short = _decimal(number)
    return ", score %s" % (short if float(short) == float(number) else repr(float(number)))


def _take_back_placements(state, quiz: typed.QuizRecord, cids):
    """Take back what a passed test-out did beyond its own concept's row, once a correction turns it into a fail.

    A concept that another passed test-out also covers stays placed, one quizzed since keeps its own result, and any
    other goes back to not placed. The row of the test-out's own concept then notes it as a failed test-out.

    Returns {"n": placements taken back, "kept": placed concepts quizzed since} and, when there are any, "backed":
    those that another passed test-out also covers."""
    quiz_id = quiz["quiz_id"]
    taken = kept = backed = 0
    for cid in list(state.get("concepts") or {}):
        row = store.row(state, cid)
        placed_it = bool(row["seeded"]) and row.get("seeded_by") == quiz_id
        also = list(row.get("seeded_also") or [])
        others = [other for other in also if other != quiz_id]
        if not placed_it and others == also:
            continue                            # this test-out has no part in the row
        if placed_it:
            if row["attempts"] > 0:
                kept += 1
            elif others:
                backed += 1
            else:
                taken += 1
                placement.unplace(row)
            row["seeded_by"] = others.pop(0) if others else None
        row["seeded_also"] = others or None     # store.set_row leaves out what is None
        store.set_row(state, cid, row)
    quiz.pop("seeded", None)
    quiz.pop("credited", None)
    quiz.pop("subject_credit", None)
    quiz.pop("left_for_later", None)
    quiz.pop("quality", None)
    placed = (state.get("onboarding") or {}).get("placement")
    if isinstance(placed, dict) and placed.get("by_testout") == quiz_id:
        placed["seeded"] = 0
    for cid in cids:
        row = store.row(state, cid)
        if row.get("last_quiz") == quiz_id:
            row["last_quiz"] = (_part(quiz, cid).get("before") or {}).get("last_quiz")
        _note_testout_sat(row, quiz)
        store.set_row(state, cid, row)
    out = {"n": taken, "kept": kept}
    if backed:
        out["backed"] = backed
    return out


def _amend_results(quiz: typed.QuizRecord, changes: Dict[str, typed.Change], now):
    """Apply the corrections to the stored results and return the ids changed. A result only moves up; the bases of
    LOWERING_BASES leave its verdict and score alone."""
    changes = _by_question(changes, quiz["questions"], "changes")
    if not changes:
        raise _bad_amend("There is nothing to amend: the changes file names no question.")
    qtype = {q["id"]: q["type"] for q in quiz["questions"]}
    by_id = {q["id"]: q for q in quiz["questions"]}
    results = {result["id"]: result for result in quiz["results"]}
    log = quiz.setdefault("amended", {})
    for qid, change in changes.items():
        change = change if isinstance(change, dict) else {}
        result = results[qid]
        if qid in log:
            raise EttaError("E_ALREADY_AMENDED", "%s of this quiz has already been amended once." % qid,
                            "A question can be amended once. Nothing was changed.")
        if not _known_basis(change.get("basis")) or change.get("basis") == RELABEL:
            raise _bad_amend("%s needs a basis: %s." % (qid, ", ".join(AMEND_BASES)))
        if change["basis"] in LOWERING_BASES:
            _lower_result(by_id[qid], result, change["basis"])
            log[qid] = {"basis": change["basis"], "at": clock.iso(now),
                        "was": {"verdict": result["verdict"], "score": result["score"]}}
            if isinstance(change.get("feedback"), str) and change["feedback"].strip():
                result["feedback"] = change["feedback"].strip()
            continue
        if result.get("learner_answer") == grading.BLANK:
            raise _bad_amend("%s was left blank; there is nothing to credit." % qid)
        free = qtype[qid] == "free_response"
        if free and change.get("score") is not None:
            new_score = _unit_score(qid, change["score"])
        elif change.get("verdict") == "correct":
            new_score = 1.0
        else:
            raise _bad_amend('%s: a result can only be amended to "verdict": "correct"%s.%s'
                             % (qid, ', or for a free response to a higher "score"' if free else "",
                                _INVALID_HINT if result["verdict"] == "correct" else ""))
        verdict = "correct" if new_score >= C.FREE_RESPONSE_PASS else "incorrect"
        if change.get("verdict") not in (None, verdict):
            raise _bad_amend('%s: a score of %s is %s (%.2f is needed), which contradicts "verdict": %s.'
                             % (qid, _score_named(new_score), verdict, C.FREE_RESPONSE_PASS,
                                _as_sent(change["verdict"], 40)))
        if not new_score > result["score"]:
            raise _bad_amend("%s: an amendment can only raise a result (it stands at %s, score %s)."
                             % (qid, result["verdict"], _score_named(result["score"])))
        log[qid] = {"basis": change["basis"], "at": clock.iso(now),
                    "was": {"verdict": result["verdict"], "score": result["score"]}}
        if verdict != result["verdict"]:
            # The old feedback explained a wrong answer. The record's log keeps it.
            result["feedback"] = None
        result.update({"verdict": verdict, "score": new_score, "overridden": True})
        if verdict == "correct":
            result["pattern"] = result["note"] = None
        if isinstance(change.get("feedback"), str) and change["feedback"].strip():
            result["feedback"] = change["feedback"].strip()
    return list(changes)


_INVALID_HINT = (' A credited answer is never marked wrong; when the question or its answer key was wrong, '
                 'basis "invalid" leaves it out, counting neither way.')


def _lower_result(q: typed.Question, result: typed.Result, basis):
    qid = q["id"]
    if basis in grading.SET_ASIDE:
        if basis == "repeat" and result["verdict"] != "correct":
            raise _bad_amend("%s was not answered right, so repeat cannot apply: it leaves a right answer out "
                             "of the count." % qid)
        if result.get("set_aside"):
            raise _bad_amend("%s is already left out." % qid)
        result["set_aside"] = basis
        result["pattern"] = result["note"] = None
    else:
        if not q["is_transfer"] or result.get("not_transfer"):
            raise _bad_amend("%s was not counted as a question in a new setting, so there is nothing to "
                             "correct." % qid)
        result["not_transfer"] = True


RELABEL_RIGHT = "right"
RELABEL_BLANK = "blank"
RELABEL_SAME = "same"


def relabel_blocked(quiz: Union[typed.QuizRecord, typed.PartialRecord], qid, pattern=None):
    """Why question `qid` has no mistake to relabel: RELABEL_RIGHT, RELABEL_BLANK or, with the new label `pattern`,
    RELABEL_SAME. None when it can be relabeled, or has no result."""
    results = quiz.get("results") if isinstance(quiz, dict) else None
    result = next((item for item in results or [] if isinstance(item, dict) and item.get("id") == qid), None)
    if result is None:
        return None
    if result.get("verdict") == "correct":
        return RELABEL_RIGHT
    if result.get("learner_answer") == grading.BLANK:
        return RELABEL_BLANK
    if pattern is not None and pattern == result.get("pattern"):
        return RELABEL_SAME
    return None


def _relabel(home, state, cur, quiz: typed.QuizRecord, changes: Dict[str, typed.Change], now, owed=None):
    """Change the error pattern of wrong answers on a recorded quiz, once per question. No verdict, score, mastery or
    schedule changes. With `owed` (quizlog.owed) only the quiz's files are written."""
    if owed is not None:
        now = clock.parse_iso(owed["event"].get("at")) or now
    by_id = {q["id"]: q for q in quiz["questions"]}
    results = {result["id"]: result for result in quiz["results"]}
    log = quiz.setdefault("relabeled", {})
    moves = []
    for qid, change in changes.items():
        result = results[qid]
        if qid in log:
            raise EttaError("E_ALREADY_AMENDED", "%s of this quiz has already been relabeled once." % qid,
                            "A mistake can be relabeled once. Nothing was changed.")
        blocked = relabel_blocked(quiz, qid)
        if blocked == RELABEL_RIGHT:
            raise _bad_amend("%s was answered right, so there is no mistake to relabel." % qid)
        if blocked == RELABEL_BLANK:
            raise _bad_amend("%s was left blank, so there is no mistake to relabel." % qid)
        pattern = grading.sanitize_pattern(change.get("error_pattern"))
        reason = " ".join(str(change.get("reason") or "").split())
        if not pattern or not reason:
            raise _bad_amend('%s: a relabel needs the new "error_pattern" and a "reason".' % qid)
        if relabel_blocked(quiz, qid, pattern) == RELABEL_SAME:
            raise _bad_amend("%s is already labeled %s." % (qid, pattern))
        note = " ".join(str(change.get("note") or "").split()) or None
        log[qid] = {"at": clock.iso(now), "was": {"pattern": result["pattern"], "note": result["note"]},
                    "reason": _clip(reason, C.MISTAKE_NOTE_MAX_CHARS)}
        old = dict(result)
        result.update({"pattern": pattern, "note": _clip(note, C.MISTAKE_NOTE_MAX_CHARS)})
        q = by_id[qid]
        moves.append((q.get("concept_id") or quiz.get("concept"), q, old, result))
    if owed is None:
        _move_relabeled(state, cur, quiz, moves)
    quiz["review"] = _review(quiz)
    quizlog.add(quiz, quizlog.RELABEL, changes, clock.iso(now))
    payload = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "concept": quiz.get("concept"),
               "relabeled": [{"id": qid, "was": log[qid]["was"]["pattern"], "now": results[qid]["pattern"],
                               "reason": log[qid]["reason"]} for qid in changes]}
    payload.update(quizlog.event_fields(quiz))
    if owed is not None:
        if not _same_relabel(payload, owed):
            raise _owed_first(quiz, owed)       # before any file is written
        written: List[str] = []                 # already saved the first time
        removed: List[str] = []
    else:
        saved = store.commit(home, state, "quiz_relabel", payload, now)
        written, removed = saved["dirty"], saved["removed"]
    dirty = _save_files(home, cur, quiz)
    out = {"quiz_id": quiz["quiz_id"], "relabeled": list(changes),
           "review": [entry for entry in quiz["review"] if entry["id"] in changes],
           "dirty": dirty + written, "removed": removed}
    if owed is not None:
        out["saved_earlier"] = owed["event"].get("at")
    return out


def _move_relabeled(state, cur, quiz: typed.QuizRecord, moves):
    """Apply each relabel to the mistakes kept on the concept's row. `moves` holds (concept id, question, the result
    as it was, the result as relabeled)."""
    for cid, q, old, new in moves:
        if cid and cur.has(cid):
            was, now_labeled = _mistakes(quiz, [(q, old)])[0], _mistakes(quiz, [(q, new)])[0]
            others = [mistake for mistake in _mistakes(quiz, [
                pair for pair in _pairs(quiz)
                if pair[0]["id"] != q["id"] and (pair[0].get("concept_id") or quiz.get("concept")) == cid])
                if store.mistake_key(mistake) == store.mistake_key(was)]
            row = store.row(state, cid)
            row["mistakes"] = _move_mistake(row["mistakes"], was, now_labeled, others)
            store.set_row(state, cid, row)


def _same_relabel(payload, owed):
    def labels(source):
        return sorted((item.get("id"), item.get("was"), item.get("now"))
                      for item in source.get("relabeled") or [] if isinstance(item, dict))
    return labels(payload) == labels(owed["event"]["payload"])


def _move_mistake(kept, old, new, others):
    """A row's kept mistakes with one answer moved from `old`'s pattern to `new`'s. Unchanged when no entry counts the
    answer any more (newer mistakes pushed it off the list). One of `others` may become the old entry's example."""
    moved = old["source"]
    kept = [dict(mistake) for mistake in kept]
    for index, mistake in enumerate(kept):
        sources = store.mistake_sources(mistake)
        if moved not in sources:
            continue
        rest = [source for source in sources if source != moved]
        if mistake.get("source") == moved:
            mistake = next((other for other in others if other["source"] in rest), mistake)
        left = _counting(mistake, rest, store.mistake_count(kept[index]) - len(sources))
        kept[index:index + 1] = [left] if left else []
        return store.merge_mistakes([new], kept)
    return kept


# The fields of a kept mistake that show one answer as its example. A mistake may have no example.
_EXAMPLE_FIELDS = ("q", "a", "correct", "note", "transfer")


def _without_example(mistake):
    return {key: value for key, value in mistake.items() if key not in _EXAMPLE_FIELDS}


def _unnamed(mistake):
    """How many times a kept mistake was seen without a quiz answer to name (in a project review)."""
    if mistake is None:
        return 0
    return max(0, store.mistake_count(mistake) - len(store.mistake_sources(mistake)))


def _counting(mistake, sources, unnamed):
    """A copy of a kept mistake that counts only the quiz answers `sources` and `unnamed` others (see _unnamed), or
    None when there are neither. It loses its example when it no longer counts the answer shown, unless it has no
    pattern and only its question identifies it."""
    unnamed = max(0, unnamed)
    if not sources and not unnamed:
        return None
    out = copy.deepcopy(mistake)
    shown = out.pop("source", None)
    out.pop("also", None)
    out.pop("count", None)
    also = [source for source in sources if source != shown]
    if shown in sources:
        out["source"] = shown
    elif (shown or not unnamed) and out.get("pattern"):
        out = _without_example(out)
    if also:
        out["also"] = also
    if len(sources) + unnamed > 1:
        out["count"] = len(sources) + unnamed
    return out


def _without_the_quiz(live, quiz_id, before, after):
    """A row's mistakes without those a quiz added: what was noted since the quiz, then what the row held before it.

    `live` is the row's list now. `before` and `after` are the quiz record's copies from before and after the quiz.
    - Noted since: what an entry of `live` counts that the same entry of `after` did not.
    - Held before: what an entry of `before` counts, except what was removed since (in `after`, not in `live`).
      An entry that the quiz's mistakes pushed off the full list comes back whole.
    Mistakes seen without a quiz answer (_unnamed) cannot be matched, so the same is done with their numbers."""
    def by_pattern(mistakes):
        return {store.mistake_key(mistake): mistake for mistake in mistakes if isinstance(mistake, dict)}

    def answers(mistake):
        return store.mistake_sources(mistake) if mistake is not None else []

    now, then, once = by_pattern(live), by_pattern(after), by_pattern(before)
    kept = {}                   # {store.mistake_key: (the quiz answers kept, how many others are kept)}
    since, earlier = [], []     # the keys kept, in order
    for mistake in live:
        if isinstance(mistake, dict):
            key = store.mistake_key(mistake)
            was = then.get(key)
            fresh = [source for source in answers(mistake)
                     if source.get("quiz") != quiz_id and source not in answers(was)]
            unnamed = max(0, _unnamed(mistake) - _unnamed(was))
            if fresh or unnamed:
                kept[key] = (fresh, unnamed)
                since.append(key)
    for mistake in before:
        if isinstance(mistake, dict):
            key = store.mistake_key(mistake)
            here, there = answers(now.get(key)), answers(then.get(key))
            # Keep an answer that is in both lists, or in neither (the quiz's mistakes pushed it off). One only in
            # `after` was removed since. One only in `live` came back since and is already kept.
            stayed = [source for source in answers(mistake) if (source in here) == (source in there)]
            gone = max(0, _unnamed(then.get(key)) - _unnamed(now.get(key)))
            unnamed = max(0, _unnamed(mistake) - gone)
            if stayed or unnamed:
                if key not in kept:
                    earlier.append(key)
                fresh, noted = kept.get(key, ([], 0))
                kept[key] = (fresh + stayed, noted + unnamed)
    out = []
    for key in since + earlier:
        sources, unnamed = kept[key]
        first, other = (now.get(key), once.get(key)) if key in since else (once.get(key), now.get(key))
        shown = other if _shows(other, sources, unnamed) and not _shows(first, sources, unnamed) else first
        out.append(_counting(shown, sources, unnamed))
    return store.merge_mistakes(out, [])        # cuts the list to its maximum length


def _shows(mistake, sources, unnamed):
    """Whether a kept mistake would still show an example once _counting cuts it to `sources` and `unnamed`."""
    if mistake is None or "q" not in mistake:
        return False
    return mistake["source"] in sources if mistake.get("source") else unnamed > 0


def _unit_score(qid, value):
    if not grading.usable_score(value):
        raise _bad_amend('%s: "score" must be a number from 0 to 1, the fraction of rubric points '
                         "earned." % qid)
    return float(value)


def _bad_amend(message):
    return EttaError("E_BAD_AMEND", message,
                     'Send {"q4": {"verdict": "correct", "basis": "key_error", "feedback": "..."}}; for a '
                     'free response add "score". Nothing was changed.')


# The fields of a row that _note_testout_sat writes.
TESTOUT_SAT_FIELDS = ("testouts", "quiz_ids", "last_testout", "short_testouts")


def _restore_testout_sat(state, quiz: typed.QuizRecord, cid):
    """Take a test-out off its concept's row when a correction leaves it too short to count, so that it adds nothing
    to the daily limit or the wait.

    Skipped when "before" already names it: in an old record "before" may be the row after the quiz."""
    before = _part(quiz, cid).get("before")
    row = store.row(state, cid)
    if (not _testout_short(quiz) or not isinstance(before, dict)
            or row.get("last_testout") != quiz["quiz_id"] or before.get("last_testout") == quiz["quiz_id"]):
        return
    for field in TESTOUT_SAT_FIELDS:
        row[field] = copy.deepcopy(before.get(field))
    store.set_row(state, cid, row)


def _restore_mistakes(state, quiz: typed.QuizRecord, cid):
    """Take back the mistakes a quiz added to a row it otherwise left alone.

    The resulting row becomes the record's "before", from which this grading and any later correction start. The
    TESTOUT_SAT_FIELDS of "before" stay as they were, for _restore_testout_sat."""
    part = _part(quiz, cid)
    if not isinstance(part.get("after"), dict) or not isinstance(part.get("before"), dict):
        return
    _restore_mistakes_of(state, quiz["quiz_id"], cid, {"before": part["before"]["mistakes"],
                                                       "after": part["after"]["mistakes"]})
    sat = {field: part["before"][field] for field in TESTOUT_SAT_FIELDS if part["before"].get(field) is not None}
    part["before"] = {name: value for name, value in store.row(state, cid).items()
                      if name not in TESTOUT_SAT_FIELDS}
    part["before"].update(sat)


def _restore_mistakes_of(state, quiz_id, cid, part):
    """Take a quiz's mistakes off a row, keeping those noted since. `part` holds the row's list "before" and "after"
    the quiz."""
    if not isinstance(part.get("before"), list) or not isinstance(part.get("after"), list):
        return
    row = store.row(state, cid)
    row["mistakes"] = _without_the_quiz(row["mistakes"], quiz_id, part["before"], part["after"])
    store.set_row(state, cid, row)


def _restore(state, quiz: typed.QuizRecord, cid):
    """Put a concept's row back as it stood before the quiz, except for lesson fields, XP award flags and dates, and
    mistakes noted since.

    The record's "before" gets the same mistakes, so that the next correction does not bring back ones relabeled or
    removed since. A placement that is gone (_placement_is_gone) is taken off both."""
    part = _part(quiz, cid)
    row = store.row(state, cid)
    mistakes = _without_the_quiz(row["mistakes"], quiz["quiz_id"],
                                 part["before"]["mistakes"], part["after"]["mistakes"])
    for field in SCHEDULE_FIELDS:
        row[field] = copy.deepcopy(part["before"][field])
    for field in TRACKING_FIELDS:
        row[field] = copy.deepcopy(part["before"].get(field))
    row["mistakes"] = mistakes
    part["before"]["mistakes"] = copy.deepcopy(mistakes)
    if _placement_is_gone(row, part["before"]):
        placement.unplace(row)
        placement.unplace(part["before"])
        # A stored copy of a row leaves out what is unset (store.row).
        part["before"] = {name: value for name, value in part["before"].items()
                          if value is not None or name in store.ROW_DEFAULTS}
    store.set_row(state, cid, row)


def _placement_is_gone(row, before):
    """Whether a row put back to `before` is placed only by a test-out that was since corrected to a fail.
    _take_back_placements removed that test-out's name from the row, but `before` still holds it."""
    return bool(row["seeded"] and row["attempts"] == 0 and not row.get("seeded_by")
                and _by_a_testout(before.get("seeded_by")))


# --- small helpers -----------------------------------------------------------------------

def _status(state, cur, cid, today):
    return session.status(state, cur, cid, today)["status"]


def _ref(cur, cid):
    return {"id": cid, "title": cur.meta(cid)["title"]}


def _xp_total(state):
    return (state.get("xp") or {}).get("total") or 0


def _shown(x, cleared):
    return mastery.shown(x, cleared)


def _percent(fraction):
    """A fraction as a whole percent, a half rounded up (0.8 is 80)."""
    return int(math.floor(fraction * 100 + 0.5))


def _clip(text, limit):
    if text is None or len(text) <= limit:
        return text
    return text[:limit - 1].rstrip() + ELLIPSIS


def _without_empty(item):
    """A copy of a dict without its None, "" and [] values (False and 0 are kept)."""
    return {key: value for key, value in item.items() if value not in (None, "", [])}


def _unique(paths):
    out = []
    for path in paths:
        if path not in out:
            out.append(path)
    return out
