"""The quiz protocol: one quiz at a time, graded only once it is complete.

    new -> (the learner answers) -> submit -> (the tutor verifies and judges) -> record

new      validates the quiz the tutor wrote, seals its answer key in
         pending/quiz.json and returns only what the learner may see
submit   takes the learner's answers to the whole quiz and returns, for the
         tutor's eyes only, what the answer key says about them
record   merges in the tutor's judgements and then, in ONE save, updates the
         concept's mastery, review schedule and mistakes, awards XP, and writes
         the quiz record and a readable report
status   the quiz in progress       discard  drop it without penalty
review   a recorded quiz again      amend    correct a recorded result, upwards only

Nothing is graded before `submit` and nothing reaches the learner's record
before `record`, so "no verdicts before the whole quiz is in" is built into
the order of the calls rather than left to good behaviour.
"""

import copy
import math

from . import clock
from . import constants as C
from . import gamify, grading, mastery, placement, quizschema, session, sm2, store
from .errors import EttaError

FELT = (None, "ok", "hard")
AMEND_BASES = {"key_error": "the answer key was wrong",
               "equivalent_answer": "the answer was equivalent to the key",
               "regrade": "regraded"}
SEE_RUBRIC = "(see rubric)"
PLACEMENT_NAME = "placement"            # stands in for the concept in a placement quiz's id
PLACEMENT_TITLE = "Placement check"
ELLIPSIS = "\u2026"

# Stored mistakes are kept short: they are read again in every later brief.
MISTAKE_Q_MAX_CHARS = 300
MISTAKE_ANSWER_MAX_CHARS = 160
MISTAKE_NOTE_MAX_CHARS = 200

# What a quiz changes on a concept's row besides its mistakes. `amend` puts
# these back as they stood before the quiz and grades it again.
SCHEDULE_FIELDS = ("mastery", "window", "ease", "interval", "due", "streak",
                   "attempts", "last_attempt", "last_correct")

INSTRUCTIONS = ("Do not reveal anything yet. Re-derive each to_verify item yourself; if the key is "
                "wrong or the learner's answer is equivalent, override it. Score each to_judge item. "
                "Diagnose the misconception behind every wrong answer. Then call quiz record.")
RESUME_HINT = ("The learner's answers are in. `quiz submit` with no file returns the judging "
               "lists again; then call quiz record.")


# --- new -------------------------------------------------------------------------------

def new(home, state, cur, concept, kind, raw, now):
    """Start a quiz: check the tutor's questions, seal the key, return the learner's view.

    `concept` is a concept id (None for kind "placement"); `raw` is the parsed quiz file.
    """
    if kind not in C.QUIZ_KINDS:
        raise EttaError("E_BAD_KIND", "Unknown quiz kind %r." % (kind,),
                        "Use one of: %s." % ", ".join(C.QUIZ_KINDS))
    today = clock.today(state.get("settings"), now)
    old = _pending(home)
    if old is not None and not _expired(old, now):
        raise EttaError("E_QUIZ_PENDING",
                        "A quiz is already in progress (%s, started %s hours ago)."
                        % (old["quiz_id"], _age_hours(old, now)),
                        "Finish it (quiz status shows it again) or drop it with quiz discard.")

    if kind == "placement":
        _refuse_if_placed(state)
        concept, title = None, PLACEMENT_TITLE
        probes = [probe["id"] for probe in placement.probes(cur)]
        questions, warnings = quizschema.validate(raw, kind, probes)
    else:
        title = _refuse_unless_allowed(state, cur, concept, kind, today)
        questions, warnings = quizschema.validate(raw, kind)
    digest = quizschema.content_hash(questions)
    if concept and digest == _last_quiz_hash(home, state, concept):
        raise EttaError("E_STALE_QUIZ",
                        "These are the same questions as the last quiz on %s." % title,
                        "Write fresh questions: the last review showed the learner those answers.")

    dirty = []
    if old is not None:
        # Left unfinished for more than PENDING_QUIZ_TTL_HOURS: dropped without penalty.
        dirty += _drop(home, state, old, "quiz_expired", now)
    local = clock.local_now(state.get("settings"), now)
    public = quizschema.redact(questions)
    pending = {
        "quiz_id": _new_quiz_id(home, local, concept or PLACEMENT_NAME),
        "kind": kind, "concept": concept, "title": title,
        "created_at": clock.iso(now), "date": today.isoformat(),
        "public": public, "sealed": store.seal(questions), "hash": digest,
        "answers": None, "objective": None,
    }
    dirty.append(store.write_pending(home, pending))
    payload = {"quiz_id": pending["quiz_id"], "kind": kind, "concept": concept, "n": len(questions)}
    saved = store.commit(home, state, "quiz_new", payload, now)
    return {"quiz_id": pending["quiz_id"], "kind": kind, "concept": _concept_ref(pending),
            "n": len(questions), "questions": public, "warnings": warnings,
            "dirty": _unique(dirty + saved["dirty"])}


def _refuse_unless_allowed(state, cur, concept, kind, today):
    """Raise unless this learner may sit this kind of quiz on the concept. Returns its title."""
    if not concept:
        raise EttaError("E_NO_CONCEPT", "A %s quiz needs a concept." % kind,
                        "quiz new CONCEPT --kind %s --file QUIZ.json" % kind)
    title = cur.meta(concept)["title"]
    attempts = store.row(state, concept)["attempts"]
    if kind == "testout":
        if attempts > 0:
            raise EttaError("E_ALREADY_ATTEMPTED",
                            "%s has already been quizzed, so there is nothing to test out of." % title,
                            "Use --kind standard (or review).")
        return title
    info = session.status(state, cur, concept, today, _profile(state))
    # A lock keeps a learner from STARTING a concept. One already quizzed can always be
    # quizzed again: under the "exact" profile a faded prerequisite re-locks it while the
    # plan still serves its review, and refusing that review would leave it stuck.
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
    return title


def _refuse_if_placed(state):
    if (state.get("onboarding") or {}).get("complete"):
        raise EttaError("E_ALREADY_PLACED", "This learner has already been placed.",
                        "Placement runs once. To skip ahead on one concept, offer a test-out quiz "
                        "(quiz new CONCEPT --kind testout).")


def _last_quiz_hash(home, state, cid):
    last = store.row(state, cid).get("last_quiz")
    return _recorded(home, last).get("hash") if last else None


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
        return {"pending": False}
    if _expired(pending, now):
        return {"pending": False, "expired": pending["quiz_id"]}
    answers = pending.get("answers")
    out = {"pending": True, "quiz_id": pending["quiz_id"], "kind": pending["kind"],
           "concept": _concept_ref(pending), "age_hours": _age_hours(pending, now),
           "phase": "awaiting_answers" if answers is None else "awaiting_judgement",
           "questions": pending["public"],
           "answered": [q["id"] for q in pending["public"] if (answers or {}).get(q["id"])]}
    if answers is not None:
        out["next_step"] = RESUME_HINT
    return out


def discard(home, state, now):
    """Drop the quiz in progress. Nothing about the concept changes."""
    pending = _pending(home)
    if pending is None:
        raise _no_pending()
    return {"discarded": pending["quiz_id"],
            "dirty": _drop(home, state, pending, "quiz_discard", now)}


def _pending(home):
    """The quiz in progress, or None. A closed marker (see _close) is not a quiz."""
    pending = store.read_pending(home)
    if pending is None or not pending.get("sealed"):
        return None
    return pending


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


def _close(home, pending, how, now):
    """Mark the pending quiz as over. Returns the file's path.

    The file is overwritten rather than deleted, so that the change shows up
    in `dirty`: a tutor working on a copy of the folder copies the listed
    files back, and a deletion would leave the old quiz behind to be recorded twice.
    """
    closed = {"quiz_id": pending["quiz_id"], "how": how, "at": clock.iso(now)}
    return store.write_pending(home, {"quiz_id": None, "closed": closed})


def _drop(home, state, pending, event_type, now):
    """Close a quiz that will not be recorded (discarded or expired). Returns the files written."""
    path = _close(home, pending, event_type, now)
    payload = {"quiz_id": pending["quiz_id"], "kind": pending["kind"], "concept": pending["concept"]}
    return [path] + store.commit(home, state, event_type, payload, now)["dirty"]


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
            item = {"id": qid, "type": q["type"], "prompt": q["prompt"], "learner_answer": answer}
            if keyed is None:
                item["rubric"] = q["rubric"]
            else:
                item["accepted"] = q["blanks"]
                item["misconception"] = keyed["misconception"]
            item["explanation"] = q["explanation"]
            to_judge.append(_without_empty(item))
        elif keyed["verdict"] == "correct":
            auto_correct.append(qid)
        else:
            to_verify.append(_without_empty({
                "id": qid, "type": q["type"], "prompt": q["prompt"],
                "learner_answer": keyed["learner_answer"], "key": keyed["correct_answer"],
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
    cid = pending["concept"]
    quiz = {
        "quiz_id": pending["quiz_id"], "kind": pending["kind"], "concept": cid,
        "title": pending["title"], "date": today.isoformat(),
        "created_at": pending["created_at"], "recorded_at": clock.iso(now),
        "hash": pending["hash"], "felt": felt, "questions": questions,
        "answers": pending["answers"],
        "results": _results(questions, pending["answers"],
                            store.unseal(pending["objective"]), judgements),
    }
    _set_score(quiz)
    if quiz["kind"] == "placement":
        out = _record_placement(home, state, cur, quiz, now)
    else:
        if store.row(state, cid).get("last_quiz") == quiz["quiz_id"]:
            raise EttaError("E_ALREADY_RECORDED",
                            "The quiz %s is already in the learner's record." % quiz["quiz_id"],
                            "Clear the leftover copy with quiz discard; quiz review %s shows the result."
                            % quiz["quiz_id"])
        quiz["before"] = store.row(state, cid)
        was = _snapshot(state, cur, quiz, today)
        out = _grade_and_save(home, state, cur, quiz, was, "quiz_record", now)
    # Last, and only once the result is safely saved.
    out["dirty"].append(_close(home, pending, "recorded", now))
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
    results = quiz["results"]
    total = len(results)
    correct = sum(1 for result in results if result["verdict"] == "correct")
    points = sum(result["score"] for result in results)   # free responses earn part marks
    quiz["score"] = {"correct": correct, "total": total,
                     "percent": int(math.floor(100.0 * points / total + 0.5))}
    quiz["passed"] = correct / total >= C.PASS_FRACTION


def _record_placement(home, state, cur, quiz, now):
    """A placement quiz seeds the learner's starting point; it is not a quiz on any one concept."""
    _refuse_if_placed(state)
    concept_of = {q["id"]: q["concept_id"] for q in quiz["questions"]}
    answers = [{"concept_id": concept_of[result["id"]], "correct": result["verdict"] == "correct"}
               for result in quiz["results"]]
    quiz["review"] = _review(quiz)
    dirty = _save_files(home, quiz)
    placed = placement.apply_result(home, state, cur, answers, now)   # commits
    out = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "score": quiz["score"],
           "review": quiz["review"]}
    out.update(placed)
    out["dirty"] = dirty + placed["dirty"]
    return out


# --- grading a quiz into the learner's state (record and amend) --------------------------

def _snapshot(state, cur, quiz, today):
    """How things stand before this command changes them: what the reply compares against.

    `seeds` are the prerequisites a passed test-out will vouch for; `locked`
    are the concepts that the quiz (or those seeds) could unlock.
    """
    cid = quiz["concept"]
    profile = _profile(state)
    seeds = []
    if quiz["kind"] == "testout" and quiz["passed"]:
        for aid in cur.ancestors(cid):
            row = store.row(state, aid)
            if row["attempts"] == 0 and not row["seeded"]:
                seeds.append(aid)
    locked = []
    for source in [cid] + seeds:
        for did in cur.dependents(source):
            if did not in locked and _status(state, cur, did, today) == "locked":
                locked.append(did)
    return {"mastery": store.row(state, cid)["mastery"],
            "status": session.status(state, cur, cid, today, profile)["status"],
            "level": gamify.level(_xp_total(state))["level"],
            "seeds": seeds, "locked": locked}


def _grade_and_save(home, state, cur, quiz, was, event_type, now):
    """Fold a graded quiz into the learner's state, save it all in one commit, build the reply.

    The concept's row must stand as it did before the quiz; `was` is the
    snapshot the reply is compared against. Shared by `record` and `amend`.
    """
    cid = quiz["concept"]
    today = clock.today(state.get("settings"), now)
    quiz_day = clock.parse_date(quiz["date"])
    profile = _profile(state)

    earned = []
    counted = quiz["passed"] or quiz["kind"] != "testout"   # a failed test-out leaves the concept as it was
    if counted:
        _seed(state, was["seeds"], quiz_day)
        quiz["seeded"] = quiz.get("seeded", []) + was["seeds"]
        quiz["quality"] = _update_row(state, cur, quiz, quiz_day, profile)
        earned = _award_xp(state, cur, quiz, quiz_day, today, profile)
    elif event_type == "quiz_record":
        event_type = "testout_failed"
    gamify.touch_streak(state, quiz_day)
    quiz["after"] = store.row(state, cid)
    quiz["xp"] = quiz.get("xp", []) + earned
    quiz["review"] = _review(quiz)

    # The files go first: if the commit below fails, a stray quiz record is
    # harmless and the pending quiz is still there to be recorded again.
    dirty = _save_files(home, quiz)
    score = quiz["score"]
    payload = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "concept": cid,
               "n_correct": score["correct"], "total": score["total"], "percent": score["percent"],
               "quality": quiz.get("quality"),
               "questions": [_without_empty({"id": result["id"], "verdict": result["verdict"],
                                             "pattern": result["pattern"]})
                             for result in quiz["results"]]}
    saved = store.commit(home, state, event_type, payload, now)

    row = quiz["after"]
    status_now = _status(state, cur, cid, today)
    unlocked = [{"id": did, "title": cur.meta(did)["title"]} for did in was["locked"]
                if _status(state, cur, did, today) == "available"]
    reply = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "concept": _concept_ref(quiz),
             "score": score, "passed": quiz["passed"], "review": quiz["review"],
             "mastery": {"before": _two_places(was["mastery"]), "after": _two_places(row["mastery"]),
                         "status_before": was["status"], "status_after": status_now}}
    if counted:
        reply["schedule"] = {"quality": quiz["quality"], "interval_days": row["interval"],
                             "next_review": row["due"]}
        if was["seeds"]:
            reply["seeded"] = len(was["seeds"])
    reply["xp"] = earned
    level = gamify.level(_xp_total(state))
    if level["level"] != was["level"]:
        reply["level"] = level
    reply["unlocked"] = unlocked
    struggle = session.struggling(state, cur, cid, today, profile)
    if struggle["flag"]:
        reply["struggle"] = struggle
    reply["next_up"] = session.next_up(state, cur, today, profile, exclude=cid)
    reply["say"] = _say(quiz, counted, status_now == "completed", len(was["seeds"]), unlocked, today)
    reply["dirty"] = dirty + saved["dirty"]
    return reply


def _seed(state, seeds, quiz_day):
    """A passed test-out vouches for the prerequisites never started: mark them as placed."""
    due = clock.add_days(quiz_day, C.SEED_REVIEW_DAYS).isoformat()
    for cid in seeds:
        row = store.row(state, cid)
        row.update({"seeded": True, "mastery": max(row["mastery"], C.SEED_MASTERY),
                    "last_correct": quiz_day.isoformat(), "due": due})
        store.set_row(state, cid, row)


def _update_row(state, cur, quiz, quiz_day, profile):
    """The quiz's effect on the concept: window, mastery, ONE schedule update, mistakes.

    Returns the SM-2 quality of the quiz.
    """
    cid = quiz["concept"]
    row = store.row(state, cid)
    is_transfer = {q["id"]: q["is_transfer"] for q in quiz["questions"]}
    right = [result["verdict"] == "correct" for result in quiz["results"]]
    window = row["window"]
    for result, correct in zip(quiz["results"], right):
        window = mastery.push_window(window, correct, is_transfer[result["id"]])
    new_mastery = mastery.composite(window, profile)
    if profile == "exact":
        # The chat has no answer timer, so no latency is passed (never "hard").
        fields, quality = sm2.update_exact(row, right, None, cur.meta(cid)["tier"], quiz_day)
    else:
        fields, quality = sm2.update_etta2(row, quiz["score"]["correct"], quiz["score"]["total"],
                                           quiz.get("felt"), quiz_day, new_mastery)
    row.update(fields)
    row["window"] = window
    row["mastery"] = new_mastery
    row["mistakes"] = (_mistakes(quiz) + row["mistakes"])[:C.MISTAKES_KEPT]
    row["last_quiz"] = quiz["quiz_id"]
    store.set_row(state, cid, row)
    return quality


def _mistakes(quiz):
    """This quiz's wrong answers as stored mistakes, answered ones before blanks."""
    prompt = {q["id"]: q["prompt"] for q in quiz["questions"]}
    wrong = [result for result in quiz["results"] if result["verdict"] != "correct"]
    wrong.sort(key=lambda result: result["learner_answer"] == grading.BLANK)
    return [_without_empty({
        "date": quiz["date"],
        "q": _clip(prompt[result["id"]], MISTAKE_Q_MAX_CHARS),
        "a": _clip(result["learner_answer"], MISTAKE_ANSWER_MAX_CHARS),
        "correct": _clip(result["correct_answer"] or SEE_RUBRIC, MISTAKE_ANSWER_MAX_CHARS),
        "pattern": result["pattern"],
        "note": _clip(result["note"], MISTAKE_NOTE_MAX_CHARS)}) for result in wrong]


def _award_xp(state, cur, quiz, quiz_day, today, profile):
    """XP this quiz earns. Each grant is guarded in the state, so grading again never repeats one."""
    cid = quiz["concept"]
    day = quiz_day.isoformat()
    earned = [gamify.award_once_concept(state, cid, "q", C.QUIZ_XP, "quiz:" + cid)]
    row = store.row(state, cid)
    if quiz["kind"] == "review" and row.get("review_xp_date") != day:
        row["review_xp_date"] = day
        store.set_row(state, cid, row)
        earned.append(gamify.award(state, C.REVIEW_XP, "review:" + cid))
    if row["mastery"] >= C.GATE:
        earned.append(gamify.award_once_concept(state, cid, "m", C.MASTERED_XP, "mastered:" + cid))
        earned.extend(gamify.check_completions(state, cur, cid, today, profile))
    return [grant for grant in earned if grant]


# --- what the learner sees ---------------------------------------------------------------

def review(home, quiz_id):
    """The learner-facing review of a recorded quiz, as it was stored."""
    quiz = store.load_quiz_record(home, quiz_id)
    return _without_empty({"quiz_id": quiz["quiz_id"], "kind": quiz["kind"],
                           "concept": _concept_ref(quiz), "date": quiz["date"],
                           "score": quiz["score"], "passed": quiz["passed"],
                           "review": quiz["review"]})


def _review(quiz):
    """One entry per question. The key's answer appears only for a wrong objective answer."""
    by_id = {q["id"]: q for q in quiz["questions"]}
    entries = []
    for result in quiz["results"]:
        q = by_id[result["id"]]
        wrong = result["verdict"] != "correct"
        entry = {"id": q["id"], "concept_id": q.get("concept_id"), "prompt": q["prompt"],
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
    return paths + [store.write_text(home, report_path, _report(quiz))]


def _report(quiz):
    """The learner's copy of a recorded quiz, as markdown. Every result is a word, never a
    colour or a symbol alone."""
    by_id = {q["id"]: q for q in quiz["questions"]}
    score = "**Score: %d of %d (%d%%)**" % (quiz["score"]["correct"], quiz["score"]["total"],
                                            quiz["score"]["percent"])
    if quiz["kind"] != "placement":
        score += " - " + ("Pass" if quiz["passed"] else "Not a pass yet")
    title = "Quiz: " + quiz["title"] if quiz.get("concept") else quiz["title"]
    parts = ["# " + title,
             "%s \u00b7 %s quiz \u00b7 %s" % (quiz["date"], quiz["kind"], quiz["quiz_id"]),
             score]
    for number, result in enumerate(quiz["results"], start=1):
        q = by_id[result["id"]]
        correct = result["verdict"] == "correct"
        parts.append("## Question %d - %s" % (number, "Correct" if correct else "Incorrect"))
        parts.append(q["prompt"])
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


def _say(quiz, counted, completed, n_seeded, unlocked, today):
    """One or two honest sentences about what the result means, in the learner's terms."""
    title = quiz["title"]
    row = quiz["after"]
    said = "%d of %d" % (quiz["score"]["correct"], quiz["score"]["total"])
    needed = _percent(C.PASS_FRACTION)
    if not counted:
        return ("%s - not enough to test out of %s (%d%% needed). Nothing has changed: it stays "
                "where it was in the course." % (said, title, needed))
    when = _when(row["due"], today)
    if not quiz["passed"]:
        text = ("%s - not a pass yet (%d%% needed). %s comes back for a short review %s."
                % (said, needed, title, when))
    elif completed:
        text = "%s - a pass, and %s is complete. Next review %s." % (said, title, when)
    else:
        is_transfer = {q["id"]: q["is_transfer"] for q in quiz["questions"]}
        missed_transfer = any(result["verdict"] != "correct" and is_transfer[result["id"]]
                              for result in quiz["results"])
        why = " (a missed question that uses the idea in a new setting weighs heavily)" if missed_transfer else ""
        text = ("%s - a pass, but %s is not complete yet: mastery is %.2f and it needs %.2f%s. "
                "It comes back for a short review %s."
                % (said, title, _two_places(row["mastery"]), C.GATE, why, when))
    if n_seeded:
        text += " %d earlier concepts are now marked as placed (not yet verified by a quiz)." % n_seeded
    if unlocked:
        text += " Unlocked: %s." % ", ".join(item["title"] for item in unlocked)
    return text


def _when(due, today):
    days = clock.days_between(today, due)
    if days is None or days <= 0:
        return "today"
    if days == 1:
        return "tomorrow"
    return "in %d days (%s)" % (days, due)


# --- amend -------------------------------------------------------------------------------

def amend(home, state, cur, quiz_id, changes, now):
    """Correct a recorded quiz in the learner's favour and work its effect out again.

    Only the concept's most recent quiz can be amended, each question once.
    XP already given is never taken back; XP the corrected result earns is given.
    """
    quiz = store.load_quiz_record(home, quiz_id)
    cid = quiz.get("concept")
    if not cid:
        raise EttaError("E_AMEND_TOO_LATE", "A placement check cannot be amended.",
                        "If the learner knows a concept placement did not credit, offer a test-out: "
                        "quiz new CONCEPT --kind testout.")
    row = store.row(state, cid)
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
    was = _snapshot(state, cur, quiz, today)
    if not untouched:
        _restore(state, quiz)
    out = _grade_and_save(home, state, cur, quiz, was, "quiz_amend", now)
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


def _restore(state, quiz):
    """Put the concept's row back as it stood before the quiz.

    Kept as they are now, because they are not the quiz's to undo: lesson
    fields, XP award flags, and mistakes noted since (by a project review).
    """
    cid = quiz["concept"]
    row = store.row(state, cid)
    since = [mistake for mistake in row["mistakes"] if mistake not in quiz["after"]["mistakes"]]
    for field in SCHEDULE_FIELDS:
        row[field] = copy.deepcopy(quiz["before"][field])
    row["mistakes"] = since + copy.deepcopy(quiz["before"]["mistakes"])
    store.set_row(state, cid, row)


# --- small helpers -----------------------------------------------------------------------

def _profile(state):
    return (state.get("settings") or {}).get("engine_profile") or C.DEFAULT_PROFILE


def _status(state, cur, cid, today):
    return session.status(state, cur, cid, today, _profile(state))["status"]


def _xp_total(state):
    return (state.get("xp") or {}).get("total") or 0


def _two_places(x):
    """Round half up to two decimals, for display."""
    return math.floor(float(x) * 100 + 0.5) / 100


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
