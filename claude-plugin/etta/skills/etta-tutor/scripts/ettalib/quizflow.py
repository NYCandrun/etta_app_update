"""The quiz protocol: one quiz at a time, graded only once it is complete.

    [plan ->] new -> (the learner answers) -> submit -> (the tutor verifies and judges) -> record

plan     for a sheet across several concepts (kinds "mixed" and "milestone"):
         the engine chooses the concepts and keeps the plan for `new` to check
new      validates the quiz the tutor wrote, draws its figures, seals its
         answer key in pending/quiz.json and returns only what the learner may see
submit   takes the learner's answers to the whole quiz and returns, for the
         tutor's eyes only, what the answer key says about them
record   merges in the tutor's judgements and then, in ONE save, updates each
         concept's mastery, review schedule and mistakes, awards XP and badges,
         and writes the quiz record and a readable report; the pending quiz is
         then deleted (listed under "removed")
status   the quiz in progress       discard  drop it without penalty
review   a recorded quiz again      amend    correct a recorded result, upwards only

Nothing is graded before `submit` and nothing reaches the learner's record
before `record`, so "no verdicts before the whole quiz is in" is built into
the order of the calls rather than left to good behaviour.
"""

import copy
import math

from . import chart, clock
from . import constants as C
from . import gamify, grading, mastery, placement, projects, quizschema, session, sm2, store
from .errors import EttaError

FELT = (None, "ok", "hard")
AMEND_BASES = {"key_error": "the answer key was wrong",
               "equivalent_answer": "the answer was equivalent to the key",
               "regrade": "regraded"}
SEE_RUBRIC = "(see rubric)"
ELLIPSIS = "\u2026"

# Quizzes that are not about one concept: the kind stands in for the concept
# in the quiz id, and the title names the quiz.
TITLES = {"placement": "Placement check", "mixed": "Mixed review", "milestone": "Milestone review"}
PLACEMENT_NAME = "placement"
PLACEMENT_TITLE = TITLES["placement"]
SHEET_KINDS = ("mixed", "milestone")             # one sheet across several planned concepts
QUIZ_XP_KINDS = ("standard", "review", "retry", "testout")   # QUIZ_XP, once per concept
REVIEW_XP_KINDS = ("review", "mixed", "check")   # review XP when passed, once per concept per day
UNLOCKED_SAID_MAX = 5        # names `say` lists; the reply's lists are complete

# Stored mistakes are kept short: they are read again in every later brief.
MISTAKE_Q_MAX_CHARS = 300
MISTAKE_ANSWER_MAX_CHARS = 160
MISTAKE_NOTE_MAX_CHARS = 200

# What a quiz changes on a concept's row besides its mistakes. `amend` puts
# these back as they stood before the quiz and grades it again.
SCHEDULE_FIELDS = ("mastery", "window", "ease", "interval", "due", "streak",
                   "attempts", "last_attempt", "last_correct")
# Kept by the quiz flow since part 2 ("retries" since the final release); a record
# made before then lacks them.
TRACKING_FIELDS = ("recent", "completed_on", "retries")

INSTRUCTIONS = ("Do not reveal anything yet. Re-derive each to_verify item yourself; if the key is "
                "wrong or the learner's answer is equivalent, override it. Score each to_judge item. "
                "Diagnose the misconception behind every wrong answer. Then call quiz record.")
RESUME_HINT = ("The learner's answers are in. `quiz submit` with no file returns the judging "
               "lists again; then call quiz record.")


# --- plan (mixed and milestone sheets) ---------------------------------------------------

def plan(home, state, cur, kind, now):
    """Choose the concepts of a mixed or milestone sheet and keep the plan for `new`.

    Returns {"kind", "title", "date", "concepts": [{"id", "title", "objectives",
    "error_patterns", "mistakes"}], "questions": {"per_concept", "per_concept_range",
    "total", "min", "max"}, "dirty", "removed"}.
    """
    if kind not in SHEET_KINDS:
        raise EttaError("E_BAD_KIND", "Only %s sheets are planned, not %r." % (" and ".join(SHEET_KINDS), kind),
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
    """Today's plain reviews as the plan priced them: the sheet replaces them."""
    built = session.build(state, cur, today)
    option = built.get("mixed_option")
    if not option or len(option.get("concepts") or []) < C.MIXED_MIN_DUE:
        found = len(session.plain_reviews(built))
        raise EttaError("E_NOT_ENOUGH_DUE",
                        "A mixed review needs at least %d plain reviews in today's plan; it has %d."
                        % (C.MIXED_MIN_DUE, found),
                        "Take today's reviews one at a time: quiz new CONCEPT --kind review.")
    return list(option["concepts"])[:C.MIXED_MAX_CONCEPTS]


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
                        "Carry on with today's plan; `session` shows the milestone when it is due.")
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
    mistakes = store.row(state, cid)["mistakes"][:1]
    return {"id": cid, "title": concept["title"], "objectives": concept["learning_objectives"],
            "error_patterns": concept["error_patterns"], "mistakes": mistakes}


def _sheet_size(kind, n_concepts):
    """How many questions a sheet on `n_concepts` concepts asks, each and in all."""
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

def new(home, state, cur, concept, kind, raw, now):
    """Start a quiz: check the tutor's questions, draw their figures, seal the key,
    return the learner's view.

    `concept` is a concept id (None for kinds placement, mixed and milestone);
    `raw` is the parsed quiz file.
    """
    if kind not in C.QUIZ_KINDS:
        raise EttaError("E_BAD_KIND", "Unknown quiz kind %r." % (kind,),
                        "Use one of: %s." % ", ".join(C.QUIZ_KINDS))
    today = clock.today(state.get("settings"), now)
    old = _live_or_expired(home, now)

    planned = None
    if kind == "placement":
        placement.refuse_if_placed(state)
        concept, title = None, TITLES[kind]
        probes = [probe["id"] for probe in placement.probes(cur)]
        questions, warnings = quizschema.validate(raw, kind, probes, _phase_lookup(cur, None))
    elif kind in SHEET_KINDS:
        if concept:
            raise EttaError("E_USAGE", "A %s sheet covers the concepts quiz plan chose, not one concept."
                            % kind, "Leave the concept out: quiz new --kind %s --file QUIZ.json." % kind)
        title = TITLES[kind]
        planned = _stored_plan(home, kind, today)
        questions, warnings = quizschema.validate(raw, kind, planned, _phase_lookup(cur, None))
    else:
        title = _refuse_unless_allowed(state, cur, concept, kind, today)
        questions, warnings = quizschema.validate(raw, kind, None, _phase_lookup(cur, concept))
        most = C.QUIZ_KINDS[kind][2]
        if kind == "testout" and cur.kind(concept) == "capstone" and len(questions) < most:
            warnings.append("a pass on a subject's capstone places the whole subject, so ask the "
                            "test-out's full %d questions, sampling every module" % most)
    digest = quizschema.content_hash(questions)
    _refuse_stale(home, state, planned or ([concept] if concept else []), digest, title)

    local = clock.local_now(state.get("settings"), now)
    quiz_id = _new_quiz_id(home, local, concept or kind)
    # Drawn first: a figure that cannot be drawn stops here, before anything is saved.
    dirty = _draw_figures(home, questions, quiz_id)
    removed = []
    if old is not None:
        # Left unfinished for more than PENDING_QUIZ_TTL_HOURS: dropped without penalty.
        saved = _log_dropped(home, state, old, "quiz_expired", now)
        dirty += saved["dirty"]
        removed += saved["removed"]
    public = quizschema.redact(questions)
    pending = {
        "quiz_id": quiz_id, "kind": kind, "concept": concept, "title": title,
        "created_at": clock.iso(now), "date": today.isoformat(),
        "public": public, "sealed": store.seal(questions), "hash": digest,
        "answers": None, "objective": None,
    }
    if planned:
        pending["concepts"] = planned
    # A plan this quiz does not use is replaced, and the reply says so (SPEC-2 3.4: the
    # plan is the engine's choice for today, so quiz plan can make it again).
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
           "dirty": _unique(dirty + saved["dirty"]), "removed": _unique(removed + saved["removed"])}
    if planned:
        out["concepts"] = planned
    if unused is not None:
        out["plan_replaced"] = _plan_summary(unused)
    return out


def _refuse_unless_allowed(state, cur, concept, kind, today):
    """Raise unless this learner may sit this kind of quiz on the concept. Returns its title."""
    if not concept:
        raise EttaError("E_NO_CONCEPT", "A %s quiz needs a concept." % kind,
                        "quiz new CONCEPT --kind %s --file QUIZ.json" % kind)
    title = cur.meta(concept)["title"]
    row = store.row(state, concept)
    attempts = row["attempts"]
    if kind == "testout":
        if attempts > 0:
            raise EttaError("E_ALREADY_ATTEMPTED",
                            "%s has already been quizzed, so there is nothing to test out of." % title,
                            "Use --kind standard (or review).")
        return title
    if kind == "check":
        if attempts > 0 or not row["seeded"]:
            why = "has already been quizzed" if attempts > 0 else "was not placed as known"
            raise EttaError("E_NOT_PLACED", "%s %s, so there is no placement to check." % (title, why),
                            "Use --kind standard.")
        return title
    info = session.status(state, cur, concept, today)
    # A lock keeps a learner from STARTING a concept; one already quizzed is never locked.
    if info["status"] == "locked" and attempts == 0:
        needs = ", ".join(cur.meta(pid)["title"] for pid in info["blocked_by"])
        raise EttaError("E_LOCKED",
                        "%s is locked: the learner does not yet hold %s." % (title, needs),
                        "Teach or review the prerequisite first, or offer a test-out: "
                        "quiz new %s --kind testout." % concept)
    if kind in ("review", "retry") and attempts == 0:
        raise EttaError("E_NOT_ATTEMPTED",
                        "A %s quiz follows an earlier quiz, and %s has none yet." % (kind, title),
                        "Use --kind standard.")
    if kind == "retry" and session.retries_today(state, concept, today) >= C.RETRIES_PER_DAY:
        raise EttaError("E_RETRY_LIMIT",
                        "Today's retry on %s is used (%d a day)." % (title, C.RETRIES_PER_DAY),
                        "Come back tomorrow for the short review.")
    return title


def _refuse_stale(home, state, concepts, digest, title):
    """The same questions as the last quiz on any of these concepts are refused."""
    seen = set()
    for cid in concepts:
        last = store.row(state, cid).get("last_quiz")
        if not last or last in seen:
            continue
        seen.add(last)
        if _recorded(home, last).get("hash") == digest:
            raise EttaError("E_STALE_QUIZ",
                            "These are the same questions as the last quiz on %s." % title,
                            "Write fresh questions: the last review showed the learner those answers.")


def _phase_lookup(cur, concept):
    """phase_of(concept_id) for quizschema's warnings; a question without a concept_id
    belongs to the quiz's own concept."""
    phases = {entry["domain"]: entry.get("phase") for entry in cur.domains()}

    def phase_of(cid):
        cid = cid or concept
        return phases.get(cur.domain(cid)) if cur.has(cid) else None
    return phase_of


def _draw_figures(home, questions, quiz_id):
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
    pending = _pending(home)
    if pending is None:
        kept = _held_plan(home)
        if kept is None:
            return {"pending": False}
        # A planned sheet not yet written: nothing to answer, but it is what the next
        # `quiz new --kind KIND` will be checked against, so it is reported, not hidden.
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
        return {"pending": False, "expired": pending["quiz_id"]}
    answers = pending.get("answers")
    out = {"pending": True, "quiz_id": pending["quiz_id"], "kind": pending["kind"],
           "concept": _concept_ref(pending), "title": pending.get("title"),
           "age_hours": _age_hours(pending, now),
           "phase": "awaiting_answers" if answers is None else "awaiting_judgement",
           "questions": pending["public"],
           "answered": [q["id"] for q in pending["public"] if (answers or {}).get(q["id"])]}
    if pending.get("concepts"):
        out["concepts"] = list(pending["concepts"])
    if answers is not None:
        out["next_step"] = RESUME_HINT
    return out


def discard(home, state, now):
    """Drop the quiz in progress, and its figures. Nothing about any concept changes."""
    pending = _pending(home)
    if pending is None:
        raise _no_pending()
    saved = _log_dropped(home, state, pending, "quiz_discard", now)
    return {"discarded": pending["quiz_id"], "dirty": saved["dirty"], "removed": saved["removed"]}


def _pending(home):
    """The quiz in progress, or None. A stored plan, or a part 1 closed marker, is not a quiz."""
    pending = store.read_pending(home)
    if pending is None or not pending.get("sealed"):
        return None
    return pending


def _live_or_expired(home, now):
    """The expired quiz that a new start replaces, or None; a live one is refused."""
    old = _pending(home)
    if old is not None and not _expired(old, now):
        raise EttaError("E_QUIZ_PENDING",
                        "A quiz is already in progress (%s, started %s hours ago)."
                        % (old["quiz_id"], _age_hours(old, now)),
                        "Finish it (quiz status shows it again) or drop it with quiz discard.")
    return old


def _open(home, now):
    pending = _pending(home)
    if pending is None:
        raise _no_pending()
    if _expired(pending, now):
        raise EttaError("E_QUIZ_EXPIRED",
                        "The quiz %s was left for more than %d hours and has expired, without penalty."
                        % (pending["quiz_id"], C.PENDING_QUIZ_TTL_HOURS),
                        "Write a fresh quiz and call quiz new; that clears the expired one.")
    return pending


def _submitted(home, now):
    pending = _open(home, now)
    if pending.get("answers") is None:
        raise EttaError("E_NOT_SUBMITTED",
                        "The learner's answers to %s have not been submitted yet." % pending["quiz_id"],
                        "Collect the answers and call quiz submit first.")
    return pending


def _no_pending():
    return EttaError("E_NO_PENDING_QUIZ", "There is no quiz in progress.",
                     "Start one with quiz new.")


def _log_dropped(home, state, pending, event_type, now):
    """A quiz that will not be recorded (discarded, or expired and replaced): its figures
    are deleted, and so is its file unless something new is about to replace it.
    Returns the commit's {"dirty", "removed"}."""
    for q in pending.get("public") or []:
        figure = q.get("figure") if isinstance(q, dict) else None
        if isinstance(figure, dict) and figure.get("path"):
            store.remove_file(home, figure["path"], state)
    if event_type == "quiz_discard":
        store.clear_pending(home, state)
    payload = {"quiz_id": pending["quiz_id"], "kind": pending["kind"], "concept": pending.get("concept")}
    return store.commit(home, state, event_type, payload, now)


def _expired(pending, now):
    """True once the quiz has sat untouched (since it was made, or last submitted) for the TTL."""
    hours = _hours_since(pending.get("submitted_at") or pending.get("created_at"), now)
    return hours is None or hours >= C.PENDING_QUIZ_TTL_HOURS


def _age_hours(pending, now):
    hours = _hours_since(pending.get("created_at"), now)
    return None if hours is None else math.floor(hours * 10 + 0.5) / 10


def _hours_since(stamp, now):
    then = clock.parse_iso(stamp)
    return None if then is None else (now - then).total_seconds() / 3600.0


def _concept_ref(quiz):
    if not quiz.get("concept"):
        return None
    return {"id": quiz["concept"], "title": quiz["title"]}


# --- submit ----------------------------------------------------------------------------

def submit(home, state, cur, answers, now, blank_rest=False):
    """Take the learner's answers to the whole quiz and check them against the key.

    The reply is for the tutor only. Submitting again replaces the answers.
    """
    pending = _open(home, now)
    questions = store.unseal(pending["sealed"])
    given = _answers(answers, questions, blank_rest)
    objective = {q["id"]: grading.grade_objective(q, given[q["id"]]) for q in questions}
    pending["answers"] = given
    pending["objective"] = store.seal(objective)   # sealed too: it spells out the key
    pending["submitted_at"] = clock.iso(now)
    dirty = [store.write_pending(home, pending)]
    blank = sum(1 for text in given.values() if not text)
    payload = {"quiz_id": pending["quiz_id"], "answered": len(given) - blank, "blank": blank}
    saved = store.commit(home, state, "quiz_submit", payload, now)
    out = _judging_lists(pending, questions, objective)
    out["dirty"] = dirty + saved["dirty"]
    return out


def judging(home, state, now):
    """The tutor's lists from the last submit again (nothing is changed)."""
    pending = _submitted(home, now)
    return _judging_lists(pending, store.unseal(pending["sealed"]),
                          store.unseal(pending["objective"]))


def _answers(obj, questions, blank_rest):
    """{question id: answer text} for every question, from an answers file."""
    if isinstance(obj, dict) and isinstance(obj.get("answers"), dict):
        obj = obj["answers"]
    given = _by_question(obj, questions, "answers")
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
    return str(value).strip()[:C.ANSWER_MAX_CHARS]


def _by_question(mapping, questions, what):
    """`mapping` re-keyed by canonical question id ("Q3" and "3" both mean "q3")."""
    if not isinstance(mapping, dict):
        raise EttaError("E_BAD_FILE", "The %s must be a JSON object keyed by question id." % what,
                        'For example {"q1": ..., "q2": ...}.')
    known = set(q["id"] for q in questions)
    out, unknown = {}, []
    for key, value in mapping.items():
        qid = str(key).strip().lower()
        if qid.isdigit():
            qid = "q%d" % int(qid)
        if qid in known:
            out[qid] = value
        else:
            unknown.append(str(key))
    if unknown:
        raise EttaError("E_UNKNOWN_QUESTION",
                        "The %s name questions this quiz does not have: %s." % (what, ", ".join(unknown)),
                        "This quiz has q1 to q%d." % len(questions))
    return out


def _judging_lists(pending, questions, objective):
    """Sort the submitted answers into what the tutor must do with each."""
    auto_correct, blank, to_verify, to_judge = [], [], [], []
    for q in questions:
        qid = q["id"]
        keyed = objective[qid]
        answer = pending["answers"][qid]
        if not answer:
            blank.append(qid)                    # wrong, and nothing to verify or diagnose
        elif keyed is None or keyed["verdict"] == "uncertain":
            item = {"id": qid, "type": q["type"], "concept_id": q.get("concept_id"),
                    "prompt": q["prompt"], "learner_answer": answer}
            if keyed is None:
                item["rubric"] = q["rubric"]
            else:
                item["accepted"] = q["blanks"]
                item["tolerance"] = q.get("tolerance")
                # A known wrong answer the checker recognised, even in a form it cannot read.
                item["misconception"] = keyed["misconception"]
            item["explanation"] = q["explanation"]
            to_judge.append(_without_empty(item))
        elif keyed["verdict"] == "correct":
            auto_correct.append(qid)
        else:
            to_verify.append(_without_empty({
                "id": qid, "type": q["type"], "concept_id": q.get("concept_id"), "prompt": q["prompt"],
                "learner_answer": keyed["learner_answer"], "key": keyed["correct_answer"],
                "tolerance": q.get("tolerance"),
                "explanation": q["explanation"], "misconception": keyed["misconception"]}))
    return {"quiz_id": pending["quiz_id"], "auto_correct": auto_correct, "blank": blank,
            "to_verify": to_verify, "to_judge": to_judge, "instructions": INSTRUCTIONS}


# --- record ----------------------------------------------------------------------------

def record(home, state, cur, judgements, felt, now):
    """Grade the submitted quiz for good and save everything it changes, in one commit."""
    pending = _submitted(home, now)
    judgements, felt = _judgements(judgements, felt)
    questions = store.unseal(pending["sealed"])
    today = clock.today(state.get("settings"), now)
    quiz = {
        "quiz_id": pending["quiz_id"], "kind": pending["kind"], "concept": pending["concept"],
        "title": pending["title"], "date": today.isoformat(),
        "created_at": pending["created_at"], "recorded_at": clock.iso(now),
        "hash": pending["hash"], "felt": felt, "questions": questions,
        "answers": pending["answers"],
        "results": _results(questions, pending["answers"],
                            store.unseal(pending["objective"]), judgements),
    }
    if pending.get("concepts"):
        quiz["concepts"] = list(pending["concepts"])
    _set_score(quiz)
    if quiz["kind"] == "placement":
        out = _record_placement(home, state, cur, quiz, now)
    else:
        touched = _touched(quiz)
        for cid in touched:
            if store.row(state, cid).get("last_quiz") == quiz["quiz_id"]:
                raise EttaError("E_ALREADY_RECORDED",
                                "The quiz %s is already in the learner's record." % quiz["quiz_id"],
                                "Clear the leftover copy with quiz discard; quiz review %s shows the result."
                                % quiz["quiz_id"])
        for cid in touched:
            _part(quiz, cid)["before"] = store.row(state, cid)
        was = _snapshot(state, cur, quiz, today, touched)
        out = _grade_and_save(home, state, cur, quiz, was, "quiz_record", now, touched)
    # Last, and only once the result is safely saved.
    out["removed"] = _unique(out.get("removed", []) + store.clear_pending(home))
    return out


def _judgements(obj, felt):
    """(judgements by question, felt) from a judgements file: {"judgements": {...}, "felt": ...}
    or the bare {question id: judgement} object. The `felt` argument wins over the file's."""
    obj = dict(obj) if isinstance(obj, dict) else ({} if obj is None else obj)
    if isinstance(obj, dict):
        felt = felt or obj.pop("felt", None)
        if "judgements" in obj:
            obj = obj["judgements"] or {}
    if felt not in FELT:
        raise EttaError("E_BAD_FELT", "felt must be \"hard\" or \"ok\", not %r." % (felt,),
                        "Leave it out unless the learner said how the quiz felt.")
    return obj, felt


def _results(questions, answers, objective, judgements):
    """One final result per question, in question order: the key's verdict with the tutor's
    judgement merged in, plus what the learner wrote and what the key holds."""
    judged = _by_question(judgements, questions, "judgements")
    problems = [grading.judgement_problem(q, objective[q["id"]], judged.get(q["id"]))
                for q in questions]
    problems = [problem for problem in problems if problem]
    if problems:
        raise EttaError("E_MISSING_JUDGEMENT", "; ".join(problems) + ".",
                        "Add these to the judgements file and call quiz record again.")
    results = []
    for q in questions:
        keyed = objective[q["id"]]          # None for a free response that was answered
        result = grading.apply_judgement(q, keyed, judged.get(q["id"]))
        result["id"] = q["id"]
        result["learner_answer"] = keyed["learner_answer"] if keyed else answers[q["id"]]
        result["correct_answer"] = keyed["correct_answer"] if keyed else None
        results.append(result)
    return results


def _set_score(quiz):
    quiz["score"] = _score([result for _q, result in _pairs(quiz)])
    quiz["passed"] = quiz["score"]["correct"] / quiz["score"]["total"] >= C.PASS_FRACTION


def _score(results):
    """{"correct", "total", "percent"}: free responses earn part marks in the percent."""
    total = len(results)
    correct = sum(1 for result in results if result["verdict"] == "correct")
    points = sum(result["score"] for result in results)
    return {"correct": correct, "total": total,
            "percent": int(math.floor(100.0 * points / total + 0.5)) if total else 0}


def _record_placement(home, state, cur, quiz, now):
    """A placement quiz seeds the learner's starting point; it is not a quiz on any one concept.
    Taken after a skip it only adds seeds (placement.apply_result)."""
    placement.refuse_if_placed(state)
    today = clock.today(state.get("settings"), now)
    open_before = projects.available_ids(state, cur, today)
    concept_of = {q["id"]: q["concept_id"] for q in quiz["questions"]}
    answers = [{"concept_id": concept_of[result["id"]], "correct": result["verdict"] == "correct"}
               for result in quiz["results"]]
    quiz["review"] = _review(quiz)
    dirty = _save_files(home, quiz)
    placed = placement.apply_result(home, state, cur, answers, now)   # commits
    out = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "title": quiz["title"],
           "score": quiz["score"], "review": quiz["review"]}
    out.update(placed)
    out["projects_unlocked"] = projects.unlocked_by(open_before, state, cur, today)
    out["dirty"] = dirty + placed["dirty"]
    out["removed"] = list(placed.get("removed") or [])
    return out


# --- grading a quiz into the learner's state (record and amend) --------------------------

def _touched(quiz):
    """The concepts a quiz changes: its concept, or a sheet's planned concepts."""
    if quiz["kind"] in SHEET_KINDS:
        return list(quiz.get("concepts") or [])
    return [quiz["concept"]] if quiz.get("concept") else []


def _part(quiz, cid):
    """Where the record keeps one concept's "before"/"after" rows and schedule "quality":
    the record itself for a quiz on one concept, quiz["per_concept"][cid] on a sheet."""
    if quiz["kind"] in SHEET_KINDS:
        return quiz.setdefault("per_concept", {}).setdefault(cid, {})
    return quiz


def _pairs(quiz, cid=None):
    """(question, result) pairs in question order; with `cid`, only that concept's on a sheet."""
    by_id = {q["id"]: q for q in quiz["questions"]}
    pairs = [(by_id[result["id"]], result) for result in quiz["results"]]
    if cid is not None and quiz["kind"] in SHEET_KINDS:
        pairs = [(q, result) for q, result in pairs if q.get("concept_id") == cid]
    return pairs


def _passed_on(quiz, cid):
    """Did the learner pass this concept's part of the quiz?"""
    score = _score([result for _q, result in _pairs(quiz, cid)])
    return score["total"] > 0 and score["correct"] / score["total"] >= C.PASS_FRACTION


def _snapshot(state, cur, quiz, today, cids):
    """How things stand before this command changes them: what the reply compares against.

    `seeds` are the prerequisites a passed test-out will vouch for (a test-out on a
    subject's capstone credits the whole subject instead, after the quiz is graded).
    """
    seeds = []
    cid = quiz.get("concept")
    if quiz["kind"] == "testout" and quiz["passed"] and cur.kind(cid) != "capstone":
        for aid in cur.ancestors(cid):
            row = store.row(state, aid)
            if row["attempts"] == 0 and not row["seeded"]:
                seeds.append(aid)
    found = session.statuses(state, cur, today)
    return {"statuses": {key: info["status"] for key, info in found.items()},
            "rows": {key: store.row(state, key) for key in cids},
            "level": gamify.level(_xp_total(state))["level"],
            "seeds": seeds,
            "projects": projects.available_ids(state, cur, today)}


def _grade_and_save(home, state, cur, quiz, was, event_type, now, cids):
    """Fold a graded quiz into the learner's state, save it all in one commit, build the reply.

    The rows of `cids` must stand as they did before the quiz; `was` is the
    snapshot the reply is compared against. Shared by `record` and `amend`.
    """
    today = clock.today(state.get("settings"), now)
    quiz_day = clock.parse_date(quiz["date"])
    kind = quiz["kind"]
    first = event_type == "quiz_record"

    earned, credited = [], None
    counted = quiz["passed"] or kind != "testout"   # a failed test-out leaves the concept as it was
    if counted:
        _seed(state, was["seeds"], quiz_day)
        quiz["seeded"] = quiz.get("seeded", []) + was["seeds"]
        for cid in cids:
            _part(quiz, cid)["quality"] = _update_concept(state, cur, quiz, cid, quiz_day)
        if kind == "testout":
            credited = _credit(state, cur, quiz, was["seeds"], quiz_day)
        if kind == "milestone" and first:
            _count_milestone(state, quiz_day)
        earned = _award_xp(state, cur, quiz, cids, quiz_day, today, first)
    elif first:
        event_type = "testout_failed"
    gamify.touch_streak(state, quiz_day)
    for cid in cids:
        _part(quiz, cid)["after"] = store.row(state, cid)
    quiz["xp"] = quiz.get("xp", []) + earned
    badges = gamify.check_badges(state, cur, today,
                                 event={"kind": kind, "percent": quiz["score"]["percent"]})
    quiz["badges"] = quiz.get("badges", []) + [badge["id"] for badge in badges]
    quiz["review"] = _review(quiz)

    # The files go first: if the commit below fails, a stray quiz record is
    # harmless and the pending quiz is still there to be recorded again.
    dirty = _save_files(home, quiz)
    score = quiz["score"]
    payload = {"quiz_id": quiz["quiz_id"], "kind": kind, "concept": quiz.get("concept"),
               "n_correct": score["correct"], "total": score["total"], "percent": score["percent"],
               "quality": quiz.get("quality"),
               "questions": [_without_empty({"id": result["id"], "verdict": result["verdict"],
                                             "pattern": result["pattern"]})
                             for result in quiz["results"]]}
    if kind in SHEET_KINDS:
        payload["concepts"] = cids
        payload["quality"] = {cid: _part(quiz, cid).get("quality") for cid in cids}
    saved = store.commit(home, state, event_type, payload, now)

    reply = _reply(state, cur, quiz, was, cids, counted, earned, credited, badges, today)
    reply["dirty"] = dirty + saved["dirty"]
    reply["removed"] = saved["removed"]
    return reply


def _seed(state, seeds, quiz_day):
    """A passed test-out vouches for the prerequisites never started: mark them as placed."""
    due = clock.add_days(quiz_day, C.SEED_REVIEW_DAYS).isoformat()
    for cid in seeds:
        row = store.row(state, cid)
        row.update({"seeded": True, "mastery": max(row["mastery"], C.SEED_MASTERY),
                    "last_correct": quiz_day.isoformat(), "due": due})
        store.set_row(state, cid, row)


def _credit(state, cur, quiz, seeds, quiz_day):
    """What a passed test-out placed as unverified: {"n", "by_domain"}. On a subject's
    capstone, the whole subject and everything beneath it (placement.credit_subject)."""
    cid = quiz["concept"]
    if cur.kind(cid) == "capstone":
        got = placement.credit_subject(state, cur, cid, quiz_day)
        quiz["subject_credit"] = cur.domain(cid)
    else:
        by_domain = {}
        for sid in seeds:
            by_domain[cur.domain(sid)] = by_domain.get(cur.domain(sid), 0) + 1
        got = {"n": len(seeds), "by_domain": by_domain}
    if got["n"]:
        kept = quiz.setdefault("credited", {"n": 0, "by_domain": {}})
        kept["n"] += got["n"]
        for domain, n in got["by_domain"].items():
            kept["by_domain"][domain] = kept["by_domain"].get(domain, 0) + n
    return got


def _update_concept(state, cur, quiz, cid, quiz_day):
    """The quiz's effect on one concept: window, mastery, ONE schedule update, mistakes,
    `recent`, `retries` (on a retry), `last_quiz` and, the first time it is completed,
    `completed_on`.

    Returns the schedule's quality.
    """
    row = store.row(state, cid)
    # Completed by an earlier quiz (a row from before quizzes kept the date): the day
    # it was completed is not known, so none is made up.
    done_before = row["attempts"] > 0 and _status(state, cur, cid, quiz_day) == "completed"
    mine = _pairs(quiz, cid)
    right = [result["verdict"] == "correct" for _q, result in mine]
    window = row["window"]
    for (q, _result), correct in zip(mine, right):
        window = mastery.push_window(window, correct, q["is_transfer"])
    new_mastery = mastery.composite(window)
    if quiz["kind"] == "milestone":
        fields, quality = _milestone_schedule(row, all(right), quiz_day)
    else:
        fields, quality = sm2.update_etta2(row, sum(right), len(right), quiz.get("felt"),
                                           quiz_day, new_mastery)
    row.update(fields)
    row["window"] = window
    row["mastery"] = new_mastery
    row["mistakes"] = (_mistakes(quiz, mine) + row["mistakes"])[:C.MISTAKES_KEPT]
    entry = {"date": quiz["date"], "kind": quiz["kind"],
             "percent": _score([result for _q, result in mine])["percent"]}
    earlier = [item for item in (row.get("recent") or []) if isinstance(item, dict)]
    row["recent"] = ([entry] + earlier)[:C.RECENT_QUIZZES_KEPT]
    if quiz["kind"] == "retry":
        # Counted on the row itself, so the daily limit never depends on how
        # many quizzes `recent` still remembers.
        row["retries"] = session.count_retry(row.get("retries"), quiz["date"])
    row["last_quiz"] = quiz["quiz_id"]
    store.set_row(state, cid, row)
    if (not row.get("completed_on") and not done_before
            and _status(state, cur, cid, quiz_day) == "completed"):
        row["completed_on"] = quiz["date"]
        store.set_row(state, cid, row)
    return quality


def _milestone_schedule(row, all_right, quiz_day):
    """The milestone rule: it nudges the ease and never pushes a review out.

    All right: ease up by MILESTONE_EASE_UP (capped), the due date unchanged.
    Anything wrong: ease down by MILESTONE_EASE_DOWN (floored), due tomorrow.
    Attempts, interval and streak are left alone; the dates record the sitting.
    """
    day = quiz_day.isoformat()
    if all_right:
        return {"ease": min(C.EASE_MAX, row["ease"] + C.MILESTONE_EASE_UP),
                "last_attempt": day, "last_correct": day}, "held"
    return {"ease": max(C.EASE_MIN, row["ease"] - C.MILESTONE_EASE_DOWN),
            "due": clock.add_days(quiz_day, C.INTERVAL_MIN).isoformat(),
            "last_attempt": day}, "slipped"


def _mistakes(quiz, pairs):
    """These wrong answers as stored mistakes, answered ones before blanks."""
    wrong = [(q, result) for q, result in pairs if result["verdict"] != "correct"]
    wrong.sort(key=lambda pair: pair[1]["learner_answer"] == grading.BLANK)
    return [_without_empty({
        "date": quiz["date"],
        "q": _clip(q["prompt"], MISTAKE_Q_MAX_CHARS),
        "a": _clip(result["learner_answer"], MISTAKE_ANSWER_MAX_CHARS),
        "correct": _clip(result["correct_answer"] or SEE_RUBRIC, MISTAKE_ANSWER_MAX_CHARS),
        "pattern": result["pattern"],
        "note": _clip(result["note"], MISTAKE_NOTE_MAX_CHARS),
        "transfer": bool(q["is_transfer"])}) for q, result in wrong]


def _count_milestone(state, quiz_day):
    record = state.get("milestones") if isinstance(state.get("milestones"), dict) else {}
    count = record.get("count")
    count = int(count) if isinstance(count, int) and not isinstance(count, bool) and count > 0 else 0
    state["milestones"] = {"last": quiz_day.isoformat(), "count": count + 1}


def _award_xp(state, cur, quiz, cids, quiz_day, today, first):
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

def _reply(state, cur, quiz, was, cids, counted, earned, credited, badges, today):
    now_status = {key: info["status"] for key, info in session.statuses(state, cur, today).items()}
    before = was["statuses"]
    unlocked = [cid for cid in cur.ids()
                if before.get(cid) == "locked" and now_status[cid] in ("available", "in_progress")]
    relocked = [cid for cid in cur.ids()
                if before.get(cid) not in (None, "locked") and now_status[cid] == "locked"]
    outcomes = [_outcome(state, cur, quiz, was, cid, now_status, counted, today) for cid in cids]

    reply = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "concept": _concept_ref(quiz),
             "title": quiz["title"], "score": quiz["score"], "passed": quiz["passed"],
             "review": quiz["review"]}
    if quiz["kind"] in SHEET_KINDS:
        reply["concepts"] = outcomes
    elif outcomes:
        mine = outcomes[0]
        for key in ("mastery", "schedule", "gate", "retry", "struggle"):
            if key in mine:
                reply[key] = mine[key]
    if quiz["kind"] == "testout" and counted:
        reply["credited"] = credited
        if credited and credited["n"]:
            # How many were placed, on a subject's capstone as on any other concept.
            reply["seeded"] = credited["n"]
    reply["xp"] = earned
    level = gamify.level(_xp_total(state))
    if level["level"] != was["level"]:
        reply["level"] = level
    reply["unlocked"] = [_ref(cur, cid) for cid in unlocked]
    if relocked:
        reply["relocked"] = [_ref(cur, cid) for cid in relocked]
    reply["projects_unlocked"] = projects.unlocked_by(was["projects"], state, cur, today)
    reply["badges"] = badges
    if quiz["kind"] == "milestone":
        info = session.milestone(state, cur, today)
        reply["milestone"] = {"count": (state.get("milestones") or {}).get("count"),
                              "next_on": info["next_on"]}
    reply["next_up"] = session.next_up(state, cur, today, exclude=cids)
    if quiz["kind"] in SHEET_KINDS:
        text = _say_sheet(quiz, outcomes, today, reply.get("milestone"))
    else:
        text = _say(cur, quiz, outcomes[0], counted, credited, reply.get("relocked", []), today)
    reply["say"] = text + _say_news(reply)
    return reply


def _outcome(state, cur, quiz, was, cid, now_status, counted, today):
    """Where one concept stands after the quiz: mastery, schedule, gate, retry, struggle."""
    row = store.row(state, cid)
    pairs = _pairs(quiz, cid)
    status_before, status_after = was["statuses"].get(cid), now_status[cid]
    cleared = status_after == "completed"
    before_row = was["rows"][cid]
    out = {"id": cid, "title": cur.meta(cid)["title"], "score": _score([r for _q, r in pairs]),
           "passed": _passed_on(quiz, cid) if quiz["kind"] in SHEET_KINDS else quiz["passed"],
           "mastery": {"before": _shown(before_row["mastery"], status_before == "completed"),
                       "after": _shown(row["mastery"], cleared),
                       "status_before": status_before, "status_after": status_after}}
    if counted:
        out["schedule"] = {"quality": _part(quiz, cid).get("quality"), "interval_days": row["interval"],
                           "next_review": row["due"]}
        if quiz["kind"] == "milestone":
            out["schedule"]["ease"] = row["ease"]
    gate = {"cleared": cleared,
            "newly": cleared and (status_before != "completed" or before_row["attempts"] == 0),
            "mastery": _shown(row["mastery"], cleared)}
    if not cleared:
        gate["why"] = _gate_why(row, counted)
    out["gate"] = gate
    out["retry"] = {"available": _retry_available(state, row, cid, cleared, today),
                    "needs_transfer": any(q["is_transfer"] and r["verdict"] != "correct" for q, r in pairs),
                    "n": C.QUIZ_KINDS["retry"][0]}
    struggle = session.struggling(state, cur, cid, today)
    if struggle["flag"]:
        out["struggle"] = struggle
    return out


def _retry_available(state, row, cid, cleared, today):
    """A short retry may follow: quizzed, not completed, and today's retry unused."""
    if row["attempts"] <= 0 or cleared:
        return False
    return session.retries_today(state, cid, today) < C.RETRIES_PER_DAY


def _gate_why(row, counted):
    """One short sentence on why the concept is not complete yet."""
    if not counted:
        return "The test-out was not passed, so nothing about it has changed."
    return "Mastery is %.2f and %.2f completes it: %s." % (_shown(row["mastery"], False), C.GATE,
                                                           _why_phrase(row))


def _why_phrase(row):
    window = list(row["window"])[-C.WINDOW:]
    n = len(window)
    right = sum(1 for answer in window if answer & mastery.CORRECT_BIT)
    if n < C.MIN_EVIDENCE_ROWS:
        return ("it rests on %d answers so far, and it takes %d before it can count as complete"
                % (n, C.MIN_EVIDENCE_ROWS))
    transfer = [answer for answer in window if answer & mastery.TRANSFER_BIT]
    transfer_right = sum(1 for answer in transfer if answer & mastery.CORRECT_BIT)
    if n and len(transfer) >= C.MIN_TRANSFER_ROWS and transfer_right / len(transfer) < right / n:
        return ("questions that use the idea in a new setting are where it slips (%d of the last %d right)"
                % (transfer_right, len(transfer)))
    return "%d of the last %d answers were right" % (right, n)


def _say(cur, quiz, outcome, counted, credited, relocked, today):
    """One or two honest sentences about what the result means, in the learner's terms.

    True to the gate: a pass that does not complete the concept says why and
    offers the short retry now or the review when it comes back."""
    title = quiz["title"]
    said = "%d of %d" % (quiz["score"]["correct"], quiz["score"]["total"])
    needed = _percent(C.PASS_FRACTION)
    if not counted:
        return ("%s - not enough to test out of %s (%d%% needed). Nothing has changed: it stays "
                "where it was in the course." % (said, title, needed))
    row_due = outcome["schedule"]["next_review"]
    when = _when(row_due, today)
    gate, retry = outcome["gate"], outcome["retry"]
    later = _retry_offer(title, retry, when)
    if quiz["kind"] == "check":
        if gate["cleared"]:
            return ("%s - %s holds up, so placement was right about it. Next review %s."
                    % (said, title, when))
        if relocked:
            builds = _names([item["title"] for item in relocked])
            one = len(relocked) == 1
            text = ("%s - %s needs some work: placement counted it as known, but this check says "
                    "otherwise. You'll want %s first, because %s %s on it, so %s until it is learned."
                    % (said, title, title, builds, "builds" if one else "build",
                       "that waits" if one else "those wait"))
        else:
            text = ("%s - %s needs some work: placement counted it as known, but this check says "
                    "otherwise. You'll want it solid before anything builds on it." % (said, title))
        return text + " " + later
    if not quiz["passed"]:
        return "%s - not a pass yet (%d%% needed). %s" % (said, needed, later)
    if gate["cleared"]:
        text = "%s - a pass, and %s %s complete. Next review %s." % (
            said, title, "is now" if gate["newly"] else "stays", when)
    else:
        text = "%s - a pass, but %s is not complete yet. %s %s" % (said, title, gate["why"], later)
    if credited and credited["n"]:
        if quiz.get("subject_credit"):
            text += (" The rest of %s and everything it builds on - %d concepts - are now marked as "
                     "placed (not yet verified by a quiz)." % (_subject_name(cur, quiz["subject_credit"]),
                                                               credited["n"]))
        else:
            text += " %d earlier concepts are now marked as placed (not yet verified by a quiz)." % credited["n"]
    return text


def _subject_name(cur, domain):
    for entry in cur.domains():
        if entry["domain"] == domain:
            return entry.get("display_name") or domain
    return domain


def _retry_offer(title, retry, when):
    """The way on for a concept not complete yet: never "nothing to do"."""
    if retry["available"]:
        focus = " (one of them using the idea in a new setting)" if retry["needs_transfer"] else ""
        return ("A short %d-question retry%s is available now, or %s comes back for a short review %s."
                % (retry["n"], focus, title, when))
    return "%s comes back for a short review %s." % (title, when)


def _say_sheet(quiz, outcomes, today, milestone):
    said = "%d of %d" % (quiz["score"]["correct"], quiz["score"]["total"])
    if quiz["kind"] == "milestone":
        count = (milestone or {}).get("count")
        text = "%s on the milestone review%s." % (said, " (number %d)" % count if count else "")
    else:
        text = "%s on the mixed review." % said
    held = [item["title"] for item in outcomes if item["passed"]]
    slipped = [item for item in outcomes if not item["passed"]]
    if not slipped:
        return text + " Everything held up."
    if held:
        text += " Held up: %s." % _names(held)
    parts = ["%s (%d of %d, back %s)" % (item["title"], item["score"]["correct"], item["score"]["total"],
                                         _when(item["schedule"]["next_review"], today))
             for item in slipped]
    return text + " Needs another look: %s." % _names(parts)


def _say_news(reply):
    """What else changed: concepts opened or closed, projects, a new level, badges."""
    text = ""
    if reply.get("unlocked"):
        text += " Unlocked: %s." % _names([item["title"] for item in reply["unlocked"]])
    if reply.get("relocked") and reply["kind"] != "check":
        text += " Waiting again until this is solid: %s." % _names([item["title"] for item in reply["relocked"]])
    if reply.get("projects_unlocked"):
        text += " New project open: %s." % _names([item["title"] for item in reply["projects_unlocked"]])
    if reply.get("level"):
        text += " Level %d: %s." % (reply["level"]["level"], reply["level"]["title"])
    if reply.get("badges"):
        text += " Badge earned: %s." % _names([badge["name"] for badge in reply["badges"]])
    return text


def _names(items):
    """"A, B and C" (at most UNLOCKED_SAID_MAX names, then "and N more")."""
    items = list(items)
    shown, rest = items[:UNLOCKED_SAID_MAX], len(items) - UNLOCKED_SAID_MAX
    if rest > 0:
        return "%s and %d more" % (", ".join(shown), rest)
    if len(shown) == 1:
        return shown[0]
    return "%s and %s" % (", ".join(shown[:-1]), shown[-1])


def _when(due, today):
    days = clock.days_between(today, due)
    if days is None or days <= 0:
        return "today"
    if days == 1:
        return "tomorrow"
    return "in %d days (%s)" % (days, due)


# --- what the learner sees ---------------------------------------------------------------

def review(home, quiz_id):
    """The learner-facing review of a recorded quiz, as it was stored."""
    quiz = store.load_quiz_record(home, quiz_id)
    return _without_empty({"quiz_id": quiz["quiz_id"], "kind": quiz["kind"],
                           "concept": _concept_ref(quiz), "title": quiz.get("title"),
                           "concepts": quiz.get("concepts"), "date": quiz["date"],
                           "score": quiz["score"], "passed": quiz["passed"],
                           "review": quiz["review"]})


def _review(quiz):
    """One entry per question. The key's answer appears only for a wrong objective answer."""
    entries = []
    for q, result in _pairs(quiz):
        wrong = result["verdict"] != "correct"
        entry = {"id": q["id"], "concept_id": q.get("concept_id"), "prompt": q["prompt"],
                 "figure": q.get("figure"),
                 "verdict": result["verdict"], "your_answer": result["learner_answer"]}
        if wrong and q["type"] != "free_response":
            entry["correct_answer"] = result["correct_answer"]
        entry["feedback"] = result["feedback"]
        if wrong:
            # As in the app: without feedback from the tutor, the question's own explanation serves.
            entry["feedback"] = result["feedback"] or grading.explanation_feedback(q)
            entry["pattern"] = result["pattern"]
        entries.append(_without_empty(entry))
    return entries


def _save_files(home, quiz):
    """Write the quiz record and, beside it, the learner's readable report. Returns both paths."""
    paths = store.save_quiz_record(home, quiz)
    report_path = paths[0][:-len(".json")] + ".md"
    depth = report_path.count("/")
    return paths + [store.write_text(home, report_path, _report(quiz, "../" * depth))]


def _report(quiz, to_home=""):
    """The learner's copy of a recorded quiz, as markdown. Every result is a word, never a
    colour or a symbol alone. `to_home` leads from the report's folder back to the home,
    for the figures' links."""
    score = "**Score: %d of %d (%d%%)**" % (quiz["score"]["correct"], quiz["score"]["total"],
                                            quiz["score"]["percent"])
    if quiz["kind"] != "placement":
        score += " - " + ("Pass" if quiz["passed"] else "Not a pass yet")
    title = "Quiz: " + quiz["title"] if quiz.get("concept") else quiz["title"]
    parts = ["# " + title,
             "%s \u00b7 %s quiz \u00b7 %s" % (quiz["date"], quiz["kind"], quiz["quiz_id"]),
             score]
    for number, (q, result) in enumerate(_pairs(quiz), start=1):
        correct = result["verdict"] == "correct"
        parts.append("## Question %d - %s" % (number, "Correct" if correct else "Incorrect"))
        parts.append(q["prompt"])
        figure = q.get("figure")
        if isinstance(figure, dict) and figure.get("path"):
            parts.append("![Figure for question %d](%s%s)" % (number, to_home, figure["path"]))
            if figure.get("table"):
                parts.append(figure["table"])
        if q.get("options"):
            parts.append("\n".join("- %s) %s" % (option["id"], option["text"]) for option in q["options"]))
        parts.append("**Your answer:** " + result["learner_answer"])
        if not correct and result["correct_answer"]:
            parts.append("**Correct answer:** " + result["correct_answer"])
        if q["explanation"]:
            parts.append("**Explanation:** " + q["explanation"])
        if result["feedback"]:
            parts.append("**Feedback:** " + result["feedback"])
        if result["pattern"]:
            watch = result["pattern"].replace("_", " ")
            if result["note"]:
                watch += " - " + result["note"]
            parts.append("**Pattern to watch:** " + watch)
        change = (quiz.get("amended") or {}).get(q["id"])
        if change:
            parts.append("**Amended:** result raised after a second look (%s)." % AMEND_BASES[change["basis"]])
    return "\n\n".join(parts) + "\n"


# --- amend -------------------------------------------------------------------------------

def amend(home, state, cur, quiz_id, changes, now):
    """Correct a recorded quiz in the learner's favour and work its effect out again.

    Only a concept's most recent quiz can be amended, each question once. On a
    sheet, the concepts whose questions change are worked out again, and each
    of them must not have been quizzed since. XP already given is never taken
    back; XP the corrected result earns is given.
    """
    quiz = store.load_quiz_record(home, quiz_id)
    if quiz.get("kind") == "placement" or not _touched(quiz):
        raise EttaError("E_AMEND_TOO_LATE", "A placement check cannot be amended.",
                        "If the learner knows a concept placement did not credit, offer a test-out: "
                        "quiz new CONCEPT --kind testout.")
    named = _by_question(changes, quiz["questions"], "changes")
    untouched = False
    if quiz["kind"] in SHEET_KINDS:
        concept_of = {q["id"]: q.get("concept_id") for q in quiz["questions"]}
        cids = [cid for cid in _touched(quiz) if any(concept_of[qid] == cid for qid in named)]
        late = [cid for cid in cids if store.row(state, cid).get("last_quiz") != quiz_id]
        if late:
            raise EttaError("E_AMEND_TOO_LATE",
                            "%s %s been quizzed since %s, so %s part can no longer be amended."
                            % (_names(["%s (%s)" % (cur.meta(cid)["title"], cid) for cid in late]),
                               "has" if len(late) == 1 else "have", quiz_id,
                               "its" if len(late) == 1 else "their"),
                            "Explain the correction to the learner; the next quiz or review on the concept "
                            "records where they really stand.")
    else:
        cids = _touched(quiz)
        row = store.row(state, cids[0])
        # A failed test-out left no trace on the concept, so it can still be
        # amended for as long as the concept has not been quizzed since.
        untouched = quiz["kind"] == "testout" and not quiz["passed"] and row.get("attempts") == 0
        if row.get("last_quiz") != quiz_id and not untouched:
            raise EttaError("E_AMEND_TOO_LATE",
                            "%s is not the most recent quiz on its concept, so it can no longer be amended."
                            % quiz_id,
                            "Explain the correction to the learner; the next quiz or review on the concept "
                            "records where they really stand.")
    amended = _amend_results(quiz, changes, now)
    _set_score(quiz)
    today = clock.today(state.get("settings"), now)
    was = _snapshot(state, cur, quiz, today, cids)
    if not untouched:
        for cid in cids:
            _restore(state, quiz, cid)
    out = _grade_and_save(home, state, cur, quiz, was, "quiz_amend", now, cids)
    out["amended"] = amended
    return out


def _amend_results(quiz, changes, now):
    """Apply {question id: {"verdict": "correct", "basis": ..., "score": optional}} to the
    stored results. Returns the ids changed. A result only ever moves up."""
    changes = _by_question(changes, quiz["questions"], "changes")
    if not changes:
        raise _bad_amend("There is nothing to amend: the changes file names no question.")
    qtype = {q["id"]: q["type"] for q in quiz["questions"]}
    results = {result["id"]: result for result in quiz["results"]}
    log = quiz.setdefault("amended", {})
    for qid, change in changes.items():
        change = change if isinstance(change, dict) else {}
        result = results[qid]
        if qid in log:
            raise EttaError("E_ALREADY_AMENDED", "%s of this quiz has already been amended once." % qid,
                            "A question can be amended once. Nothing was changed.")
        if change.get("basis") not in AMEND_BASES:
            raise _bad_amend("%s needs a basis: %s." % (qid, ", ".join(AMEND_BASES)))
        free = qtype[qid] == "free_response"
        if free and change.get("score") is not None:
            new_score = _unit_score(qid, change["score"])
        elif change.get("verdict") == "correct":
            new_score = 1.0
        else:
            raise _bad_amend('%s: a result can only be amended to "verdict": "correct"%s.'
                             % (qid, ', or for a free response to a higher "score"' if free else ""))
        verdict = "correct" if new_score >= C.FREE_RESPONSE_PASS else "incorrect"
        if change.get("verdict") not in (None, verdict):
            raise _bad_amend('%s: a score of %.2f is %s (%.2f is needed), which contradicts "verdict": %r.'
                             % (qid, new_score, verdict, C.FREE_RESPONSE_PASS, change["verdict"]))
        if not new_score > result["score"]:
            raise _bad_amend("%s: an amendment can only raise a result (it stands at %s, score %.2f)."
                             % (qid, result["verdict"], result["score"]))
        log[qid] = {"basis": change["basis"], "at": clock.iso(now),
                    "was": {"verdict": result["verdict"], "score": result["score"]}}
        result.update({"verdict": verdict, "score": new_score, "overridden": True})
        if verdict == "correct":
            result["pattern"] = result["note"] = None
        if isinstance(change.get("feedback"), str) and change["feedback"].strip():
            result["feedback"] = change["feedback"].strip()
    return list(changes)


def _unit_score(qid, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise _bad_amend('%s: "score" must be a number from 0 to 1.' % qid)
    return min(1.0, max(0.0, float(value)))


def _bad_amend(message):
    return EttaError("E_BAD_AMEND", message,
                     'Send {"q4": {"verdict": "correct", "basis": "key_error"}}; for a free response '
                     'add "score". Nothing was changed.')


def _restore(state, quiz, cid):
    """Put a concept's row back as it stood before the quiz.

    Kept as they are now, because they are not the quiz's to undo: lesson
    fields, XP award flags and dates, and mistakes noted since (by a project review).
    """
    part = _part(quiz, cid)
    row = store.row(state, cid)
    since = [mistake for mistake in row["mistakes"] if mistake not in part["after"]["mistakes"]]
    for field in SCHEDULE_FIELDS:
        row[field] = copy.deepcopy(part["before"][field])
    for field in TRACKING_FIELDS:
        row[field] = copy.deepcopy(part["before"].get(field))
    row["mistakes"] = since + copy.deepcopy(part["before"]["mistakes"])
    store.set_row(state, cid, row)


# --- small helpers -----------------------------------------------------------------------

def _status(state, cur, cid, today):
    return session.status(state, cur, cid, today)["status"]


def _ref(cur, cid):
    return {"id": cid, "title": cur.meta(cid)["title"]}


def _xp_total(state):
    return (state.get("xp") or {}).get("total") or 0


def _two_places(x):
    """Round half up to two decimals, for display. A mastery has MASTERY_DECIMALS places,
    so x * 100 is cleaned to that precision first (0.725 * 100 is 72.4999... in floating point)."""
    return math.floor(round(float(x) * 100, C.MASTERY_DECIMALS) + 0.5) / 100


def _shown(x, cleared):
    """Mastery for display. Under the gate it never shows as the gate itself
    (0.7975 is 0.79, not 0.80, while the concept is not complete)."""
    shown = _two_places(x)
    if not cleared and shown >= C.GATE:
        shown = math.floor(round(float(x) * 100, C.MASTERY_DECIMALS)) / 100
    return shown


def _percent(fraction):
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
