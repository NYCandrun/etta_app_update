"""The quiz protocol: one quiz at a time, graded only once it is complete.

    [plan ->] new -> (the learner answers) -> submit -> (the tutor verifies and judges) -> record

plan     chooses the concepts of a sheet across several (kinds "mixed" and "milestone")
new      validates the quiz the tutor wrote, draws its figures, seals its answer key in
         pending/quiz.json and returns only what the learner may see
save     keeps the answers given so far, unchecked, when the learner stops partway
submit   takes the answers to the whole quiz and tells the tutor what the key says of them
record   merges in the tutor's judgments and saves everything the quiz changes
status   the quiz in progress       discard  drop it without penalty
review   a recorded quiz again      amend    correct a recorded result, or relabel a mistake

This module decides who may sit which quiz, what a result does to a concept's row, and what the
replies say. The verdict on one answer is grading's, the shape of a question quizschema's, the
numbers of mastery and of the review schedule are mastery's and sm2's, and the record's log is
quizlog's. The fields of the quiz record and of the history events are declared in typed.py.

What must always hold:

- Nothing from the answer key, and no verdict, reaches the learner before `record`: `new` and
  `status` return redacted questions ("public"), and the reply of `submit` is for the tutor alone.
- The state changes only through store.commit, and `record` and `amend` each save in one commit.
- Input is checked before anything is written. `new`, `save` and `submit` also call
  store.refuse_if_stale first, so that a save that would be refused (E_BUSY) leaves no file behind.
- `record` writes the quiz's files, then commits, then deletes the quiz in progress. A failure on
  the way leaves the quiz in progress to be recorded again.
- `amend` commits, then writes the files. When that write fails, the same command sent again finds
  its event in the history (quizlog.owed) and only writes the files, so nothing is graded or logged
  twice. Any other change to the quiz is refused until then.
- `record` and `amend` grade through one function, _grade_and_save. An amendment first puts the rows
  back as they stood before the quiz (the record's "before"), and grades as of the quiz's own day.
- XP and badges are never taken back. A placement stands while at least one passed test-out that
  granted it still stands (_take_back_placements).
- Every mistake a quiz puts on a row names that quiz and its question ("source"). Corrections and
  relabels find it by that name, never by comparing copies of the row.

Reading order: `plan` and `new`; the quiz in progress (`status`, `discard`, _open); `save` and
`submit`; `record`, _grade_and_save and _update_concept; the reply (_reply, _outcome, _say); the
learner's copy (`review`, _report); and last `amend` with _restore, _take_back_placements, _relabel.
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
# Bases that raise no result, so the "only raise" rule does not apply to them: a right answer
# left out of the count, and a question's transfer label corrected.
LOWERING_BASES = tuple(grading.SET_ASIDE) + ("not_transfer",)
RELABEL = "relabel"
# The report's lines in place of an explanation that was written with a wrong key.
KEY_WAS_WRONG_LINE = ("**Answer key:** the key for this question was wrong or unclear, so its explanation "
                      "is left out; your answer was counted as right.")
INVALID_LINE = ("**Answer key:** this question or its answer key was wrong, so its explanation is left out; "
                "the question counts neither for nor against you.")
SEE_RUBRIC = "(see rubric)"
# The keys a judgment of `quiz record` may hold (grading.apply_judgment reads these and no
# others), and what a name that is not one of them most likely meant.
JUDGMENT_KEYS = ("score", "verdict", "override", "basis", "feedback", "error_pattern", "note",
                 "set_aside", "not_transfer")
JUDGMENT_KEY_MEANT = {"pattern": "error_pattern", "misconception": "error_pattern", "notes": "note"}
# The same for a change of `quiz amend`: a correction (_amend_results) and a relabel (_relabel).
CORRECTION_KEYS = ("basis", "verdict", "score", "feedback")
RELABEL_KEYS = ("basis", "error_pattern", "note", "reason")
CHANGE_KEY_MEANT = dict(JUDGMENT_KEY_MEANT, override="verdict")
ELLIPSIS = "\u2026"
QUIZ_IDS_KEPT = C.QUIZ_IDS_KEPT
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
DATE_WITH_YEAR_AFTER_DAYS = 300   # a date further off than this also names its year
WORD_NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")

# Quizzes that are not about one concept.
TITLES = {"placement": "Placement check", "mixed": "Mixed review", "milestone": "Milestone review"}
SHEET_KINDS = ("mixed", "milestone")             # one sheet across several planned concepts
QUIZ_XP_KINDS = ("standard", "review", "retry", "testout")   # QUIZ_XP, once per concept
REVIEW_XP_KINDS = ("review", "mixed", "check")   # review XP when passed, once per concept per day
CAPSTONE_TESTOUT_MODULE_SHARE = C.CAPSTONE_TESTOUT_MODULE_SHARE

# What a quiz changes on a concept's row besides its mistakes and `last_quiz`. `amend` puts these
# back as they stood before the quiz and grades it again. A field that _update_concept writes and
# neither list names would keep the first grading's value through a correction.
SCHEDULE_FIELDS = shape.row_fields(shape.SCHEDULE)
# A stored row lacks each of these until something is first noted there.
TRACKING_FIELDS = shape.row_fields(shape.TRACKING)

INSTRUCTIONS = ("Do not reveal anything yet. Re-derive each to_verify item yourself; if the key is "
                "wrong or the learner's answer is equivalent, override it. Score each to_judge item. "
                "Diagnose the misconception behind every wrong answer. Then call quiz record.")
SHEET_HAS_NO_PASS = {"mixed": "A mixed review has no pass of its own: each topic is judged on its own questions.",
                     "milestone": "A milestone review has no passing score."}
# On a to_verify item whose multiple-choice answer named no option (grading.names_no_option).
NO_OPTION_NOTE = ("This answer names no option, so the key marked it wrong as typed. Decide which option the "
                  "learner meant; if it is the right one, override with basis equivalent_answer.")
# On a to_judge item whose answer writes back an expression the prompt shows.
RESTATES_NOTE = ("This answer equals the key in value, and the prompt shows the same expression. It is "
                 "incorrect only if the question asked for that expression to be worked out or rewritten: a "
                 "slope of 3/4 read off y = (3/4)x + 2 is correct.")
REPEATS_NOTE = ("This answer repeats an expression the prompt shows, and the checker could not tell whether it "
                "equals the key.")
# On a to_judge item whose answer is a decimal within the checker's tolerance of an exact key.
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
    """Choose the concepts of a mixed or milestone sheet, keep them as the plan `new` checks the
    sheet against, and return them with how many questions to write."""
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
    """The sheet plan `quiz plan` stored and no quiz has used yet, or None."""
    raw = store.read_pending(home) or {}
    kept = raw.get("plan") if not raw.get("sealed") else None
    if isinstance(kept, dict) and kept.get("kind") in SHEET_KINDS and kept.get("concepts"):
        return kept
    return None


def _plan_summary(kept):
    return {"kind": kept["kind"], "date": kept.get("date"), "concepts": list(kept["concepts"])}


def _mixed_concepts(state, cur, today):
    """The concepts of today's mixed sheet: those today's plan offers, or else the plain reviews due.

    The tutor may have offered the sheet from a plan with another time budget (`session
    --minutes`), which can hold reviews the plan built here leaves out. Every such sheet is a
    leading part of session.plain_due, so falling back on that list never refuses an offered sheet."""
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
    """At most MILESTONE_MAX_CONCEPTS completed concepts: the longest unseen one of every
    subject touched, then the longest unseen overall; in course order."""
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
    # "source" and "also" name quiz answers, for a correction to find the mistake by.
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
    """The concepts `plan` chose for today's sheet of this kind."""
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
    """Start a quiz: check the tutor's questions, draw their figures, seal the key, and return the
    learner's view.

    `concept` is a concept id (None for kinds placement, mixed and milestone); `raw` is the parsed
    quiz file. With `accept_warnings` false, a quiz that draws a warning is not sealed
    (E_QUIZ_WARNINGS), so that the tutor reads the warning while the file can still be corrected.
    An expired or damaged quiz in progress is replaced; a live one is refused (E_QUIZ_PENDING)."""
    if kind not in C.QUIZ_KINDS:
        raise EttaError("E_BAD_KIND", "Unknown quiz kind %s." % _as_sent(kind),
                        "Use one of: %s." % ", ".join(C.QUIZ_KINDS))
    today = clock.today(state.get("settings"), now)
    old = _live_or_expired(home, now)
    # A quiz being replayed was already sat and recorded, perhaps by an engine that did not
    # refuse a question asked twice in one quiz: there the repeat is only a warning.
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
    unread = _refuse_stale(home, state, planned or ([concept] if concept else []), digest, title,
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
    # A command whose save would be refused (E_BUSY) stops before it writes any file.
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
    """What the learner is told about answering, built from the question types and the
    quiz_style setting only: never from a prompt, an option or the key, so it cannot give
    an answer away."""
    forms = ", ".join(text for qtype, text in ANSWER_FORMS if qtype in types)
    if quiz_style == "one":
        start = "Answer one question per reply, in order"
    else:
        start = "Answer all of them in one reply, numbered to match the questions"
    return ("%s: %s. Work on paper is welcome, and a photo of it is fine. If you're unsure of one, "
            "give it your best try and say so: one left blank counts as wrong." % (start, forms))


def _coverage_warnings(state, cur, capstone, questions: List[typed.Question]):
    """Warnings for a capstone's test-out that cannot be seen to be a fair test of its subject:
    questions that name no concept, or named concepts in fewer than CAPSTONE_TESTOUT_MODULE_SHARE
    of the modules the questions could reach. A full spread is never demanded: a subject may have
    more modules than the test-out has questions."""
    warnings = []
    domain = cur.domain(capstone)
    untagged = [q["id"] for q in questions if not q.get("concept_id")]
    if untagged:
        warnings.append('%s %s no "concept_id": give each test-out question the concept it tests, so that '
                        "a miss is kept as a mistake on that concept and the spread across the subject "
                        "can be checked" % (_names(untagged), "names" if len(untagged) == 1 else "name"))
    left = set(placement.subject_left_out(cur, capstone, state)["ids"])
    # The modules a question can be about: not one that holds only the capstone, or only
    # concepts a pass does not credit.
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
    """For a test-out on a subject's capstone, the concepts its questions may name with
    "concept_id" (a concept of the subject, or one a pass would place); else None."""
    if kind != "testout" or not concept or cur.kind(concept) != "capstone":
        return None
    return set(cur.domain_concepts(cur.domain(concept))) | set(placement.subject_credit_ids(state, cur, concept))


def _refuse_unless_allowed(state, cur, concept, kind, today):
    """Raise unless this learner may sit this kind of quiz on the concept. Returns its title."""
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
        # The same rule as the plan's and the promise in a failed test-out's reply. The wait
        # grows with each one not passed, so that a subject cannot be guessed at daily.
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
    # A lock keeps a learner from STARTING a concept; one already quizzed is never locked.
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
    # There is no daily limit on quizzes, on purpose: every quiz needs fresh questions
    # (_refuse_stale), and a second one on the same day never pushes the review out
    # (sm2.update_etta2). Test-outs have a limit because a guessed pass would credit whole
    # stretches of the curriculum.
    return title


def _refuse_stale(home, state, concepts, digest, title, questions=(), today=None):
    """Refuse (E_STALE_QUIZ) questions whose answers the learner has already been shown in the
    review of an earlier quiz: the whole set, or any one of them.

    Earlier quizzes are those the concepts' rows remember (_row_quiz_ids) and, for the questions
    they asked about these concepts, every quiz recorded on the learner's local `today` and the
    placement check. A question matches an earlier one word for word, or with the same numbers or
    options and the same answer under other wording.

    A sitting being replayed from another device is not compared with quizzes filed under another
    concept or none: it may have been recorded before that was refused.

    Returns the ids of the quizzes a row names whose record is not in the folder (a working copy
    holds only some of them): the questions were not compared with those."""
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
            # The message says what matched, not that the question was copied: another problem
            # with the same numbers and the same answer is matched too.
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
    """The quizzes these concepts' rows remember, as (quiz id, True) pairs; True says the quiz is
    known to be about the concept. An id may be listed twice, and may be None. A row has no
    `quiz_ids` until a quiz that counts is recorded on it, and `short_testouts` only once a
    test-out too short to count was sat."""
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
    """The record of each quiz in `ids`, a list of (quiz id, known) pairs, that is about one of the
    `wanted` concepts, once each. A quiz not `known` to be about one is read to find out.

    With `by_question`, a quiz filed under another concept, or under none, that asked questions
    about a wanted concept is given too, cut down to those questions and without its hash. The id
    of a lost record that a row names is added to `unread`."""
    seen = set()
    for quiz_id, known in ids:
        if not isinstance(quiz_id, str) or not quiz_id or quiz_id in seen:
            continue
        old = _recorded(home, quiz_id)
        if not known and not (wanted & ({old.get("concept")} | set(old.get("concepts") or []))):
            asked = [q for q in old.get("questions") or []
                     if isinstance(q, dict) and q.get("concept_id") in wanted] if by_question else []
            if not asked:
                continue        # another concept's quiz
            old = dict(old, questions=asked, hash=None)
        seen.add(quiz_id)
        if old:
            yield old
        elif known:
            unread.append(quiz_id)


def _placement_quiz_ids(home, state):
    """The ids of the learner's placement check, when one was taken. Its questions are filed under
    no concept, so no row remembers it."""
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
    """phase_of(concept_id) for quizschema's warnings; a question without a concept_id
    belongs to the quiz's own concept."""
    phases = {entry["domain"]: entry.get("phase") for entry in cur.domains()}

    def phase_of(cid):
        cid = cid or concept
        return phases.get(cur.domain(cid)) if cur.has(cid) else None
    return phase_of


def _draw_figures(home, questions: List[typed.Question], quiz_id):
    """Draw each question's chart to charts/<quiz_id>-<qid>.svg; the question gains
    "figure": {"path", "table"}. Returns the files written."""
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
    """The stored record of a quiz, or {} when there is none."""
    try:
        return store.load_quiz_record(home, quiz_id)
    except EttaError:
        return {}


# --- the pending quiz ------------------------------------------------------------------

def status(home, state, now):
    """The quiz in progress, in the learner-safe form: no key, no verdicts."""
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
        # The result was saved and the copy in progress was not removed after it (the command was cut
        # short there, the folder refused the deletion, or a synced folder brought an older copy back).
        out["already_recorded"] = True
        out["next_step"] = LEFTOVER_HINT % pending["quiz_id"]
    elif answers is not None:
        out["next_step"] = RESUME_HINT
    return out


def _saved_answers(pending: Union[typed.PendingQuiz, typed.DamagedQuiz]):
    """The answers `save` kept for a quiz not yet submitted ({question id: text})."""
    saved = pending.get("saved_answers")
    return dict(saved) if isinstance(saved, dict) else {}


def discard(home, state, now):
    """Drop the quiz in progress, and its figures. Nothing about any concept changes.

    Refused once the learner's answers are in (E_ANSWERS_IN): the tutor has seen the result, so
    it is recorded, whatever it shows. A leftover copy of a recorded quiz, and a pending file too
    damaged to read, can always be discarded."""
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
    """True when this quiz is already in the learner's record (what is left is a stray copy)."""
    if not _recorded(home, pending["quiz_id"]):
        return False
    if pending.get("kind") == "placement":
        return placement.placed(state)
    concepts = list(pending.get("concepts") or []) + ([pending["concept"]] if pending.get("concept") else [])
    return (any(store.row(state, cid).get("last_quiz") == pending["quiz_id"] for cid in concepts)
            or (pending["quiz_id"], True) in _row_quiz_ids(state, concepts))


def _damaged(home):
    """True when the pending file cannot be read, or holds a quiz (it has a sealed key) without a
    part that `status` and the commands after it take for granted. This engine writes no such
    file; reading on would end in an internal error. A stored plan is not a quiz and not damaged."""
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
    """The quiz in progress, for a command that needs one: E_PENDING_CORRUPT, E_NO_PENDING_QUIZ
    or E_QUIZ_EXPIRED when there is none to use."""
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
    """What a new quiz or plan says of the expired quiz it replaces when that one held saved
    answers (they are dropped ungraded, and the learner should hear it), else None."""
    count = len(_saved_answers(old))
    if not count:
        return None
    return ("the quiz started on %s (%s) expired with %d saved answer%s, which %s never graded: tell the "
            "learner before presenting this one"
            % (old.get("date"), old.get("title"), count, "" if count == 1 else "s", "was" if count == 1 else "were"))


DAMAGED_WARNING = ("the quiz in progress could not be read (its file was damaged) and was replaced; "
                   "its questions and any answers are lost, so tell the learner")
# The stand-in for a damaged pending file that a new quiz or plan replaces (_live_or_expired).
DAMAGED_OLD: typed.DamagedQuiz = {"quiz_id": None, "kind": None, "concept": None, "damaged": True}


def _log_dropped(home: str, state, pending, event_type, now):
    """Log a quiz that will not be recorded (discarded, or expired and replaced) and delete its
    figures; its file is deleted too unless something new is about to replace it.

    The figures of a quiz that has a record are never deleted: the record and the learner's
    report name the same files, and what is dropped then is only a leftover copy."""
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
    """True once a quiz still waiting for answers is PENDING_QUIZ_TTL_HOURS old, counted from
    `quiz new` (saving answers does not extend it).

    A quiz whose answers are in never expires: they were all given in one sitting, so the
    measurement is fair whenever it is graded."""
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
    """Hours from the ISO time `stamp` to `now`; None when `stamp` cannot be read."""
    then = clock.parse_iso(stamp)
    return None if then is None else (now - then).total_seconds() / 3600.0


def _concept_ref(quiz):
    if not quiz.get("concept"):
        return None
    return {"id": quiz["concept"], "title": quiz["title"]}


# --- save --------------------------------------------------------------------------------

def save(home, state, answers, now):
    """Keep the answers the learner has given so far, when they stop partway through a quiz.

    Nothing is checked against the key: the answers wait in the quiz in progress for `submit`.
    A new answer replaces the one saved for that question; an empty answer saves nothing. Saving
    does not extend PENDING_QUIZ_TTL_HOURS. Refused once the answers are submitted (E_ANSWERS_IN)."""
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
    """Take the learner's answers to the whole quiz and check them against the key.

    Answers kept by `save` come first, and an answer in the file replaces a saved one
    question by question. The reply is for the tutor only. Submitting again replaces the
    answers."""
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


def judging(home, state, now):
    """The tutor's lists for the submitted answers again (nothing is changed): what `quiz submit`
    with no file returns."""
    pending = _submitted(home, now)
    questions = store.unseal(pending["sealed"])
    return _judging_lists(pending, questions, _checked_now(pending, questions))


def _checked_now(pending: typed.PendingQuiz,
                 questions: List[typed.Question]) -> Dict[str, Optional[typed.KeyedResult]]:
    """The key's verdict on every submitted answer, worked out now.

    `submit` seals its verdicts into the quiz in progress, which can wait there for any length of
    time, and the engine's checker may be corrected meanwhile. So the answers are checked again,
    and the sealed verdicts only tell which answers were credited then (_credited_then)."""
    return {q["id"]: grading.grade_objective(q, _given(pending)[q["id"]]) for q in questions}


def _as_first_credited(checked: Dict[str, Optional[typed.KeyedResult]],
                       key_credited) -> Dict[str, Optional[typed.KeyedResult]]:
    """`checked` (_checked_now) with the answers named in `key_credited` credited.

    For a replay, which records a quiz again: the key credited these answers when the quiz was
    first recorded, and the checker has been made stricter since. The learner was given that
    result, and no tutor is there to be asked for a verdict, so the sitting keeps its score."""
    out = dict(checked)
    for qid in key_credited:
        keyed = out.get(qid)
        if keyed is not None and keyed["verdict"] != "correct" and keyed["learner_answer"] != grading.BLANK:
            out[qid] = grading.credited(keyed)
    return out


def _given(pending: typed.PendingQuiz) -> Dict[str, str]:
    """The answers of a quiz in progress that has been submitted (they are None until then)."""
    return cast(Dict[str, str], pending["answers"])


def _credited_then(pending: typed.PendingQuiz):
    """Ids of the answers the checker credited when they were submitted."""
    sealed = store.unseal(pending["objective"])
    return [qid for qid, keyed in sealed.items() if isinstance(keyed, dict) and keyed.get("verdict") == "correct"]


def _answers_given(obj):
    """What an answers file holds: the object under "answers", or the file itself in its bare form
    {"q1": ..., "q2": ...}.

    Refused (E_BAD_FILE): an "answers" that is not an object, and anything beside "answers", which
    would be dropped without a word. A replay sends what an engine already took, so it is read
    without these refusals."""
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
    """{question id: answer text} for every question, the file laid over the answers saved
    earlier (`saved`). E_INCOMPLETE when one is missing and `blank_rest` is not set."""
    given = dict(saved or {})
    given.update(_by_question(_answers_given(obj), questions, "answers"))
    missing = [q["id"] for q in questions if q["id"] not in given]
    if missing and not blank_rest:
        raise EttaError("E_INCOMPLETE", "No answer for: %s." % ", ".join(missing),
                        "Ask the learner once for the missing answers. If they want to leave them, "
                        "submit again with --blank-rest (a blank counts as wrong).")
    return {q["id"]: _answer_text(q["id"], given.get(q["id"])) for q in questions}


def _answer_text(qid, value):
    """One answer as the text that is kept. A number is written as an accepted answer is
    (quizschema.number_text): never in e-notation, which the checker does not read."""
    if value is None:
        return ""
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise EttaError("E_BAD_ANSWERS", "The answer to %s must be text or a number." % qid,
                        'Write each answer as a string, for example {"%s": "x = 4"}.' % qid)
    text = value.strip() if isinstance(value, str) else quizschema.number_text(value)
    if len(text) > C.ANSWER_MAX_CHARS:
        # Refused, never cut: a cut answer loses its conclusion, and the tutor would judge
        # (and the record would keep) something the learner did not write.
        raise EttaError("E_BAD_ANSWERS",
                        "The answer to %s is %d characters long; an answer holds at most %d."
                        % (qid, len(text), C.ANSWER_MAX_CHARS),
                        "Nothing was saved. Send the learner's work and final answer for %s again "
                        "without what does not count toward it (the question copied out, crossed-out "
                        "attempts), keeping every step and the conclusion as they wrote them." % qid)
    return text


def _by_question(mapping, questions: Union[List[typed.Question], List[typed.PublicQuestion]], what):
    """`mapping` re-keyed by canonical question id ("Q3" and "3" both mean "q3"). Refused: an
    unknown question, and one named twice."""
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
        # Keeping the last one would drop an answer or a judgment without a word.
        raise EttaError("E_BAD_FILE",
                        "The %s name a question more than once: %s." % (what, ", ".join(twice)),
                        "Give each question one entry, keyed q1 to q%d, and run the command again. "
                        "Nothing was changed." % len(questions))
    return out


def _judging_lists(pending: typed.PendingQuiz, questions: List[typed.Question],
                   objective: Dict[str, Optional[typed.KeyedResult]]):
    """Sort the submitted answers into what the tutor must do with each."""
    auto_correct, blank, to_verify, to_judge = [], [], [], []
    for q in questions:
        qid = q["id"]
        keyed = objective[qid]
        answer = _given(pending)[qid]
        if not answer:
            blank.append(qid)                    # wrong, and nothing to verify or diagnose
        elif keyed is None or keyed["verdict"] == "uncertain":
            item: Dict[str, object] = {"id": qid, "type": q["type"], "concept_id": q.get("concept_id"),
                                       "prompt": q["prompt"], "learner_answer": answer}
            if keyed is None:
                item["rubric"] = q["rubric"]
            else:
                item["accepted"] = q["blanks"]
                item["tolerance"] = q.get("tolerance")
                # A wrong answer the quiz lists, recognized even in a form the checker cannot read.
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
    """Grade the submitted quiz for good and save everything it changes, in one commit."""
    pending = _submitted(home, now)
    # Judgments being replayed were accepted when they were first sent, perhaps by an engine
    # that did not refuse what it does not read: they are taken as they were then.
    fresh = not store.replaying()
    if fresh:
        _refuse_two_forms(judgments)
    # Only a replay names these, beside the judgments (_as_first_credited).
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
        # After _results: a free response whose judgment is a bare number is first asked for
        # its score (E_MISSING_JUDGMENT).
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
            # A failed test-out, and a pass on a capstone left for later, are on the row only as
            # its `last_testout`.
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
    # Last, and only once the result is safely saved. A folder that will not let the copy in
    # progress be deleted does not undo the save: the reply is still the recorded result, with
    # a warning.
    out["removed"] = _unique(out.get("removed", []))
    try:
        out["removed"] = _unique(out["removed"] + store.clear_pending(home))
    except EttaError as exc:
        out["warnings"] = list(out.get("warnings") or []) + [LEFTOVER_WARNING % exc.message]
    return out


def _refuse_two_forms(obj):
    """Refuse (E_BAD_JUDGMENT) a judgments file in neither of its two forms (_judgments): its
    judgments, or what stands beside them, would be dropped without a word."""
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
        from_file = obj.pop("felt", None)     # always taken out: it is not a question id
        felt = felt or from_file
        if "judgments" in obj:
            obj = obj["judgments"] or {}
    if felt not in FELT:
        raise EttaError("E_BAD_FELT", "felt must be \"hard\" or \"ok\", not %s." % _as_sent(felt),
                        "Leave it out unless the learner struggled.")
    return obj, felt


def _refuse_unread_keys(judged):
    """Refuse (E_BAD_JUDGMENT) judgments that hold a key grading does not read: "pattern" for
    "error_pattern" would leave a wrong answer in the record with no diagnosis, without a word."""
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
    """Refuse (E_BAD_JUDGMENT) a judgment that is not a JSON object: it would be read as no
    judgment at all. None is no judgment, and is left alone."""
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
    """Refuse (E_BAD_JUDGMENT) a judgment that grading would read as something other than it says,
    so that the tutor's correction would be lost without a word:

    - a value grading does not read (_refuse_unread_values);
    - two verdicts in one judgment ("verdict", "override" and what a "score" counts as);
    - a "score" that says otherwise than the result, on an answer that is not scored;
    - a "basis" with no "override" where the key gave a verdict. Beside "set_aside" it is let
      through: that judgment did what it says.

    `keyed` is what the key says of each answer and `results` the final results. The checks are
    here and not in grading.apply_judgment because quizlog.first_judgments runs that again on the
    judgments a record keeps, and one an older engine took must still give its first result."""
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
            continue        # a written answer, or one the tutor decides: the judgment decided it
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
    """Refuse (E_BAD_JUDGMENT) a judgment's value that grading does not read. A key that is not
    there, or holds null, says nothing."""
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
    """What a judgment, or a change of `quiz amend`, says the answer is: [(its words as they
    were sent, "correct" or "incorrect")], from "verdict", "override" and "score"."""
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
    """One final result per question, in question order: the key's verdict with the tutor's
    judgment merged in. E_MISSING_JUDGMENT names every question that cannot be settled yet."""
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
    """Why an answer the checker now marks wrong cannot be recorded yet, or None.

    An answer credited when it was submitted was in `auto_correct`, so when the checker, corrected
    since, marks it wrong, the tutor has neither verified nor diagnosed it. A judgment that names
    its error pattern, or overrides it, shows that the tutor now has."""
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
    """Refuse a quiz (or a sheet's share) whose every question was set aside, and any "set_aside"
    or "not_transfer" on a placement check: it has no earlier quiz to repeat and no transfer to
    judge, and its credit is provisional."""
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
    """Set the quiz's "score" and "passed" from the results that count (_pairs)."""
    quiz["score"] = _score(_pairs(quiz))
    quiz["passed"] = sm2.is_pass(quiz["score"]["correct"], quiz["score"]["total"])
    if _testout_short(quiz):
        quiz["passed"] = False


def _testout_short(quiz: typed.EitherQuiz) -> bool:
    """A test-out left with fewer counted answers than the fewest a test-out may ask (questions
    set aside): too little evidence for a pass, however many were right, and not a sitting that
    counts against the daily limit."""
    return quiz["kind"] == "testout" and len(_pairs(quiz)) < C.QUIZ_KINDS["testout"][1]


def _score(pairs: List[Tuple[typed.Question, typed.Result]]) -> typed.Score:
    """The score over these (question, result) pairs. Partial credit on written answers is listed,
    never added in: the percent is answers counted right out of the total, as the pass is."""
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
    """A placement quiz seeds the learner's starting point; it is not a quiz on any one concept."""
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
    """The quiz as the whole record it now is: a statement for the type checker. Nothing is checked
    or copied. The caller has just set the last field a typed.QuizBeingGraded may lack."""
    return cast(typed.QuizRecord, quiz)


def _touched(quiz: typed.EitherQuiz):
    """The concepts a quiz changes: its concept, or a sheet's planned concepts."""
    if quiz["kind"] in SHEET_KINDS:
        return list(quiz.get("concepts") or [])
    return [quiz["concept"]] if quiz.get("concept") else []


def _part(quiz: typed.EitherQuiz, cid):
    """Where the record keeps one concept's "before"/"after" rows and schedule "quality":
    the record itself for a quiz on one concept, quiz["per_concept"][cid] on a sheet."""
    if quiz["kind"] in SHEET_KINDS:
        return quiz.setdefault("per_concept", {}).setdefault(cid, {})
    return quiz


def _pairs(quiz: typed.EitherQuiz, cid=None, every=False) -> List[Tuple[typed.Question, typed.Result]]:
    """(question, result) pairs in question order; with `cid`, only that concept's on a sheet.

    A question set aside (it repeated an earlier one, or its answer key was wrong) counts neither
    for nor against the learner, so it is left out. `every` keeps it, for the review and the
    report."""
    by_id = {q["id"]: q for q in quiz["questions"]}
    pairs = [(by_id[result["id"]], result) for result in quiz["results"]
             if every or not result.get("set_aside")]
    if cid is not None and quiz["kind"] in SHEET_KINDS:
        pairs = [(q, result) for q, result in pairs if q.get("concept_id") == cid]
    return pairs


def _as_transfer(q: typed.Question, result: typed.Result):
    return bool(q["is_transfer"]) and not result.get("not_transfer")


def _passed_on(quiz: typed.EitherQuiz, cid):
    """Did the learner pass this concept's part of the quiz? Every account of a quiz's outcome asks
    here. On a sheet the quiz's own "passed" decides nothing, and the concept's share is judged: a
    mixed sheet's by sm2's rule for a share (one slip in three or more questions passes), a
    milestone's by the passing score."""
    if quiz["kind"] not in SHEET_KINDS:
        return quiz["passed"]
    score = _score(_pairs(quiz, cid))
    return sm2.is_pass(score["correct"], score["total"], share=quiz["kind"] == "mixed")


def _shares(quiz: typed.QuizRecord, cur=None):
    """Each concept's share of a mixed or milestone sheet: [{"id", "title", "score", "passed"}], []
    for a quiz on one concept. A milestone's share has no "passed": two questions are not a pass
    or a fail."""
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
    """How things stand before this command changes them: what the reply compares against, and
    ("seeds") the prerequisites a passed test-out will vouch for."""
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
    """Fold a graded quiz into the learner's state, save it all in one commit, build the reply.

    The rows of `cids` must stand as they did before the quiz; `was` is the _snapshot the reply is
    compared against.

    `owed`: this amendment is already in the history, and only the quiz's files were never
    written (quizlog.owed). `state` is then the state before that amendment, or a copy to be thrown
    away (see `amend`). Nothing is saved: the files are written and the reply worked out again."""
    today = clock.today(state.get("settings"), now)
    quiz_day = clock.parse_date(quiz["date"])
    kind = quiz["kind"]
    first = event_type == "quiz_record"

    earned, credited = [], None
    asked = requestlist.unquizzed(state, cur) if first else []    # before any row changes
    counted = quiz["passed"] or kind != "testout"   # a failed test-out leaves the concept as it was
    _keep_tagged_mistakes(state, quiz)              # before the credit, which leaves these topics out
    left = _left_for_later(state, cur, quiz) if counted and kind == "testout" else None
    if counted:
        # A passed test-out places the prerequisites never started. One that another test-out had
        # already placed is not among the seeds; _stand_behind notes this test-out on it.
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
        _note_failed_testout(state, cur, quiz, cids, quiz_day)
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
        # The learner's requests (`next`) that this quiz has met leave the list in this same save.
        requestlist.drop_met(state, cur, asked, taken=quiz.get("concept") if kind == "testout" else None)

    # For a record the files go first: if the commit below fails, the pending quiz is
    # still there to be recorded again, and until it is, `amend` leaves the stray quiz
    # record alone (_refuse_unrecorded).
    # An amend is the other way round: the record file is what says a question was
    # amended, so it is written only once the commit has succeeded. When that write
    # fails, the repeated amend only writes the files (`owed`).
    dirty = _save_files(home, cur, quiz) if first else []
    payload = _graded_payload(quiz, cids, first)
    if not first:
        payload.update(quizlog.event_fields(quiz))
    if owed is not None:
        if not quizlog.same_amendment(payload, owed):
            raise _owed_first(quiz, owed)       # before any file is written
        written: List[str] = []                 # saved then, and not to be saved twice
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
    """Fold a counted quiz into the row of each concept in `cids`. `left` is what a passed
    capstone test-out leaves for later (_left_for_later), or None."""
    for cid in cids:
        if left and cid in left["ids"]:
            # Not credited, not quizzed. The sitting itself is still kept, for the daily limit and
            # the fresh-questions check.
            row = store.row(state, cid)
            _note_testout_sat(row, quiz)
            store.set_row(state, cid, row)
            continue
        _part(quiz, cid)["quality"] = _update_concept(state, cur, quiz, cid, quiz_day)


def _graded_payload(quiz: typed.QuizRecord, cids, first) -> typed.GradedPayload:
    """The payload of a quiz_record, testout_failed or quiz_amend event (typed.GradedPayload).
    `first` is False for an amendment, whose payload also names every question amended so far."""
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


def _note_failed_testout(state, cur, quiz: typed.EitherQuiz, cids, quiz_day):
    """A failed test-out changes nothing about where the concept stands, but its mistakes are kept
    on the row and the sitting is noted. On a capstone's test-out the mistakes go to the concepts
    the questions name (_keep_tagged_mistakes), and the rest stay in the quiz record."""
    for cid in cids:
        row = store.row(state, cid)
        _note_testout_sat(row, quiz)
        if cur.kind(cid) != "capstone":
            row["mistakes"] = store.merge_mistakes(_mistakes(quiz, _own(quiz, cid)), row["mistakes"])
        store.set_row(state, cid, row)


def _note_testout_sat(row, quiz: typed.EitherQuiz):
    """Keep a test-out that did not become a quiz on the concept's row (a failed one, or a pass on
    a capstone left for later), counted once however often it is called for one quiz.

    A test-out too short to count (_testout_short) goes in `short_testouts` and not in `quiz_ids`
    or `testouts`, from which session.testout_waits works out the daily limit and the growing
    wait: a fresh one can follow at once, and its questions are still not asked again
    (_row_quiz_ids)."""
    if _testout_short(quiz):
        row["last_testout"] = quiz["quiz_id"]
        row["short_testouts"] = _newest_first(quiz["quiz_id"], row.get("short_testouts"))
        return
    if row.get("last_testout") != quiz["quiz_id"]:
        row["testouts"] = session.count_one_more(row.get("testouts"), quiz["date"])
    # last_testout first: a list that starts from it must not take in, and so count, a short one.
    row["last_testout"] = quiz["quiz_id"]
    row["quiz_ids"] = _with_quiz(row, quiz["quiz_id"])


def _with_quiz(row, quiz_id):
    """The row's `quiz_ids` with this quiz put first. A row that has no list yet starts it from its
    last quiz and last test-out."""
    earlier = row.get("quiz_ids")
    if not isinstance(earlier, list):
        earlier = [row.get("last_quiz"), row.get("last_testout")]
    return _newest_first(quiz_id, earlier)


def _newest_first(quiz_id, earlier):
    """`quiz_id` put first on a list of quiz ids, once, and the list cut to QUIZ_IDS_KEPT."""
    earlier = earlier if isinstance(earlier, list) else []
    ids = [quiz_id] + [qid for qid in earlier if isinstance(qid, str) and qid and qid != quiz_id]
    return ids[:QUIZ_IDS_KEPT]


def _own(quiz: typed.EitherQuiz, cid, pairs: Optional[List[Tuple[typed.Question, typed.Result]]] = None):
    """The pairs of a quiz that are about `cid` itself: on a capstone's test-out, a question that
    names another concept (its concept_id) is that concept's."""
    pairs = _pairs(quiz, cid) if pairs is None else pairs
    return [(q, result) for q, result in pairs if q.get("concept_id") in (None, cid)]


def _keep_tagged_mistakes(state, quiz: typed.EitherQuiz):
    """On a capstone's test-out, keep each wrong answer to a question that names another concept as
    a mistake on that concept, pass or fail. quiz["tagged"] keeps those concepts' mistakes before
    and after, so an amendment can take them back."""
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
    """Undo _keep_tagged_mistakes before an amended quiz is graded again; mistakes noted on
    those concepts since are kept."""
    for cid, part in (quiz.get("tagged") or {}).items():
        _restore_mistakes_of(state, quiz["quiz_id"], cid, part)


def _finish_onboarding(state, quiz: typed.EitherQuiz, credited):
    """A test-out passed before placement places the learner as a placement would, so it finishes
    onboarding. Placement counts as skipped, and can still be taken later to add more."""
    onboarding = state.get("onboarding") or {}
    if onboarding.get("complete"):
        placed = onboarding.get("placement")
        if isinstance(placed, dict) and placed.get("by_testout") == quiz["quiz_id"]:
            # This same test-out, graded again by an amendment: count what this grading placed
            # (nothing, unless an earlier amendment had taken its placements back).
            placed["seeded"] = int(placed.get("seeded") or 0) + int((credited or {}).get("n") or 0)
        return
    state["onboarding"] = {"complete": True, "placement": {
        "date": quiz["date"], "correct": 0, "total": 0, "passed": [], "rung": 0,
        "seeded": int((credited or {}).get("n") or 0), "skipped": True,
        "by_testout": quiz["quiz_id"]}}


def _left_for_later(state, cur, quiz: typed.EitherQuiz):
    """For a test-out on a subject's capstone: what the pass does not credit because it rests
    on a later subject (placement.subject_left_out), or None."""
    cid = quiz.get("concept")
    if not cid or cur.kind(cid) != "capstone":
        return None
    left = placement.subject_left_out(cur, cid, state)
    return left if left["ids"] else None


def _credit(state, cur, quiz: typed.EitherQuiz, seeds, quiz_day):
    """What a passed test-out placed as unverified: {"n", "by_domain"}. On a subject's
    capstone, the whole subject and what it builds on (placement.credit_subject), but no topic whose own
    question went wrong."""
    cid = quiz["concept"]
    if cur.kind(cid) == "capstone":
        got = placement.credit_subject(state, cur, cid, quiz_day, by=quiz["quiz_id"])
        quiz["subject_credit"] = cur.domain(cid)
        quiz.pop("left_for_later", None)        # an earlier grading's: what it waited for may be held by now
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
    """Note a passed test-out on the concepts it vouches for that an earlier test-out had already
    placed: the row's `seeded_also` gains this quiz's id.

    `seeded_by` and `seeded_also` together name every passed test-out a placement rests on, which
    lets a correction take one of them back soundly (_take_back_placements). A row the placement
    check placed is left alone: a placement check is never taken back."""
    cid, quiz_id = quiz["concept"], quiz["quiz_id"]
    if cur.kind(cid) == "capstone":
        # With an empty state: everything the pass vouches for, begun or not.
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
    """Fold the quiz into one concept's row, with one schedule update however many answers it holds.
    Returns the schedule's quality."""
    row = store.row(state, cid)
    # A second quiz on this concept the same day (or any retry) uses up the retry offered today.
    repeat = quiz["kind"] == "retry" or row.get("last_attempt") == quiz["date"]
    # Completed by an earlier quiz, on a row without `completed_on`: the day is not known, so
    # none is made up.
    done_before = row["attempts"] > 0 and _status(state, cur, cid, quiz_day) == "completed"
    mine = _pairs(quiz, cid)
    right = [result["verdict"] == "correct" for _q, result in mine]
    window = row["window"]
    for (q, result), correct in zip(mine, right):
        window = mastery.push_window(window, correct, _as_transfer(q, result))
    new_mastery = mastery.composite(window)
    if _passed_on(quiz, cid) and (session.one_pass_completes(row) or _strong_testout(quiz, right)):
        # So only a quiz that was not passed takes a completed concept away, and the next pass gives it back.
        new_mastery = max(new_mastery, C.GATE)
    fields, quality = _schedule_update(row, quiz, right, quiz_day, new_mastery)
    row.update(fields)
    row["window"] = window
    row["mastery"] = new_mastery
    row["mistakes"] = store.merge_mistakes(_mistakes(quiz, _own(quiz, cid, mine)), row["mistakes"])
    entry = {"date": quiz["date"], "kind": quiz["kind"], "percent": _score(mine)["percent"],
             "quiz_id": quiz["quiz_id"]}
    if quiz["kind"] != "milestone":
        # The percent alone cannot always tell (a mixed sheet's share may pass with one slip).
        # A milestone's two questions are not a pass or a fail.
        entry["passed"] = _passed_on(quiz, cid)
    session.push_recent(row, entry)
    if quiz["kind"] == "check":
        # On the row itself, as `retries` below: `recent` remembers only the last few quizzes.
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
    """Whether this is a test-out with one wrong answer at most. A pass on one completes its concept whichever
    question was missed: a miss in a new setting would otherwise hold it a point or two under the gate."""
    return quiz["kind"] == "testout" and right.count(False) <= C.TESTOUT_SLIPS


def _schedule_update(row, quiz: typed.EitherQuiz, right, quiz_day, new_mastery):
    if quiz["kind"] == "milestone":
        return sm2.update_milestone(row, all(right), quiz_day, new_mastery)
    return sm2.update_etta2(row, sum(right), len(right), quiz.get("felt"),
                            quiz_day, new_mastery, share=quiz["kind"] == "mixed")


def _mistakes(quiz: typed.EitherQuiz, pairs: List[Tuple[typed.Question, typed.Result]]):
    """These wrong answers as stored mistakes. Each names its quiz and question ("source"), which is
    how a correction or a relabel finds it again on the concept's row."""
    wrong = [(q, result) for q, result in pairs if result["verdict"] != "correct"]
    # Answered before blank; among them a transfer miss first (store.merge_mistakes keeps
    # the first example of a pattern).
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
    """XP this quiz earns, given after the rows are updated. Every grant is guarded in the
    state (award flags, review_xp_date, the milestone only on record), so grading again
    never repeats one."""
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
    """The reply of `quiz record` and `quiz amend`: the state after the grading, compared with the
    snapshot `was` taken before it. Last comes "say", the sentences for the learner, which are
    written from the keys before it."""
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
    """(the concepts that were locked and can now be started, the concepts that were open and
    are now locked), each in course order. A locked concept that was itself `quizzed` (a test-out) is not one
    the quiz opened: the reply says how it stands."""
    unlocked = [cid for cid in cur.ids()
                if before.get(cid) == "locked" and now_status[cid] in ("available", "in_progress")
                and cid not in quizzed]
    relocked = [cid for cid in cur.ids()
                if before.get(cid) not in (None, "locked") and now_status[cid] == "locked"]
    return unlocked, relocked


def today_minutes(state, today):
    """{"minutes_today", "goal_met"}: about how long the learner has studied today, and
    whether that reaches the daily goal."""
    minutes = store.minutes_on(state, today.isoformat() if hasattr(today, "isoformat") else today)
    goal = int((state.get("settings") or {}).get("daily_goal_minutes") or C.GOAL_DEFAULT)
    return {"minutes_today": minutes, "goal_met": minutes >= goal}


def _outcome(state, cur, quiz: typed.QuizRecord, was, cid, now_status, counted, today):
    """Where one concept stands after the quiz."""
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
        # A date that has gone by (a quiz corrected days later) means a review due now.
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
    struggle = session.struggling(state, cur, cid, today)
    if struggle["flag"]:
        out["struggle"] = struggle
    if counted and session.missed_twice_today(row, today):
        out["missed_twice_today"] = True
    return out


def _retry(state, cur, cid, today, look):
    """The short retry the reply describes. The mix of questions comes from mastery.outlook: the
    fewest in a new setting with which a perfect retry completes the concept, or a practice mix
    when none can today. "best" is the mastery a perfect retry gives."""
    out = {"available": session.retry_available(state, cur, cid, today),
           "n": C.QUIZ_KINDS["retry"][0], "n_transfer": 0, "needs_transfer": False, "can_complete": False}
    if look is not None:
        out.update({"n": look["retry"]["n"], "n_transfer": look["retry"]["n_transfer"],
                    "needs_transfer": look["retry"]["n_transfer"] >= 1,
                    "can_complete": look["retry"]["completes"], "best": look["retry"]["best"]})
    return out


def _mastery_why(quiz: typed.QuizRecord, cid, before_row, row, was_complete, cleared,
                 pairs: List[Tuple[typed.Question, typed.Result]]):
    """One sentence on why mastery moved as it did: what the quiz added to the last WINDOW answers
    and what dropped out of them. After an amendment, `before_row` is the row as the first
    grading left it, and the sentence says the correction replaced it."""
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
    """The clause for a mastery that moved the other way from the plain share of answers right, or "":
    passed quizzes had kept it up (`was_kept_up`), or the answers in a new setting moved it."""
    share_moved = mastery.share_right(new) - mastery.share_right(old)
    if before == after or len(old) < C.MIN_EVIDENCE_ROWS or share_moved * (after - before) > 0:
        return ""
    if was_kept_up and after < before:
        return "; the quizzes passed before this one had kept it at %d%%" % before
    return "; the quarter of mastery that is about new settings went %s" % ("up" if after > before else "down")


def _lowering_rise(quiz: typed.QuizRecord, cid, window, before, after):
    """The clause that says why mastery rose after a correction that lowers what an answer counts
    for (LOWERING_BASES), or "": with fewer than MIN_TRANSFER_ROWS answers in a new setting left,
    they are not scored on their own, and mastery follows the plain share right."""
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
    """What the concept's mastery rests on, for _gate_why, which gives the reason before the figures: a learner
    told only that 80% passes and that 80% completes cannot tell the two apart."""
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
    """"9 of 10 right", and "(partial credit on question 10)" when a written answer counted
    wrong earned part of its credit."""
    said = "%d of %d right" % (score["correct"], score["total"])
    partial = [str(item["question"]) for item in score.get("partial_credit") or []
               if item["counted"] == "wrong"]
    if partial:
        said += " (partial credit on question%s %s)" % ("" if len(partial) == 1 else "s", _names(partial))
    return said


def _say(state, cur, quiz: typed.QuizRecord, outcome, counted, credited, relocked, next_item, was, today):
    """What the result means, in the learner's terms. A pass that does not complete the concept
    says why, and offers the short retry now or the review when it comes back."""
    title = quiz["title"]
    said = _score_said(quiz["score"])
    needed = _percent(C.PASS_FRACTION)
    if not counted and _testout_short(quiz):
        one = sum(1 for result in quiz["results"] if result.get("set_aside")) == 1
        said = ("%s, but a test-out needs %d answers that count and this one has %d with %s set aside, so"
                % (said, C.QUIZ_KINDS["testout"][1], quiz["score"]["total"], _set_aside_said(quiz, one)))
        if was.get("taken_back"):
            return _say_taken_back(said, title, None, was["taken_back"])
        # Asked of the function quiz new refuses by, so that the day promised here holds.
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
    """A quiz under the passing score: where mastery stands against the gate, then the way on.

    Such a quiz can still complete the topic (6 of 8 with both questions in a new setting right
    is 81%), so the gate is asked here too."""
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
    """A passed test-out that a correction turned into a fail: what went back with it.
    `needed` is None when the correction left too few answers to count (`said` then
    already says so)."""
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
    """The questions a quiz leaves out of its count, in the learner's words. `one`: the sentence
    is about a single question."""
    reasons = {result["set_aside"] for result in quiz["results"] if result.get("set_aside")}
    plural = "" if one else "s"
    if reasons == {"invalid"}:
        return "the question%s whose answer key was wrong" % plural
    if "invalid" in reasons:
        return "the questions that repeated an earlier one or had a wrong answer key"
    return "the repeated question%s" % plural


def _say_check(state, cur, quiz: typed.QuizRecord, outcome, said, relocked, next_item, was, today):
    """A check of a placed concept: it held up; or it was passed but is an answer short of
    the evidence a completed concept needs (a short retry settles it); or the concept
    needs teaching (no retry)."""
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
        text += (" You'll want %s first, because %s %s on it, so %s until it is learned, unless you would rather go "
                 "straight on: that is fine too."
                 % (title, builds, "builds" if one else "build", "that waits" if one else "those wait"))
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
        return text         # its lesson, said above; another quiz on it now is not the way on
    return text + _next_sentence(next_item, today)


NEXT_PHRASES = {"new": "a lesson on %s", "continue": "back to the lesson on %s",
                "finish_lesson": "finishing the lesson on %s", "take_quiz": "the quiz on %s",
                "check": "a quick check of %s", "relearn": "a lesson on %s",
                "review": "a review of %s", "retry": "a short retry on %s",
                "testout": "the test-out on %s"}


def _next_sentence(item, today):
    """" Next: a lesson on Limits." from a queue item, with its day when it is not today."""
    if not item:
        return ""
    text = " Next: " + NEXT_PHRASES.get(item.get("kind"), "%s") % item["title"]
    if item.get("on") and clock.days_between(today, item["on"]):
        text += ", " + _when(item["on"], today)
    return text + "."


def _placed_by(cur, seeded_by, today):
    """Who counted a placed concept as known: "placement", "the Trigonometry Capstone test-out on
    Monday, January 4" (from the test-out's quiz id), or "placement or a test-out" when the row
    does not say."""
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
    """What a passed capstone test-out leaves to be taught, and how to place it, or "": the rest of an earlier
    subject placed only in part, and the topics of the questions missed."""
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
        # A test-out is not open on a topic that rests on one of an earlier subject still to be learned.
        if not any(session.testout_outside(state, cur, cid, today) for cid in left):
            text += " If a miss was only a slip, a short test-out on that topic settles it."
    known = [cid for cid in sorted(missed, key=cur.position) if store.row(state, cid)["seeded"]
             and not store.row(state, cid)["attempts"]]
    if known:
        text += " Answered wrong, though already counted as known: %s. Ask for a lesson or a short check on %s to " \
                "make sure." % (_names([cur.meta(cid)["title"] for cid in known]), "it" if len(known) == 1 else "each")
    return text


def _say_left_for_later(cur, quiz: typed.QuizRecord, said, credited):
    """A passed capstone test-out on a subject part of which rests on a later subject."""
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
    """The way on for a concept not complete yet. There is no daily limit on quizzes, so it never
    hints that the learner has to stop, and the review that comes back is offered as well as
    another go now, not instead of it."""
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
    """After the second miss in a row on a concept the same day: advice, not a lock."""
    return ("That is two misses on %s today, and a third try right away rarely helps: it "
            "usually means it needs explaining a different way, not more tries. We could go "
            "through it again from a different angle, take a break, or switch to something else "
            "for a while and come back to it. Your choice: another quiz now is fine too, with "
            "fresh questions, and %s also comes back for a short review %s."
            % (title, title, when))


def _say_sheet(quiz: typed.QuizRecord, outcomes, today, milestone):
    """A mixed or milestone sheet: what held up and what needs another look. A concept that was
    complete and is not any more is always said to be so, whatever its score."""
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
    # A correction grades only the topics it touches again, so the whole sheet is asked here.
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
    """"Linear Equations (1 of 2, back tomorrow)": a concept whose part of the sheet was not a
    pass. It also says when a complete concept is under the gate now."""
    score, when = item["score"], _when(item["schedule"]["next_review"], today)
    if _no_longer_complete(item):
        return ("%s (%d of %d; no longer complete: mastery %d%%, under the %d%% it needs; back %s)"
                % (item["title"], score["correct"], score["total"],
                   mastery.percent_shown(item["gate"]["mastery"], False), _percent(C.GATE), when))
    return "%s (%d of %d, back %s)" % (item["title"], score["correct"], score["total"], when)


def _say_news(reply):
    """What else changed: concepts opened or closed, projects, a new level, badges, and a
    module or subject bonus earned mostly on placed concepts."""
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
    """"today", "tomorrow", "yesterday" or "on Monday, January 11", in English whatever the
    computer's language."""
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
    """The learner-facing review of a recorded quiz, as it was stored. For a sheet, "concepts" gives
    each topic's own outcome (_shares); the sheet's own "passed" decides nothing.

    Refused (E_BAD_AMEND) while the record file is not the learner's result: the grading was never
    saved, or a saved correction has not reached the file yet."""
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
    """The review as the record reply gives it: a question the key marked right, and no one judged,
    is listed by id and verdict only (the tutor wrote it and has the answer)."""
    short = {}
    for q, result in _pairs(quiz):
        if (result["verdict"] == "correct" and q["type"] != "free_response"
                and not result.get("overridden") and not result.get("feedback")
                and not result.get("not_transfer")):
            short[q["id"]] = _without_empty({"id": q["id"], "concept_id": q.get("concept_id"),
                                             "verdict": "correct"})
    return [short.get(entry["id"], entry) for entry in quiz["review"]]


def _save_files(home, cur, quiz: typed.QuizRecord):
    """Write the learner's readable report and, beside it, the quiz record. Returns both paths,
    the record's first.

    The record is written last, because it is what says that a question was amended or relabeled:
    whichever write fails, the record on file is still the earlier one, so the repeated command
    writes both files again."""
    report_path = store.quiz_record_path(quiz.get("quiz_id"))[:-len(".json")] + ".md"
    depth = report_path.count("/")
    report = store.write_text(home, report_path, _report(quiz, "../" * depth, cur))
    return store.save_quiz_record(home, quiz) + [report]


def _report(quiz: typed.QuizRecord, to_home="", cur=None) -> str:
    """The learner's copy of a recorded quiz, as markdown. Every result is a word, never a color or
    a symbol alone. `to_home` leads from the report's folder back to the home, for the figures'
    links."""
    score = "**Score: %d of %d right (%d%%)**" % (quiz["score"]["correct"], quiz["score"]["total"],
                                                  quiz["score"]["percent"])
    # A sheet has no pass of its own, so its report gives each topic's outcome instead.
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
    """The report's line for one topic of a sheet (_shares). It speaks of the topic's own questions
    only: whether the topic is still complete depends on its mastery."""
    line = "- %s: %d of %d right" % (share.get("title") or share["id"], share["score"]["correct"],
                                     share["score"]["total"])
    if "passed" in share:
        line += " - " + ("passed" if share["passed"] else "not passed yet")
    return line


def _report_question(quiz: typed.QuizRecord, number, q: typed.Question, result: typed.Result, to_home):
    """The report's paragraphs for one question. The explanation was written with the answer key,
    so where that key was wrong a line saying so stands in its place."""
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
    """Whether the tutor credited this question's answer because its key was wrong: by a correction,
    or at first grading, whose basis only the record's log keeps (quizlog.override_basis)."""
    change = (quiz.get("amended") or {}).get(qid)
    if change and change["basis"] == "key_error":
        return True
    return quizlog.override_basis(quiz, qid) == "key_error"


def _counted_note(result: typed.Result):
    """How an answer was counted when not as usual (the review's "counted"), else None."""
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
    """A written answer's score to two decimal places, but never as a mark it did not reach: 0.699
    rounds to 0.7, which the next sentence says counts as right, so it reads "just under 0.7".
    Display only: whether it counts as right is decided on the unrounded score."""
    shown = float(_decimal(score))
    for mark in (C.FREE_RESPONSE_PASS, 1):
        if score < mark <= shown:
            return "just under %s" % _decimal(mark)
    if score > 0 >= shown:
        return "just over 0"
    return _decimal(score)


def _as_sent(value, limit=80):
    """A value the tutor sent, as a refusal names it: as JSON, which is what the tutor wrote, cut
    to `limit` characters."""
    return _clip(json.dumps(value), limit)


def _score_named(score):
    """A written answer's score as a refusal names it: to two decimal places when that is the very
    number, and in full when it is not (0.699 as "0.70" would name the passing score)."""
    short = "%.2f" % score
    return short if float(short) == float(score) else repr(float(score))


# --- amend -------------------------------------------------------------------------------

def amend(home: str, state, cur, quiz_id, changes, now):
    """Correct a recorded quiz and work its effect out again, or relabel a mistake.

    A correction raises a result (key_error, equivalent_answer, regrade), leaves a right answer
    out of the count (repeat, invalid), or counts a question as an ordinary one whatever its
    answer was (not_transfer). Only a concept's most recent quiz can be corrected, each question
    once; on a sheet this holds for each concept whose questions change. A passed test-out that
    a correction turns into a fail gives back what it placed (_take_back_placements).

    A relabel changes only the error pattern of a wrong answer, on any recorded quiz (_relabel).
    A placement check takes neither: its credit is provisional."""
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
    # A change that was saved while the quiz's files could not be written is finished first, by
    # the same command sent again. A command that decides anything else, another score for the
    # same question included, is another change, and waits its turn.
    owed = quizlog.owed(home, quiz)
    if owed is not None:
        if not quizlog.same_command(quiz, owed, "relabeled" if relabels else "amended", named):
            raise _owed_first(quiz, owed)
        # The words that went with the change then (a feedback, a note, a reason) are
        # the ones the history holds, so they are the ones the files are given.
        named = copy.deepcopy(owed["changes"])
    elif not store.replaying():
        # Only for a new change. One already accepted (owed, or replayed from another copy of the
        # record) is taken as it was sent then.
        _refuse_unread_change_keys(named)
        _refuse_unmeant_changes(quiz, named)
    if relabels:
        return _relabel(home, state, cur, quiz, named, now, owed)
    if owed is not None:
        earlier = store.state_before(home, owed["event"]["seq"])
        now = clock.parse_iso(owed["event"].get("at")) or now
        if earlier is None:
            # The history here does not reach back far enough (a working copy that holds part of
            # it). The state as it stands already holds the amendment, so the files are worked out
            # from a copy of it, which is thrown away: saving again would log the amendment twice.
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
            # A test-out that counted as a failed sitting before a correction made it a pass
            # is still on the row as that sitting, which _restore leaves there.
            _restore_testout_sat(state, quiz, cid)
    if was_a_pass and not quiz["passed"]:
        was["taken_back"] = _take_back_placements(state, quiz, cids)
    out = _grade_and_save(home, state, cur, quiz, was, "quiz_amend", now, cids, owed)
    out["amended"] = amended
    return out


def _no_log(quiz_id):
    """The refusal of a change to a quiz whose record does not hold its log. Every record this
    engine writes holds it, so the file was changed by hand or damaged, and the change is not
    worked out another way."""
    return EttaError("E_AMEND_TOO_LATE",
                     "The record of %s does not hold the log of what was sent when it was recorded "
                     "(its file was changed or damaged), so the quiz cannot be corrected or "
                     "relabeled." % quiz_id,
                     "Explain the correction to the learner instead; the next quiz on the concept "
                     "records where they stand. Nothing was changed.")


def _refuse_unrecorded(home, state, quiz_id):
    """E_BAD_AMEND while this quiz still waits to be recorded: `quiz record` wrote its record file
    and then could not save. That file is a grading the history never took, so it is neither shown
    nor corrected; `quiz record`, sent again, writes it anew."""
    pending = _pending(home)
    if pending is not None and pending.get("quiz_id") == quiz_id and not _in_record(home, state, pending):
        raise EttaError("E_BAD_AMEND",
                        "The first grading of %s was not saved: the quiz is still waiting to be recorded, "
                        "so there is no result to show or correct yet." % quiz_id,
                        "Run quiz record again first (quiz submit with no file shows the judging lists "
                        "again). Then send this command again. Nothing was changed.")


def _refuse_unsaveable(changes):
    """E_BAD_AMEND when the changes hold a number that is not finite (1e999, NaN), in any field,
    used or not.

    The record file is written after the save and takes no such number, so the change would be
    saved and its file never written, and every later change to the quiz would then be refused."""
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
    """True when `basis` is one of AMEND_BASES. It may be anything a changes file can hold, a list
    included."""
    return isinstance(basis, str) and basis in AMEND_BASES


def _refuse_unread_change_keys(changes):
    """Refuse (E_BAD_AMEND) changes that hold a key `quiz amend` does not read: the words would be
    dropped, and a question is corrected or relabeled only once, so they could not be sent again.
    A change with no known basis is left to the refusal that asks for one."""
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
    """Refuse (E_BAD_AMEND) a correction that _amend_results would apply as something other than it
    says. A question is corrected once, so what was meant could not be sent again.

    - "feedback" that is not text: it would be dropped, and the earlier feedback with it.
    - A "verdict" or a "score" beside a basis of LOWERING_BASES that is not the one the answer
      has: those bases change neither.
    - With any other basis, on a question that is not a written answer: a "score" that is no
      score, or that contradicts the "verdict". On a written answer _amend_results compares them."""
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
    """(the concepts a correction to the questions `named` grades again, whether the quiz left its
    concept's row untouched), or E_AMEND_TOO_LATE when a later quiz stands in the way.

    `in_time`: the correction is already in the history and only its files are owed, so nothing
    that happened since refuses it."""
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
    """Is this a test-out that did not become a quiz on its concept's row (a failed one, or a pass
    on a capstone left for later), and is still the newest test-out on it?

    It can then be amended for as long as the concept has not been quizzed since."""
    return (quiz["kind"] == "testout" and row.get("attempts") == 0
            and (not quiz["passed"] or bool(quiz.get("left_for_later")))
            and row.get("last_testout") in (None, quiz_id))


def _as_saved(quiz: typed.QuizRecord, event):
    """Bring the record's "after" copies up to how a saved correction left the rows, from the patch
    of its event (a patch holds each changed row whole).

    Only for an owed correction whose state before it cannot be rebuilt (see `amend`), which is
    then worked out from the state as it stands. _restore tells what was noted since the quiz by
    the "after" copy, so that copy has to say what the saved correction left on the row. What the
    correction earned and placed cannot be worked out again this way: the record's "xp",
    "badges", "seeded" and "credited" stay as they were before it."""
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
    """The recorded quizzes whose record file is behind the history (quizlog.owed), for `doctor`,
    oldest change first. A quiz whose record file is not in this folder is left out: a working
    copy holds only the quiz records it needs, and that is no fault."""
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
    """", score 0.75" for a saved correction that gave a written answer a score, else "". The score
    is named in full: only that very number is taken for the saved correction."""
    score = change.get("score") if isinstance(change, dict) else None
    if not grading.usable_score(score):
        return ""
    number = cast(float, score)         # usable_score: a number, and not a bool
    short = _decimal(number)
    return ", score %s" % (short if float(short) == float(number) else repr(float(number)))


def _take_back_placements(state, quiz: typed.QuizRecord, cids):
    """A passed test-out that a correction turned into a fail: take back what the pass did beyond
    its own concept's row, which the caller has already put back. Changes `state` and `quiz` only.

    - This test-out is struck from every row that names it (`seeded_by`, `seeded_also`). A concept
      another passed test-out still stands behind stays placed, and `seeded_by` names that one
      from now on. A concept left with none goes back to not placed, unless it has been quizzed
      since: it keeps its own result, and its row names no test-out any more, by which
      _placement_is_gone knows, should that quiz be taken off the row later.
    - The quiz record drops what the pass credited, so that a later correction that makes it a
      pass again counts afresh.
    - If this test-out finished onboarding, onboarding stays finished, with nothing placed.
    - The concept's row keeps the sitting as a failed test-out's does (_note_testout_sat).

    Returns {"n": placements taken back, "kept": placed concepts quizzed since} and, when there
    are any, "backed": those another passed test-out stands behind."""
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
    """Apply the corrections to the stored results and return the ids changed. A result only ever
    moves up; the bases of LOWERING_BASES change what an answer counts for and leave its verdict
    and score alone."""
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
            # The feedback of the first grading explained a wrong answer. It is not left
            # beside "Correct"; the record's log keeps it (entry 1).
            result["feedback"] = None
        result.update({"verdict": verdict, "score": new_score, "overridden": True})
        if verdict == "correct":
            result["pattern"] = result["note"] = None
        if isinstance(change.get("feedback"), str) and change["feedback"].strip():
            result["feedback"] = change["feedback"].strip()
    return list(changes)


# For a refused attempt to mark a credited answer wrong: the way that is allowed.
_INVALID_HINT = (' A credited answer is never marked wrong; when the question or its answer key was wrong, '
                 'basis "invalid" leaves it out, counting neither way.')


def _lower_result(q: typed.Question, result: typed.Result, basis):
    """Mark a right answer as set aside ("repeat" or "invalid"), or a question as an ordinary one
    ("not_transfer"). Only "repeat" asks for a right answer; an answer left out leaves no mistake behind."""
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
RELABEL_SAME = "same"       # it already carries the label


def relabel_blocked(quiz: Union[typed.QuizRecord, typed.PartialRecord], qid, pattern=None):
    """Why question `qid` of a recorded quiz has no mistake to relabel: RELABEL_RIGHT, RELABEL_BLANK
    or, with the new label `pattern`, RELABEL_SAME; None when it can be relabeled, or the record
    holds no result for it. A replay leaves such a question out of a relabel it sends again
    (replay._change_quiz), where `quiz amend` refuses the whole command."""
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
    """Change the error pattern of wrong answers on a recorded quiz, once per question. No verdict,
    score, mastery or schedule changes. On the concept's kept mistakes the answer moves from the
    old pattern to the new.

    `owed`: this relabel is already in the history and on the concept's row, and only the quiz's
    files were never written (quizlog.owed): they are written, and nothing is saved."""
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
        written: List[str] = []                 # saved then, and not to be saved twice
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
    """Carry each relabel into the kept mistakes of the concept's row. `moves` holds (concept id,
    question, the result as it was, the result as relabeled).

    The old label may have kept the relabeled question as its example. It then takes another of
    this quiz's mistakes on the concept that still carry the label (`others`), or shows none."""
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
    """Is the relabel just worked out again the one the history holds?"""
    def labels(source):
        return sorted((item.get("id"), item.get("was"), item.get("now"))
                      for item in source.get("relabeled") or [] if isinstance(item, dict))
    return labels(payload) == labels(owed["event"]["payload"])


def _move_mistake(kept, old, new, others):
    """A row's kept mistakes with one answer moved from `old`'s pattern to `new`'s: the entry that
    counts the answer (by its "source") loses it, and goes when it counts nothing else, and `new`
    is merged in. Unchanged when no entry counts the answer any more (newer mistakes pushed it
    off the list). `others` may stand in as the old entry's example."""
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


# What a kept mistake says of the one answer shown as its example. Readers take these with .get.
_EXAMPLE_FIELDS = ("q", "a", "correct", "note", "transfer")


def _without_example(mistake):
    return {key: value for key, value in mistake.items() if key not in _EXAMPLE_FIELDS}


def _unnamed(mistake):
    """How many of a kept mistake's sightings name no quiz answer (a project review noted
    them); 0 for None, an entry that is not there."""
    if mistake is None:
        return 0
    return max(0, store.mistake_count(mistake) - len(store.mistake_sources(mistake)))


def _counting(mistake, sources, unnamed):
    """A copy of a kept mistake that counts only the quiz answers `sources` and `unnamed` sightings
    that name none, or None when that leaves nothing.

    It keeps its example while it still counts the sighting shown. Otherwise it keeps its pattern,
    date and count and shows no example. (A mistake without a pattern is known by its question
    alone, so that one is kept.)"""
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
        out["count"] = len(sources) + unnamed       # "count" is kept only above 1
    return out


def _without_the_quiz(live, quiz_id, before, after):
    """A row's mistakes with a quiz's own taken off: what was noted since the quiz, then what the
    row held before it.

    Every quiz answer a kept mistake counts names its quiz, and those of `quiz_id` go, under
    whatever label they stand now. `before` and `after` are the quiz record's copies of the row's
    mistakes without the quiz and with it. They tell what was noted since from what was there
    before, and hold what the quiz's mistakes displaced:

    - Noted since: what an entry of the row (`live`) counts that the same entry of `after` did not
      (a project review, a later quiz, or a relabel of an earlier one).
    - There before: what each entry of `before` counts, less what `after` still counted and the
      row no longer does (relabeled, corrected or pushed off the list since). An entry the quiz's
      mistakes pushed off the full list is in `before` and not in `after`, so it comes back whole.

    A sighting that names no quiz answer can only be counted, so for those the same is done by
    number. Patterns noted since take their example and date from the row, the others from
    `before`, unless the example there is no longer kept and the other's is (_shows)."""
    def by_pattern(mistakes):
        return {store.mistake_key(mistake): mistake for mistake in mistakes if isinstance(mistake, dict)}

    def answers(mistake):
        return store.mistake_sources(mistake) if mistake is not None else []

    now, then, once = by_pattern(live), by_pattern(after), by_pattern(before)
    kept = {}                   # {pattern: (the quiz answers kept, the sightings kept that name none)}
    since, earlier = [], []     # the patterns kept, in order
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
            # Kept: counted by both the row and `after`, or by neither (the quiz's mistakes pushed
            # it off the list). By `after` alone, it has gone since. By the row alone, it came back
            # since, and is kept already.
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
    return store.merge_mistakes(out, [])        # which holds the list to its full length


def _shows(mistake, sources, unnamed):
    """Would a kept mistake show an example if it counted only the quiz answers `sources` and
    `unnamed` sightings that name none (_counting)? Not for None, an entry that is not there."""
    if mistake is None or "q" not in mistake:
        return False
    return mistake["source"] in sources if mistake.get("source") else unnamed > 0


def _unit_score(qid, value):
    """A free response's new score. One outside 0 to 1 is a percentage or a point count, and is
    refused rather than cut to 1."""
    if not grading.usable_score(value):
        raise _bad_amend('%s: "score" must be a number from 0 to 1, the fraction of rubric points '
                         "earned." % qid)
    return float(value)


def _bad_amend(message):
    return EttaError("E_BAD_AMEND", message,
                     'Send {"q4": {"verdict": "correct", "basis": "key_error", "feedback": "..."}}; for a '
                     'free response add "score". Nothing was changed.')


# What a test-out that did not become a quiz notes on its concept's row (_note_testout_sat).
TESTOUT_SAT_FIELDS = ("testouts", "quiz_ids", "last_testout", "short_testouts")


def _restore_testout_sat(state, quiz: typed.QuizRecord, cid):
    """Take a test-out that did not become a quiz off its concept's row again when the correction
    being made leaves it too short to count, so that it does not count against the day or the
    wait. The grading that follows notes the sitting as it now stands (_note_testout_sat). One
    that still counts is left as it is.

    Only while the row still names this test-out as its last, and while "before" is from before
    the quiz: a correction made by version 1.15 put the row as it stood after the quiz there, and
    such a record's count stays."""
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

    The row as it then stands becomes the record's "before", so that whatever happened to it since
    the quiz (a placement given by another test-out, or taken back) is where this grading and any
    later correction start from. The fields of the sitting itself (TESTOUT_SAT_FIELDS) may still be
    on the row, so of those "before" keeps what it held: _restore_testout_sat needs them."""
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
    """Put a row's mistakes back to part["before"], keeping those noted since part["after"]
    (_without_the_quiz)."""
    if not isinstance(part.get("before"), list) or not isinstance(part.get("after"), list):
        return
    row = store.row(state, cid)
    row["mistakes"] = _without_the_quiz(row["mistakes"], quiz_id, part["before"], part["after"])
    store.set_row(state, cid, row)


def _restore(state, quiz: typed.QuizRecord, cid):
    """Put a concept's row back as it stood before the quiz, except for what is not the quiz's to
    undo: lesson fields, XP award flags and dates, and mistakes noted since.

    The row's mistakes without the quiz, as they stand now, become the record's "before" mistakes:
    the grading that follows writes "after" from the same row, so the two copies stay a pair, and
    the next correction does not start from mistakes relabeled or taken off since.

    A placement whose test-out has been corrected to a fail since (_placement_is_gone) is not put
    back. It is taken off the record's "before" as well, because nothing would tell a later
    correction that the mastery and dates there are a placement's."""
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
        # Without what is unset, as a copy of a row is kept (store.row).
        part["before"] = {name: value for name, value in part["before"].items()
                          if value is not None or name in store.ROW_DEFAULTS}
    store.set_row(state, cid, row)


def _placement_is_gone(row, before):
    """Whether a row just put back as it stood before a quiz (`before`) would stand placed by a
    test-out that has been corrected to a fail since.

    _take_back_placements left the then quizzed row its own result and struck the test-out from it.
    So a row that is placed and not quizzed, that names no test-out now and named one before the
    quiz, is placed on the strength of that failed test-out alone."""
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
    """`text` cut to at most `limit` characters, ending in an ellipsis when cut. None stays None."""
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
