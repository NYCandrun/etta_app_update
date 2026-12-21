"""The quiz protocol: one quiz at a time, graded only once it is complete.

    [plan ->] new -> (the learner answers) -> submit -> (the tutor verifies and judges) -> record

plan     for a sheet across several concepts (kinds "mixed" and "milestone"):
         the engine chooses the concepts and keeps the plan for `new` to check
new      validates the quiz the tutor wrote, draws its figures, seals its
         answer key in pending/quiz.json and returns only what the learner may see
save     keeps the answers given so far, unchecked, when the learner stops partway
submit   takes the learner's answers to the whole quiz and returns, for the
         tutor's eyes only, what the answer key says about them
record   merges in the tutor's judgments and then, in ONE save, updates each
         concept's mastery, review schedule and mistakes, awards XP and badges,
         and writes the quiz record and a readable report; the pending quiz is
         then deleted (listed under "removed")
status   the quiz in progress       discard  drop it without penalty
review   a recorded quiz again      amend    correct a recorded result, or relabel a mistake

Nothing is graded before `submit` and nothing reaches the learner's record
before `record`, so "no verdicts before the whole quiz is in" is built into
the order of the calls rather than left to good behavior.
"""

import copy
import math
import re

from . import chart, clock
from . import constants as C
from . import gamify, grading, mastery, placement, projects, quizschema, session, sm2, store
from .errors import EttaError

FELT = (None, "ok", "hard")
AMEND_BASES = {"key_error": "the answer key was wrong",
               "equivalent_answer": "the answer was equivalent to the key",
               "regrade": "regraded",
               "repeat": "it repeated an earlier question, so it is left out",
               "not_transfer": "it did not really use the idea in a new setting, so it counts as an "
                               "ordinary question",
               "relabel": "the mistake was relabeled"}
# Bases that only ever lower what a right answer counts for (the "only raise" rule does not
# apply to them), and the basis that changes a mistake's label and nothing else.
LOWERING_BASES = ("repeat", "not_transfer")
RELABEL = "relabel"
SEE_RUBRIC = "(see rubric)"
ELLIPSIS = "\u2026"
QUIZ_IDS_KEPT = 6            # per concept: the newest recorded quizzes on it, for the fresh-questions check
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
          "October", "November", "December")
DATE_WITH_YEAR_AFTER_DAYS = 300   # a date further off than this also names its year
WORD_NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")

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
# Kept by the quiz flow since part 2 ("retries" since the final release, and
# "recent_at_day_start" since the weekly new-topic rule reads the start of the day); a
# record made before then lacks them.
# "quiz_ids" (the newest quizzes on the concept, for the fresh-questions check) since the
# teaching fixes.
TRACKING_FIELDS = ("recent", "completed_on", "retries", "recent_at_day_start", "quiz_ids")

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
        questions, warnings = quizschema.validate(raw, kind, None, _phase_lookup(cur, concept),
                                                  tagged=_taggable(state, cur, concept, kind))
        most = C.QUIZ_KINDS[kind][2]
        if kind == "testout" and cur.kind(concept) == "capstone" and len(questions) < most:
            warnings.append("a pass on a subject's capstone places the whole subject, so ask the "
                            "test-out's full %d questions, sampling every module" % most)
    digest = quizschema.content_hash(questions)
    _refuse_stale(home, state, planned or ([concept] if concept else []), digest, title, questions, today)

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
        if old.get("damaged"):
            warnings.append(DAMAGED_WARNING)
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
           "say": how_to_answer(set(q["type"] for q in questions),
                                (state.get("settings") or {}).get("quiz_style")),
           "dirty": _unique(dirty + saved["dirty"]), "removed": _unique(removed + saved["removed"])}
    if planned:
        out["concepts"] = planned
    if unused is not None:
        out["plan_replaced"] = _plan_summary(unused)
    return out


# How a learner answers each type of question; `how_to_answer` lists those in the quiz.
ANSWER_FORMS = (("multiple_choice", "the letter for a multiple-choice question"),
                ("fill_in_blank", "a number for a fill-in"),
                ("free_response", "your work for a written answer"))


def how_to_answer(types, quiz_style=None):
    """What the learner is told about answering, built from the question types and the
    quiz_style setting only: never from a prompt, an option or the key, so it cannot give
    an answer away, and with no counts or example values."""
    forms = ", ".join(text for qtype, text in ANSWER_FORMS if qtype in types)
    if quiz_style == "one":
        start = "Answer one question per reply, in order"
    else:
        start = "Answer all of them in one reply, numbered to match the questions"
    return ("%s: %s. Working on paper is welcome, and a photo of it is fine. You may leave a question "
            "blank, but a blank counts as wrong." % (start, forms))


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
                        "quiz new CONCEPT --kind %s --file QUIZ.json" % kind)
    title = cur.meta(concept)["title"]
    row = store.row(state, concept)
    attempts = row["attempts"]
    if kind == "testout":
        if attempts > 0:
            raise EttaError("E_ALREADY_ATTEMPTED",
                            "%s has already been quizzed, so there is nothing to test out of." % title,
                            "Use --kind standard (or review).")
        if _count_on(row.get("testouts"), today) >= C.TESTOUTS_PER_DAY:
            raise EttaError("E_TESTOUT_LIMIT",
                            "%s was already tested out of today (%d a day)." % (title, C.TESTOUTS_PER_DAY),
                            "Learn it with a lesson, or test out tomorrow with fresh questions.")
        outside = session.testout_outside(state, cur, concept, today)
        if outside:
            first = outside[0]
            capstone = cur.capstone(first)
            names = [_subject_name(cur, domain) for domain in outside]
            raise EttaError("E_TESTOUT_TOO_FAR",
                            "A test-out on %s would vouch for %s, which the learner does not hold yet; a "
                            "test-out credits only its own subject." % (title, _names(names)),
                            ("Place %s first with its capstone's test-out (quiz new %s --kind testout), "
                             "or teach what comes next in the plan; a preview of %s is not recorded."
                             % (names[0], capstone, title)) if capstone else
                            "Teach what comes next in the plan; a preview of %s is not recorded." % title)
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
                        + session.testout_offer(state, cur, concept, today))
    if kind in ("review", "retry") and attempts == 0:
        raise EttaError("E_NOT_ATTEMPTED",
                        "A %s quiz follows an earlier quiz, and %s has none yet." % (kind, title),
                        "Use --kind standard.")
    # There is no daily limit on quizzes (the owner's decision): a learner who wants to
    # keep going may. The record stays honest without one: every quiz needs fresh
    # questions (_refuse_stale), and a second quiz on the same day never pushes the
    # review out (sm2.update_etta2). After two misses in a row on one day, the brief
    # advises a different angle, a break or another topic, and leaves the choice to the
    # learner. Test-outs keep their daily limit above: a guessed pass would credit whole
    # stretches of the curriculum.
    return title


def _count_on(stored, today):
    """n of a {"date", "n"} counter kept on a row, for the day `today`; 0 on another day."""
    day = today.isoformat() if hasattr(today, "isoformat") else str(today)
    if isinstance(stored, dict) and stored.get("date") == day:
        n = stored.get("n")
        if isinstance(n, int) and not isinstance(n, bool) and n > 0:
            return n
    return 0


def _refuse_stale(home, state, concepts, digest, title, questions=(), today=None):
    """Questions the learner has already seen answered are refused, the whole set or any one
    of them: the review of the earlier quiz showed the learner its answers.

    Earlier means, for each of these concepts: the recorded quizzes in its `quiz_ids` (the
    last QUIZ_IDS_KEPT that touched it: standard, review, retry, check and test-out quizzes,
    and mixed and milestone shares), its last test-out, and, since there is no daily limit
    on quizzes, every quiz on it recorded on the learner's local `today`. A row saved
    before `quiz_ids` was kept is read from its last quiz and last test-out, as before.

    A question is refused when it matches an earlier one word for word
    (quizschema.question_fingerprints), or when only its wording changed: the same numbers
    or options and the same answer (quizschema.loose_fingerprints). The message names the
    earlier quiz by its own title and date."""
    wanted = set(concepts)
    ids = []
    for cid in concepts:
        row = store.row(state, cid)
        kept = row.get("quiz_ids")
        recorded = list(kept) if isinstance(kept, list) else [row.get("last_quiz")]
        ids.extend((quiz_id, True) for quiz_id in recorded + [row.get("last_testout")])
    if today is not None and wanted:
        ids.extend((quiz_id, False) for quiz_id in store.quiz_ids_on(home, today))
    seen, exact, loose = set(), {}, {}
    for quiz_id, known in ids:
        if not isinstance(quiz_id, str) or not quiz_id or quiz_id in seen:
            continue
        old = _recorded(home, quiz_id)
        if not known and not (wanted & ({old.get("concept")} | set(old.get("concepts") or []))):
            continue        # another concept's quiz today
        seen.add(quiz_id)
        if not old:
            continue        # its record is lost: nothing to compare with
        source = _quiz_name(old)
        if old.get("hash") == digest:
            raise EttaError("E_STALE_QUIZ",
                            "These are the same questions as the %s." % source,
                            "Write fresh questions: the review of that quiz showed the learner those answers.")
        earlier = [q for q in old.get("questions") or [] if isinstance(q, dict)]
        for mark in quizschema.question_fingerprints(earlier):
            exact.setdefault(mark, source)
        for mark in quizschema.loose_fingerprints(earlier):
            if mark:
                loose.setdefault(mark, source)
    if not exact and not loose:
        return
    found = []
    for q, mark, near in zip(questions, quizschema.question_fingerprints(questions),
                             quizschema.loose_fingerprints(questions)):
        if mark in exact:
            found.append("%s repeats a question word for word from the %s." % (q["id"], exact[mark]))
        elif near and near in loose:
            found.append("%s copies a question from the %s under new wording (same numbers or options, "
                         "same answer): write a new problem, not new wording." % (q["id"], loose[near]))
    if found:
        raise EttaError("E_STALE_QUIZ", " ".join(found),
                        "Write fresh questions in their place (new numbers or a new setting): the "
                        "review of that quiz showed the learner those answers.")


def _quiz_name(record):
    """A recorded quiz as a message names it: "Distance and Midpoint quiz of 2027-01-05",
    "Distance and Midpoint test-out of ...", "Mixed review of ..."."""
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
    if store.pending_damaged(home):
        return dict(DAMAGED)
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
    saved = _saved_answers(pending) if answers is None else {}
    out = {"pending": True, "quiz_id": pending["quiz_id"], "kind": pending["kind"],
           "concept": _concept_ref(pending), "title": pending.get("title"),
           "age_hours": _age_hours(pending, now),
           "phase": "awaiting_answers" if answers is None else "awaiting_judgment",
           "questions": pending["public"],
           "answered": [q["id"] for q in pending["public"] if (answers or saved).get(q["id"])]}
    if saved:
        # The learner's own words, as saved: never the key, never a verdict.
        out["saved_answers"] = {q["id"]: saved[q["id"]] for q in pending["public"] if q["id"] in saved}
    if pending.get("concepts"):
        out["concepts"] = list(pending["concepts"])
    if answers is not None:
        out["next_step"] = RESUME_HINT
    return out


def _saved_answers(pending):
    """The answers `save` kept for a quiz not yet submitted ({question id: text})."""
    saved = pending.get("saved_answers")
    return dict(saved) if isinstance(saved, dict) else {}


def discard(home, state, now):
    """Drop the quiz in progress, and its figures. Nothing about any concept changes.

    Refused once the learner's answers are in (E_ANSWERS_IN): the measurement has been
    taken and the tutor has seen it, so it is recorded, whatever it shows. A leftover
    copy of a quiz already in the record, and a pending file too damaged to read, can
    always be discarded.
    """
    if store.pending_damaged(home):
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


# What `quiz status` says about a pending file that cannot be read.
DAMAGED = {"pending": True, "damaged": True, "quiz_id": None, "phase": "damaged",
           "next_step": ("The quiz in progress cannot be read: its file is damaged, so its questions and "
                         "any answers are lost. Tell the learner, then run quiz discard (quiz new also "
                         "clears it).")}


def _in_record(home, state, pending):
    """True when this quiz is already in the learner's record (what is left is a stray copy)."""
    if not _recorded(home, pending["quiz_id"]):
        return False
    if pending.get("kind") == "placement":
        return placement.placed(state)
    concepts = list(pending.get("concepts") or []) + ([pending["concept"]] if pending.get("concept") else [])
    return any(store.row(state, cid).get("last_quiz") == pending["quiz_id"]
               or store.row(state, cid).get("last_testout") == pending["quiz_id"] for cid in concepts)


def _pending(home):
    """The quiz in progress, or None. A stored plan, or a part 1 closed marker, is not a quiz."""
    pending = store.read_pending(home)
    if pending is None or not pending.get("sealed"):
        return None
    return pending


def _live_or_expired(home, now):
    """The expired quiz that a new start replaces, or None; a live one is refused.
    A pending file too damaged to read is replaced too (DAMAGED_OLD)."""
    if store.pending_damaged(home):
        return dict(DAMAGED_OLD)
    old = _pending(home)
    if old is not None and not _expired(old, now):
        raise EttaError("E_QUIZ_PENDING",
                        "A quiz is already in progress (%s, started %s hours ago)."
                        % (old["quiz_id"], _age_hours(old, now)),
                        "Finish it (quiz status shows it again) or drop it with quiz discard.")
    return old


def _open(home, now):
    if store.pending_damaged(home):
        raise EttaError("E_PENDING_CORRUPT",
                        "The quiz in progress cannot be read: its file is damaged, so its questions and "
                        "any answers are lost.",
                        "Tell the learner their answers were lost, then run quiz discard and write a fresh quiz.")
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


DAMAGED_WARNING = ("the quiz in progress could not be read (its file was damaged) and was replaced; "
                   "its questions and any answers are lost, so tell the learner")
# The stand-in for a damaged pending file that a new quiz or plan replaces.
DAMAGED_OLD = {"quiz_id": None, "kind": None, "concept": None, "damaged": True}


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
    if pending.get("damaged"):
        payload["damaged"] = True
    return store.commit(home, state, event_type, payload, now)


def _expired(pending, now):
    """True once a quiz still waiting for answers has sat untouched for the TTL.

    A quiz whose answers are in never expires: they were all given in one sitting, so
    the measurement is fair whenever it is graded, and a quiz the learner sat is never
    thrown away. It waits for `quiz record`."""
    if pending.get("damaged"):
        return True
    if pending.get("answers") is not None:
        return False
    hours = _hours_since(pending.get("created_at"), now)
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


# --- save --------------------------------------------------------------------------------

def save(home, state, answers, now):
    """Keep the answers the learner has given so far, when they stop partway through a quiz.

    Nothing is checked against the key and nothing is graded: the answers wait in the open
    quiz for `submit`, which starts from them. An answer for a question already saved
    replaces the earlier one; an empty answer saves nothing. Saving does not extend the
    PENDING_QUIZ_TTL_HOURS, and `discard` still drops the quiz, saved answers and all.
    Refused once the answers are submitted (E_ANSWERS_IN), and on an expired or damaged quiz.
    """
    pending = _open(home, now)
    if pending.get("answers") is not None:
        raise EttaError("E_ANSWERS_IN",
                        "The learner's answers to %s are already submitted, so there is nothing to save."
                        % pending["quiz_id"],
                        "quiz submit with a file replaces the answers; otherwise judge them and call "
                        "quiz record.")
    public = pending["public"]
    if isinstance(answers, dict) and isinstance(answers.get("answers"), dict):
        answers = answers["answers"]
    given = _by_question(answers, public, "answers")
    kept = _saved_answers(pending)
    added = []
    for q in public:
        if q["id"] in given:
            text = _answer_text(q["id"], given[q["id"]])
            if text:
                kept[q["id"]] = text
                added.append(q["id"])
    pending["saved_answers"] = kept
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
    answers.
    """
    pending = _open(home, now)
    questions = store.unseal(pending["sealed"])
    saved = _saved_answers(pending) if pending.get("answers") is None else {}
    given = _answers(answers, questions, blank_rest, saved)
    objective = {q["id"]: grading.grade_objective(q, given[q["id"]]) for q in questions}
    pending["answers"] = given
    pending.pop("saved_answers", None)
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


def _answers(obj, questions, blank_rest, saved=None):
    """{question id: answer text} for every question, from an answers file laid over the
    answers saved earlier (`saved`)."""
    if isinstance(obj, dict) and isinstance(obj.get("answers"), dict):
        obj = obj["answers"]
    given = dict(saved or {})
    given.update(_by_question(obj, questions, "answers"))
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
                # A known wrong answer the checker recognized, even in a form it cannot read.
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

def record(home, state, cur, judgments, felt, now):
    """Grade the submitted quiz for good and save everything it changes, in one commit."""
    pending = _submitted(home, now)
    judgments, felt = _judgments(judgments, felt)
    questions = store.unseal(pending["sealed"])
    today = clock.today(state.get("settings"), now)
    quiz = {
        "quiz_id": pending["quiz_id"], "kind": pending["kind"], "concept": pending["concept"],
        "title": pending["title"], "date": today.isoformat(),
        "created_at": pending["created_at"], "recorded_at": clock.iso(now),
        "hash": pending["hash"], "felt": felt, "questions": questions,
        "answers": pending["answers"],
        "results": _results(questions, pending["answers"],
                            store.unseal(pending["objective"]), judgments),
    }
    if pending.get("concepts"):
        quiz["concepts"] = list(pending["concepts"])
    _refuse_empty(quiz, "E_BAD_JUDGMENT")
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
        raise EttaError("E_BAD_FELT", "felt must be \"hard\" or \"ok\", not %r." % (felt,),
                        "Leave it out unless the learner said how the quiz felt.")
    return obj, felt


def _results(questions, answers, objective, judgments):
    """One final result per question, in question order: the key's verdict with the tutor's
    judgment merged in, plus what the learner wrote and what the key holds."""
    judged = _by_question(judgments, questions, "judgments")
    problems = [grading.judgment_problem(q, objective[q["id"]], judged.get(q["id"]))
                for q in questions]
    problems = [problem for problem in problems if problem]
    if problems:
        raise EttaError("E_MISSING_JUDGMENT", "; ".join(problems) + ".",
                        "Add these to the judgments file and call quiz record again.")
    results = []
    for q in questions:
        keyed = objective[q["id"]]          # None for a free response that was answered
        result = grading.apply_judgment(q, keyed, judged.get(q["id"]))
        result["id"] = q["id"]
        result["learner_answer"] = keyed["learner_answer"] if keyed else answers[q["id"]]
        result["correct_answer"] = keyed["correct_answer"] if keyed else None
        results.append(result)
    return results


def _refuse_empty(quiz, code):
    """A quiz (or a sheet's share) whose every question was set aside leaves nothing to
    record; and a placement check has no earlier quiz to repeat or transfer to judge."""
    marked = [result["id"] for result in quiz["results"]
              if result.get("set_aside") or result.get("not_transfer")]
    if quiz["kind"] == "placement" and marked:
        raise EttaError(code, "%s: a placement check takes no \"set_aside\" or \"not_transfer\"." % _names(marked),
                        "Remove them and call the command again.")
    for cid in _touched(quiz) or [None]:
        if not _pairs(quiz, cid):
            where = (" on %s" % cid) if cid and quiz["kind"] in SHEET_KINDS else ""
            raise EttaError(code, "Every question%s was set aside, so nothing would be left to record." % where,
                            "Set aside only the questions that repeated an earlier quiz; a quiz that was "
                            "all repeats is better discarded and written again before it is answered.")


def _set_score(quiz):
    quiz["score"] = _score(_pairs(quiz))
    quiz["passed"] = quiz["score"]["correct"] / quiz["score"]["total"] >= C.PASS_FRACTION


def _score(pairs):
    """{"correct", "total", "percent"}, and "partial_credit" when a written answer earned part of
    its credit. The percent is on the pass's scale: answers counted right out of the total.
    Partial credit on written answers is listed, never added in.

    `pairs` are (question, result) pairs, in question order; partial_credit is a list of
    {"question": its number in the quiz, "score", "counted": "right" or "wrong"}."""
    total = len(pairs)
    correct = sum(1 for _q, result in pairs if result["verdict"] == "correct")
    out = {"correct": correct, "total": total,
           "percent": int(math.floor(100.0 * correct / total + 0.5)) if total else 0}
    part = [{"question": _number(result["id"]), "score": result["score"],
             "counted": "right" if result["verdict"] == "correct" else "wrong"}
            for _q, result in pairs if result["score"] is not None and 0 < result["score"] < 1]
    if part:
        out["partial_credit"] = part
    return out


def _number(qid):
    """A question's number in its quiz: "q10" is 10."""
    digits = "".join(ch for ch in str(qid) if ch.isdigit())
    return int(digits) if digits else 0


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


def _pairs(quiz, cid=None, every=False):
    """(question, result) pairs in question order; with `cid`, only that concept's on a sheet.

    A question set aside at grading or by an amendment (it repeated an earlier question,
    so the learner had seen its answer) counts for nothing: it is left out of the score,
    the pass, the window, the schedule and the mistakes. `every` keeps it, for the
    review and the report, which list every question."""
    by_id = {q["id"]: q for q in quiz["questions"]}
    pairs = [(by_id[result["id"]], result) for result in quiz["results"]
             if every or not result.get("set_aside")]
    if cid is not None and quiz["kind"] in SHEET_KINDS:
        pairs = [(q, result) for q, result in pairs if q.get("concept_id") == cid]
    return pairs


def _as_transfer(q, result):
    """Does this answer count as one in a new setting? Not when the tutor judged that the
    question did not really use the idea in a new setting ("not_transfer")."""
    return bool(q["is_transfer"]) and not result.get("not_transfer")


def _passed_on(quiz, cid):
    """Did the learner pass this concept's part of the quiz? On a mixed sheet a concept's
    share is judged by sm2.share_passed (one slip in three or more questions passes)."""
    score = _score(_pairs(quiz, cid))
    if score["total"] <= 0:
        return False
    if quiz["kind"] == "mixed":
        return sm2.share_passed(score["correct"], score["total"])
    return score["correct"] / score["total"] >= C.PASS_FRACTION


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
            # A test-out vouches for its own subject only (quiz new refuses one that rests
            # on another subject the learner does not hold).
            if row["attempts"] == 0 and not row["seeded"] and cur.domain(aid) == cur.domain(cid):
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
    left = _left_for_later(cur, quiz) if counted and kind == "testout" else None
    if counted:
        _seed(state, was["seeds"], quiz_day, quiz["quiz_id"])
        quiz["seeded"] = quiz.get("seeded", []) + was["seeds"]
        for cid in cids:
            if left and cid in left["ids"]:
                continue        # a capstone resting on a later subject: not credited, not quizzed
            _part(quiz, cid)["quality"] = _update_concept(state, cur, quiz, cid, quiz_day)
        if kind == "testout":
            credited = _credit(state, cur, quiz, was["seeds"], quiz_day)
            _finish_onboarding(state, quiz, credited)
        if kind == "milestone" and first:
            _count_milestone(state, quiz_day)
        earned = _award_xp(state, cur, quiz, cids, quiz_day, today, first)
    else:
        _note_failed_testout(state, cur, quiz, cids, quiz_day, first)
        if first:
            event_type = "testout_failed"
    _keep_tagged_mistakes(state, quiz)
    gamify.touch_streak(state, quiz_day)
    for cid in cids:
        _part(quiz, cid)["after"] = store.row(state, cid)
    quiz["xp"] = quiz.get("xp", []) + earned
    badges = gamify.check_badges(state, cur, today,
                                 event={"kind": kind, "percent": quiz["score"]["percent"]})
    quiz["badges"] = quiz.get("badges", []) + [badge["id"] for badge in badges]
    quiz["review"] = _review(quiz)

    # For a record the files go first: if the commit below fails, a stray quiz
    # record is harmless and the pending quiz is still there to be recorded again.
    # An amend is the other way round: the record file is what says a question was
    # amended, so it is written only once the commit has succeeded, and a failed
    # amend can simply be repeated.
    dirty = _save_files(home, quiz) if first else []
    score = quiz["score"]
    payload = {"quiz_id": quiz["quiz_id"], "kind": kind, "concept": quiz.get("concept"),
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
        # The append-only log keeps why a result went up, not only that it did.
        payload["amended"] = {qid: {"basis": change["basis"], "was": change["was"]}
                              for qid, change in quiz["amended"].items()}
    saved = store.commit(home, state, event_type, payload, now)
    if not first:
        dirty = _save_files(home, quiz)

    reply = _reply(state, cur, quiz, was, cids, counted, earned, credited, badges, today)
    reply["dirty"] = dirty + saved["dirty"]
    reply["removed"] = saved["removed"]
    return reply


def _note_failed_testout(state, cur, quiz, cids, quiz_day, first):
    """A failed test-out changes nothing about where the concept stands, but what it showed
    is kept: the diagnosed mistakes go on the concept's row (on a capstone's test-out, a
    question that names the concept it tests puts its mistake on that concept, by
    _keep_tagged_mistakes, and the rest stay in the quiz record), and the row counts the
    day's test-outs and remembers this one, in `last_testout` and `quiz_ids`, so its
    questions are not served again."""
    for cid in cids:
        row = store.row(state, cid)
        if first:
            row["testouts"] = {"date": quiz["date"], "n": _count_on(row.get("testouts"), quiz["date"]) + 1}
            row["last_testout"] = quiz["quiz_id"]
            row["quiz_ids"] = _with_quiz(row, quiz["quiz_id"])
        if cur.kind(cid) != "capstone":
            row["mistakes"] = store.merge_mistakes(_mistakes(quiz, _own(quiz, cid)), row["mistakes"])
        store.set_row(state, cid, row)


def _with_quiz(row, quiz_id):
    """The row's `quiz_ids` with this quiz put first: the newest QUIZ_IDS_KEPT quizzes on the
    concept, which quiz new checks a new quiz against. A row from before the list was kept
    starts it from its last quiz and last test-out."""
    earlier = row.get("quiz_ids")
    if not isinstance(earlier, list):
        earlier = [row.get("last_quiz"), row.get("last_testout")]
    ids = [quiz_id] + [qid for qid in earlier if isinstance(qid, str) and qid and qid != quiz_id]
    return ids[:QUIZ_IDS_KEPT]


def _own(quiz, cid, pairs=None):
    """The (question, result) pairs of a quiz that are about `cid` itself: on a capstone's
    test-out, a question that names another concept (its concept_id) is that concept's."""
    pairs = _pairs(quiz, cid) if pairs is None else pairs
    return [(q, result) for q, result in pairs if q.get("concept_id") in (None, cid)]


def _keep_tagged_mistakes(state, quiz):
    """On a capstone's test-out a question may name the concept it tests (its concept_id).
    Each wrong answer on such a question is kept as a mistake on that concept, pass or fail,
    so the concept's next lesson or quiz can start from it. quiz["tagged"] keeps each such
    concept's mistakes before and after, so an amendment can take them back."""
    if quiz["kind"] in SHEET_KINDS:
        return
    own = quiz.get("concept")
    by_concept = {}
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


def _take_back_tagged_mistakes(state, quiz):
    """Undo _keep_tagged_mistakes before an amended quiz is graded again; mistakes noted on
    those concepts since are kept."""
    for cid, part in (quiz.get("tagged") or {}).items():
        _restore_mistakes_of(state, cid, part)


def _finish_onboarding(state, quiz, credited):
    """A test-out passed before placement places the learner as a placement would, so it
    finishes onboarding: placement counts as skipped, and can still be taken later to add
    more. The record says which test-out did it."""
    if (state.get("onboarding") or {}).get("complete"):
        return
    state["onboarding"] = {"complete": True, "placement": {
        "date": quiz["date"], "correct": 0, "total": 0, "passed": [], "rung": 0,
        "seeded": int((credited or {}).get("n") or 0), "skipped": True,
        "by_testout": quiz["quiz_id"]}}


def _left_for_later(cur, quiz):
    """For a test-out on a subject's capstone: what the pass does not credit because it rests
    on a later subject ({"ids", "titles", "waits_for"}), or None."""
    cid = quiz.get("concept")
    if not cid or cur.kind(cid) != "capstone":
        return None
    left = placement.subject_left_out(cur, cid)
    return left if left["ids"] else None


def _seed(state, seeds, quiz_day, quiz_id):
    """A passed test-out vouches for the prerequisites never started: mark them as placed,
    by this test-out (`seeded_by` is its quiz id)."""
    due = clock.add_days(quiz_day, C.SEED_REVIEW_DAYS).isoformat()
    for cid in seeds:
        row = store.row(state, cid)
        row.update({"seeded": True, "seeded_by": quiz_id, "mastery": max(row["mastery"], C.SEED_MASTERY),
                    "last_correct": quiz_day.isoformat(), "due": due})
        store.set_row(state, cid, row)


def _credit(state, cur, quiz, seeds, quiz_day):
    """What a passed test-out placed as unverified: {"n", "by_domain"}. On a subject's
    capstone, the whole subject and everything beneath it (placement.credit_subject)."""
    cid = quiz["concept"]
    if cur.kind(cid) == "capstone":
        ids = placement.subject_credit_ids(state, cur, cid)
        got = placement.credit_subject(state, cur, cid, quiz_day)
        for sid in ids:
            # Which test-out placed it, so a later check can say so.
            row = store.row(state, sid)
            if row.get("seeded"):
                row["seeded_by"] = quiz["quiz_id"]
                store.set_row(state, sid, row)
        quiz["subject_credit"] = cur.domain(cid)
        left = placement.subject_left_out(cur, cid)
        if left["ids"]:
            quiz["left_for_later"] = left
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
    # A second quiz on this concept the same day (or any retry) uses up the retry the plan
    # offers today (RETRIES_OFFERED_PER_DAY); it never stops another quiz.
    repeat = quiz["kind"] == "retry" or row.get("last_attempt") == quiz["date"]
    # Completed by an earlier quiz (a row from before quizzes kept the date): the day
    # it was completed is not known, so none is made up.
    done_before = row["attempts"] > 0 and _status(state, cur, cid, quiz_day) == "completed"
    mine = _pairs(quiz, cid)
    right = [result["verdict"] == "correct" for _q, result in mine]
    window = row["window"]
    for (q, result), correct in zip(mine, right):
        window = mastery.push_window(window, correct, _as_transfer(q, result))
    new_mastery = mastery.composite(window)
    if quiz["kind"] == "milestone":
        fields, quality = _milestone_schedule(row, all(right), quiz_day)
    else:
        fields, quality = sm2.update_etta2(row, sum(right), len(right), quiz.get("felt"),
                                           quiz_day, new_mastery, share=quiz["kind"] == "mixed")
    row.update(fields)
    row["window"] = window
    row["mastery"] = new_mastery
    row["mistakes"] = store.merge_mistakes(_mistakes(quiz, _own(quiz, cid, mine)), row["mistakes"])
    entry = {"date": quiz["date"], "kind": quiz["kind"], "percent": _score(mine)["percent"],
             "quiz_id": quiz["quiz_id"]}
    if quiz["kind"] != "milestone":
        # The passing score's verdict, which the percent alone cannot always tell (a mixed
        # sheet's share may pass with one slip); the plan and the brief read it to decide
        # on a refresh. A milestone's two questions are not a pass or a fail.
        entry["passed"] = _passed_on(quiz, cid)
    session.push_recent(row, entry)
    if repeat:
        # Counted on the row itself, so the retry offer never depends on how
        # many quizzes `recent` still remembers.
        row["retries"] = session.count_retry(row.get("retries"), quiz["date"])
    row["quiz_ids"] = _with_quiz(row, quiz["quiz_id"])   # before last_quiz, which it may start from
    row["last_quiz"] = quiz["quiz_id"]
    store.set_row(state, cid, row)
    if (not row.get("completed_on") and not done_before
            and _status(state, cur, cid, quiz_day) == "completed"):
        row["completed_on"] = quiz["date"]
        store.set_row(state, cid, row)
    return quality


def _milestone_schedule(row, all_right, quiz_day):
    """The milestone rule: it nudges the schedule in proportion and never pushes a review out.

    All right: ease up by MILESTONE_EASE_UP (capped), the due date unchanged.
    Anything wrong (one wrong answer in two is weak evidence, so this is a slip, not a
    reset): ease down by MILESTONE_EASE_DOWN (floored), and the interval multiplied by
    MILESTONE_SLIP_INTERVAL_FACTOR (halved, never below INTERVAL_MIN). The review comes
    that many days after the milestone, or sooner if it was already due sooner, and
    never before tomorrow, since the milestone has just asked about it.
    Attempts and streak are left alone; the dates record the sitting.
    """
    day = quiz_day.isoformat()
    if all_right:
        return {"ease": min(C.EASE_MAX, row["ease"] + C.MILESTONE_EASE_UP),
                "last_attempt": day, "last_correct": day}, "held"
    held = row.get("interval") or C.INTERVAL_MIN
    interval = max(C.INTERVAL_MIN, int(held * C.MILESTONE_SLIP_INTERVAL_FACTOR))
    due = clock.add_days(quiz_day, interval)
    was_due = clock.parse_date(row.get("due"))
    if was_due is not None and was_due < due:
        due = max(was_due, clock.add_days(quiz_day, C.INTERVAL_MIN))
    return {"ease": max(C.EASE_MIN, row["ease"] - C.MILESTONE_EASE_DOWN),
            "interval": interval, "due": due.isoformat(), "last_attempt": day}, "slipped"


def _mistakes(quiz, pairs):
    """These wrong answers as stored mistakes, answered ones before blanks, transfer misses first."""
    wrong = [(q, result) for q, result in pairs if result["verdict"] != "correct"]
    # Answered before blank; among them a transfer miss first (store.merge_mistakes keeps
    # the first example of a pattern).
    wrong.sort(key=lambda pair: (pair[1]["learner_answer"] == grading.BLANK, not _as_transfer(*pair)))
    return [_without_empty({
        "date": quiz["date"],
        "q": _clip(q["prompt"], MISTAKE_Q_MAX_CHARS),
        "a": _clip(result["learner_answer"], MISTAKE_ANSWER_MAX_CHARS),
        "correct": _clip(result["correct_answer"] or SEE_RUBRIC, MISTAKE_ANSWER_MAX_CHARS),
        "pattern": result["pattern"],
        "note": _clip(result["note"], MISTAKE_NOTE_MAX_CHARS),
        "transfer": _as_transfer(q, result)}) for q, result in wrong]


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
             "review": _brief_review(quiz)}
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
    reply.update(today_minutes(state, today))
    if quiz["kind"] in SHEET_KINDS:
        text = _say_sheet(quiz, outcomes, today, reply.get("milestone"))
    else:
        text = _say(state, cur, quiz, outcomes[0], counted, credited, reply.get("relocked", []),
                    reply.get("next_up"), was, today)
    reply["say"] = text + _say_news(reply)
    return reply


def today_minutes(state, today):
    """{"minutes_today", "goal_met"}: about how long the learner has studied today, and
    whether that reaches the daily goal (then next_up is for next time, or now by choice)."""
    minutes = store.minutes_on(state, today.isoformat() if hasattr(today, "isoformat") else today)
    goal = int((state.get("settings") or {}).get("daily_goal_minutes") or C.GOAL_DEFAULT)
    return {"minutes_today": minutes, "goal_met": minutes >= goal}


def _outcome(state, cur, quiz, was, cid, now_status, counted, today):
    """Where one concept stands after the quiz: mastery, schedule, gate, retry, outlook,
    struggle."""
    row = store.row(state, cid)
    pairs = _pairs(quiz, cid)
    status_before, status_after = was["statuses"].get(cid), now_status[cid]
    cleared = status_after == "completed"
    before_row = was["rows"][cid]
    out = {"id": cid, "title": cur.meta(cid)["title"], "score": _score(pairs),
           "passed": _passed_on(quiz, cid) if quiz["kind"] in SHEET_KINDS else quiz["passed"],
           "mastery": {"before": _shown(before_row["mastery"], status_before == "completed"),
                       "after": _shown(row["mastery"], cleared),
                       "status_before": status_before, "status_after": status_after}}
    if counted:
        out["mastery"]["why"] = _mastery_why(quiz, cid, before_row, row, status_before == "completed",
                                             cleared, pairs)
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
    look = mastery.outlook(row["window"], cleared) if counted and not cleared else None
    if look is not None:
        out["outlook"] = look
    out["retry"] = _retry(state, row, cid, cleared, today, quiz, pairs, look)
    struggle = session.struggling(state, cur, cid, today)
    if struggle["flag"]:
        out["struggle"] = struggle
    if counted and session.missed_twice_today(row, today):
        out["missed_twice_today"] = True
    return out


def _retry(state, row, cid, cleared, today, quiz, pairs, look):
    """The short retry: {"available", "n", "n_transfer", "needs_transfer", "can_complete"},
    and "best" while the concept is not complete.

    From mastery.outlook: n and n_transfer are the fewest questions in a new setting a
    perfect retry needs to complete the concept (four questions if that can do it, else
    five); when no retry can complete it today, the retry is practice of four questions,
    one of them in a new setting. "best" is the mastery a perfect retry of that mix gives."""
    out = {"available": _retry_available(state, row, cid, cleared, today, quiz),
           "n": C.QUIZ_KINDS["retry"][0], "n_transfer": 0, "needs_transfer": False, "can_complete": False}
    if look is not None:
        out.update({"n": look["retry"]["n"], "n_transfer": look["retry"]["n_transfer"],
                    "needs_transfer": look["retry"]["n_transfer"] >= 1,
                    "can_complete": look["retry"]["completes"], "best": look["retry"]["best"]})
    return out


def _retry_available(state, row, cid, cleared, today, quiz):
    """A short retry is offered: quizzed, not completed, and today's offered retry not yet
    taken. An offer, not a limit: the learner may always quiz again. Never after a check
    that did not hold up: that concept needs a lesson, not another quiz."""
    if row["attempts"] <= 0 or cleared or quiz["kind"] == "check":
        return False
    return session.retries_today(state, cid, today) < C.RETRIES_OFFERED_PER_DAY


def _mastery_why(quiz, cid, before_row, row, was_complete, cleared, pairs):
    """One sentence on why mastery moved as it did: what the quiz added to the last
    WINDOW answers and what dropped out of them. After an amendment, `before_row` is the
    row as the first grading left it, and the sentence says the correction replaced it."""
    added = len(pairs)
    added_right = sum(1 for _q, result in pairs if result["verdict"] == "correct")
    old = list((_part(quiz, cid).get("before") or before_row)["window"])[-C.WINDOW:]
    new = list(row["window"])[-C.WINDOW:]
    dropped = max(0, len(old) + added - len(new))
    before = mastery.percent_shown(before_row["mastery"], was_complete)
    after = mastery.percent_shown(row["mastery"], cleared)
    if quiz.get("amended"):
        return ("With the correction, this quiz counts %d answers (%d right), so mastery %s." % (
            added, added_right, _moved(before, after)))
    if not old:
        source = "an estimate from placement" if before_row.get("seeded") else "not yet measured"
        return ("Mastery was %s; these are your first %d answers on it (%d right), so it is now %d%%."
                % (source, added, added_right, after))
    moved = _moved(before, after)
    if dropped:
        left_right = sum(1 for answer in old[:dropped] if answer & mastery.CORRECT_BIT)
        return ("This quiz added %d answers (%d right) and %d older answers left your last %d (%d right), "
                "so mastery %s." % (added, added_right, dropped, C.WINDOW, left_right, moved))
    reason = ""
    if after < before and any(_as_transfer(q, r) and r["verdict"] != "correct" for q, r in pairs):
        reason = ("; the missed question in a new setting counts again in the quarter of mastery "
                  "that is about new settings")
    return ("This quiz added %d answers (%d right). Nothing has dropped out of your last %d yet%s, "
            "so mastery %s." % (added, added_right, C.WINDOW, reason, moved))


def _moved(before, after):
    """"rose from 71% to 73%", "fell from ...", or "stayed at 73%" (whole percents)."""
    if after > before:
        return "rose from %d%% to %d%%" % (before, after)
    if after < before:
        return "fell from %d%% to %d%%" % (before, after)
    return "stayed at %d%%" % after


def _gate_why(row, counted):
    """One short sentence on why the concept is not complete yet."""
    if not counted:
        return "The test-out was not passed, so nothing about it has changed."
    return "Mastery is %d%%, and %d%% completes the topic: %s." % (
        mastery.percent_shown(row["mastery"], False), _percent(C.GATE), _why_phrase(row))


def _why_phrase(row):
    window = list(row["window"])[-C.WINDOW:]
    n = len(window)
    right = sum(1 for answer in window if answer & mastery.CORRECT_BIT)
    if n < C.MIN_EVIDENCE_ROWS:
        return ("it rests on %d answers so far, and it takes %d before it can count as complete"
                % (n, C.MIN_EVIDENCE_ROWS))
    transfer = [answer for answer in window if answer & mastery.TRANSFER_BIT]
    transfer_right = sum(1 for answer in transfer if answer & mastery.CORRECT_BIT)
    counts = "it counts your recent answers on it across quizzes, and %d of the last %d were right" % (right, n)
    if n and len(transfer) >= C.MIN_TRANSFER_ROWS and transfer_right / len(transfer) < right / n:
        return ("%s; questions that use the idea in a new setting are where it slips (%d of the last %d right)"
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


def _say(state, cur, quiz, outcome, counted, credited, relocked, next_item, was, today):
    """One or two honest sentences about what the result means, in the learner's terms.

    True to the gate: a pass that does not complete the concept says why and
    offers the short retry now or the review when it comes back."""
    title = quiz["title"]
    said = _score_said(quiz["score"])
    needed = _percent(C.PASS_FRACTION)
    if not counted:
        return ("%s - not enough to test out of %s (%d%% needed). Nothing has changed: it stays "
                "where it was in the course." % (said, title, needed))
    back = _comes_back(title, outcome["schedule"]["next_review"], today)
    gate = outcome["gate"]
    if quiz["kind"] == "check":
        return _say_check(state, cur, quiz, outcome, said, relocked, next_item, was, today)
    if quiz.get("left_for_later") and quiz["passed"]:
        return _say_left_for_later(cur, quiz, said, credited)
    later = _retry_offer(title, outcome["retry"], _when(outcome["schedule"]["next_review"], today))
    if not quiz["passed"]:
        text = "%s, under the %d%% passing score for one quiz." % (said, needed)
        if gate["cleared"]:
            text += " %s stays complete: its mastery is %d%%." % (
                title, mastery.percent_shown(gate["mastery"], True))
        else:
            text += " The topic completes when its mastery reaches %d%%; it is %d%% now." % (
                _percent(C.GATE), mastery.percent_shown(gate["mastery"], False))
        if outcome.get("missed_twice_today"):
            return text + " " + _two_misses_advice(title, _when(outcome["schedule"]["next_review"], today))
        return text + " " + (back + "." if gate["cleared"] else later)
    if gate["cleared"]:
        text = "%s - a pass, and %s %s complete. %s." % (
            said, title, "is now" if gate["newly"] else "stays", back)
    else:
        text = "%s - a pass, but %s is not complete yet. %s %s" % (said, title, gate["why"], later)
    if credited and credited["n"]:
        if quiz.get("subject_credit"):
            text += " " + _credited_sentence(cur, credited)
        else:
            text += " %d earlier concepts are now marked as placed (not yet verified by a quiz)." % credited["n"]
    return text


def _say_check(state, cur, quiz, outcome, said, relocked, next_item, was, today):
    """A check of a placed concept: it held up, or the concept needs a lesson (no retry)."""
    title, cid = quiz["title"], quiz["concept"]
    who = _placed_by(cur, was["rows"][cid].get("seeded_by"), today)
    if outcome["gate"]["cleared"]:
        return "%s - %s holds up, so %s was right about it. %s." % (
            said, title, who, _comes_back(title, outcome["schedule"]["next_review"], today))
    text = "%s - %s needs some work: %s counted it as known, but this check says otherwise." % (said, title, who)
    if relocked:
        builds = _names([item["title"] for item in relocked])
        one = len(relocked) == 1
        text += (" You'll want %s first, because %s %s on it, so %s until it is learned."
                 % (title, builds, "builds" if one else "build", "that waits" if one else "those wait"))
    else:
        text += " You'll want it solid before anything builds on it."
    text += " If we stop here, %s comes back as a lesson next time." % title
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
    """Who counted a placed concept as known: "placement", "the Trigonometry Capstone
    test-out on Monday, January 4" (from the test-out's quiz id), or, for a row from before
    this was kept, "placement or a test-out"."""
    if seeded_by == placement.BY_PLACEMENT:
        return "placement"
    match = re.match(r"^q-(\d{4})(\d{2})(\d{2})-\d{6}-(.+?)(-\d+)?$", str(seeded_by or ""))
    if match and cur.has(match.group(4)):
        day = "%s-%s-%s" % match.group(1, 2, 3)
        return "the %s test-out %s" % (cur.meta(match.group(4))["title"], _when(day, today))
    return "placement or a test-out"


def _credited_sentence(cur, credited):
    """What a passed capstone test-out placed, by subject: "34 concepts are now marked as
    placed (not yet verified by a quiz), all in Linear Algebra"."""
    by_domain = sorted(((domain, n) for domain, n in (credited.get("by_domain") or {}).items() if n),
                       key=lambda pair: cur.domain_rank(pair[0]))
    text = "%d %s now marked as placed (not yet verified by a quiz)" % (
        credited["n"], "concept is" if credited["n"] == 1 else "concepts are")
    if len(by_domain) == 1:
        return text + ", all in %s." % _subject_name(cur, by_domain[0][0])
    if by_domain:
        return text + ": %s." % _names(["%d in %s" % (n, _subject_name(cur, domain)) for domain, n in by_domain])
    return text + "."


def _say_left_for_later(cur, quiz, said, credited):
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
    """The way on for a concept not complete yet: never "nothing to do", and never a hint
    that the learner has to stop for the day. There is no daily limit on quizzes; the
    review that comes back later is as well as another go now, not instead of it. The
    offer says honestly whether a perfect retry would complete the concept."""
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
    """A small count in words ("two"), a larger one in digits."""
    return WORD_NUMBERS[n] if 0 <= n < len(WORD_NUMBERS) else str(n)


def _two_misses_advice(title, when):
    """After the second miss in a row on a concept the same day: advice, not a lock. A third
    try right away rarely helps, so suggest another way in, and leave the choice open."""
    return ("That is two misses on %s today, and a third try right away rarely helps: it "
            "usually means it needs explaining a different way, not more tries. We could go "
            "through it again from a different angle, take a break, or switch to something else "
            "for a while and come back to it. Your choice: another quiz now is fine too, with "
            "fresh questions, and %s also comes back for a short review %s."
            % (title, title, when))


def _say_sheet(quiz, outcomes, today, milestone):
    """A mixed or milestone sheet: what held up, what held up but is no longer complete,
    and what needs another look. "Everything held up" only when nothing failed and
    nothing fell from complete."""
    said = _score_said(quiz["score"])
    if quiz["kind"] == "milestone":
        count = (milestone or {}).get("count")
        text = "%s on the milestone review%s." % (said, " (number %d)" % count if count else "")
    else:
        text = "%s on the mixed review." % said
    passed = [item for item in outcomes if item["passed"]]
    fell = [item for item in passed
            if item["mastery"]["status_before"] == "completed" and not item["gate"]["cleared"]]
    held = [item["title"] for item in passed if item not in fell]
    slipped = [item for item in outcomes if not item["passed"]]
    # A share that passes with one slip still held up, but the slip is named (MIXED_SHARE_SLIPS).
    slips = [item["title"] for item in passed
             if quiz["kind"] == "mixed" and item not in fell
             and item["score"]["correct"] < item["score"]["total"]]
    slip_text = " (one slip on %s)" % _names(slips) if slips else ""
    if not slipped and not fell:
        return text + " Everything held up%s." % slip_text
    if held:
        text += " Held up: %s%s." % (_names(held), slip_text)
    if fell:
        text += " Passed, but no longer complete: %s." % _names([_fell_note(quiz, item, today) for item in fell])
    if slipped:
        parts = ["%s (%d of %d, back %s)" % (item["title"], item["score"]["correct"], item["score"]["total"],
                                             _when(item["schedule"]["next_review"], today))
                 for item in slipped]
        text += " Needs another look: %s." % _names(parts)
    return text


def _fell_note(quiz, item, today):
    """"The Coordinate Plane (mastery 79%; back tomorrow; it needs a right answer in a new
    setting)": a concept whose share passed but whose mastery fell under the gate."""
    note = "%s (mastery %d%%; back %s" % (item["title"], mastery.percent_shown(item["gate"]["mastery"], False),
                                          _when(item["schedule"]["next_review"], today))
    if any(_as_transfer(q, r) and r["verdict"] != "correct" for q, r in _pairs(quiz, item["id"])):
        note += "; it needs a right answer in a new setting"
    return note + ")"


def _say_news(reply):
    """What else changed: concepts opened or closed, projects, a new level, badges, and a
    module or subject bonus earned mostly on placed concepts."""
    text = ""
    if reply.get("unlocked"):
        text += " Unlocked: %s." % _names([item["title"] for item in reply["unlocked"]])
    if reply.get("relocked") and reply["kind"] != "check":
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


def _when(day, today):
    """"today", "tomorrow", "yesterday" or "on Monday, January 11", in English whatever the
    computer's language; a date more than DATE_WITH_YEAR_AFTER_DAYS away also names its year."""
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
    """"Limit Laws comes back for review on Monday, January 11"."""
    return "%s comes back for review %s" % (title, _when(due, today))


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
    """One entry per question. The key's answer appears only for a wrong objective answer.
    A question left out of the count, or counted as an ordinary question, says so."""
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
            # As in the app: without feedback from the tutor, the question's own explanation serves.
            entry["feedback"] = result["feedback"] or grading.explanation_feedback(q)
            entry["pattern"] = result["pattern"]
        entries.append(_without_empty(entry))
    return entries


def _brief_review(quiz):
    """The review as the record reply gives it: a question the key marked right, that no one
    judged or overrode, is listed by id and verdict only (the tutor wrote it and has the
    learner's answer); everything else in full. The stored record and `quiz review` keep
    every entry whole."""
    short = {}
    for q, result in _pairs(quiz):
        if (result["verdict"] == "correct" and q["type"] != "free_response"
                and not result.get("overridden") and not result.get("feedback")
                and not result.get("not_transfer")):
            short[q["id"]] = _without_empty({"id": q["id"], "concept_id": q.get("concept_id"),
                                             "verdict": "correct"})
    return [short.get(entry["id"], entry) for entry in quiz["review"]]


def _save_files(home, quiz):
    """Write the quiz record and, beside it, the learner's readable report. Returns both paths."""
    paths = store.save_quiz_record(home, quiz)
    report_path = paths[0][:-len(".json")] + ".md"
    depth = report_path.count("/")
    return paths + [store.write_text(home, report_path, _report(quiz, "../" * depth))]


def _report(quiz, to_home=""):
    """The learner's copy of a recorded quiz, as markdown. Every result is a word, never a
    color or a symbol alone. `to_home` leads from the report's folder back to the home,
    for the figures' links."""
    score = "**Score: %d of %d right (%d%%)**" % (quiz["score"]["correct"], quiz["score"]["total"],
                                                  quiz["score"]["percent"])
    if quiz["kind"] != "placement":
        score += " - " + ("Pass" if quiz["passed"] else "Not a pass yet")
    title = "Quiz: " + quiz["title"] if quiz.get("concept") else quiz["title"]
    parts = ["# " + title,
             "%s \u00b7 %s quiz \u00b7 %s" % (quiz["date"], quiz["kind"], quiz["quiz_id"]),
             score]
    if quiz["score"].get("partial_credit"):
        parts.append(_partial_credit_line(quiz["score"]["partial_credit"]))
    for number, (q, result) in enumerate(_pairs(quiz, every=True), start=1):
        correct = result["verdict"] == "correct"
        heading = "## Question %d - %s" % (number, "Correct" if correct else "Incorrect")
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
    return "\n\n".join(parts) + "\n"


def _counted_note(result):
    """How a right answer was counted when not as usual (the review's "counted"), else None."""
    if result.get("set_aside"):
        return grading.SET_ASIDE[result["set_aside"]]
    if result.get("not_transfer"):
        return grading.NOT_TRANSFER_NOTE
    return None


def _partial_credit_line(partial_credit):
    """The report's line on written answers that earned part of their credit."""
    each = ["question %d earned %s of its credit (counted as %s)" % (
        item["question"], _decimal(item["score"]), item["counted"]) for item in partial_credit]
    return ("Partial credit: %s. A written answer counts as right from %s; partial credit shows what earned "
            "credit but do not change the count or the pass." % ("; ".join(each), _decimal(C.FREE_RESPONSE_PASS)))


def _decimal(value):
    """0.5 as "0.5", 0.75 as "0.75", 1.0 as "1"."""
    return ("%.2f" % value).rstrip("0").rstrip(".")


# --- amend -------------------------------------------------------------------------------

def amend(home, state, cur, quiz_id, changes, now):
    """Correct a recorded quiz and work its effect out again, or relabel a mistake.

    A correction raises a result the key or the first judging got wrong
    (key_error, equivalent_answer, regrade), or lowers what a right answer
    counts for (repeat: it repeated an earlier question, so it is left out;
    not_transfer: it did not really use the idea in a new setting). Only a
    concept's most recent quiz can be corrected, each question once. On a
    sheet, the concepts whose questions change are worked out again, and each
    of them must not have been quizzed since. XP already given is never taken
    back; XP the corrected result earns is given.

    A relabel (basis "relabel") changes only the error pattern of a wrong
    answer, on any recorded quiz still on file, once per question: see _relabel.
    """
    quiz = store.load_quiz_record(home, quiz_id)
    if quiz.get("kind") == "placement" or not _touched(quiz):
        raise EttaError("E_AMEND_TOO_LATE", "A placement check cannot be amended.",
                        "If the learner knows a concept placement did not credit, offer a test-out: "
                        "quiz new CONCEPT --kind testout.")
    named = _by_question(changes, quiz["questions"], "changes")
    relabels = [qid for qid, change in named.items()
                if isinstance(change, dict) and change.get("basis") == RELABEL]
    if relabels:
        if len(relabels) != len(named):
            raise _bad_amend("A relabel changes no result, so it is sent on its own, not with a correction.")
        return _relabel(home, state, cur, quiz, named, now)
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
        # A capstone test-out whose capstone rests on a later subject credited the rest of the
        # subject but did not touch the capstone either.
        untouched = (quiz["kind"] == "testout" and row.get("attempts") == 0
                     and (not quiz["passed"] or bool(quiz.get("left_for_later"))))
        if row.get("last_quiz") != quiz_id and not untouched:
            raise EttaError("E_AMEND_TOO_LATE",
                            "%s is not the most recent quiz on its concept, so it can no longer be amended."
                            % quiz_id,
                            "Explain the correction to the learner; the next quiz or review on the concept "
                            "records where they really stand.")
    amended = _amend_results(quiz, changes, now)
    _refuse_empty(quiz, "E_BAD_AMEND")
    _set_score(quiz)
    today = clock.today(state.get("settings"), now)
    was = _snapshot(state, cur, quiz, today, cids)
    _take_back_tagged_mistakes(state, quiz)
    for cid in cids:
        if untouched:
            _restore_mistakes(state, quiz, cid)
        else:
            _restore(state, quiz, cid)
    out = _grade_and_save(home, state, cur, quiz, was, "quiz_amend", now, cids)
    out["amended"] = amended
    return out


def _amend_results(quiz, changes, now):
    """Apply {question id: {"verdict": "correct", "basis": ..., "score": optional}} to the
    stored results. Returns the ids changed. A result only ever moves up, except under
    the bases that lower what a right answer counts for (LOWERING_BASES)."""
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
        if change.get("basis") not in AMEND_BASES or change.get("basis") == RELABEL:
            raise _bad_amend("%s needs a basis: %s." % (qid, ", ".join(AMEND_BASES)))
        if change["basis"] in LOWERING_BASES:
            _lower_result(by_id[qid], result, change["basis"])
            log[qid] = {"basis": change["basis"], "at": clock.iso(now),
                        "was": {"verdict": result["verdict"], "score": result["score"]}}
            continue
        if result.get("learner_answer") == grading.BLANK:
            raise _bad_amend("%s was left blank; there is nothing to credit." % qid)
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


def _lower_result(q, result, basis):
    """Mark a right answer as set aside ("repeat") or as an ordinary question
    ("not_transfer"). Refused on a wrong or blank answer, which already counts for nothing."""
    qid = q["id"]
    if result["verdict"] != "correct":
        raise _bad_amend("%s was not answered right, so %s cannot apply: it only lowers what a right "
                         "answer counts for." % (qid, basis))
    if basis == "repeat":
        if result.get("set_aside"):
            raise _bad_amend("%s is already left out." % qid)
        result["set_aside"] = "repeat"
    else:
        if not q["is_transfer"] or result.get("not_transfer"):
            raise _bad_amend("%s was not counted as a question in a new setting, so there is nothing to "
                             "lower." % qid)
        result["not_transfer"] = True


def _relabel(home, state, cur, quiz, changes, now):
    """Change the error pattern of wrong answers on a recorded quiz, and nothing else.

    `changes` is {question id: {"basis": "relabel", "error_pattern", "note" (optional),
    "reason"}}. No verdict, score, mastery or schedule changes. Allowed on any recorded
    quiz still on file, once per question, and only for an answer that was wrong (not
    blank). The record and report are rewritten; on the concept's kept mistakes one count
    moves from the old pattern to the new (the old entry goes at zero; nothing moves when
    the old one is no longer kept); the history keeps the old label, the new and the reason.
    """
    by_id = {q["id"]: q for q in quiz["questions"]}
    results = {result["id"]: result for result in quiz["results"]}
    log = quiz.setdefault("relabeled", {})
    moves = []
    for qid, change in changes.items():
        result = results[qid]
        if qid in log:
            raise EttaError("E_ALREADY_AMENDED", "%s of this quiz has already been relabeled once." % qid,
                            "A mistake can be relabeled once. Nothing was changed.")
        if result["verdict"] == "correct":
            raise _bad_amend("%s was answered right, so there is no mistake to relabel." % qid)
        if result.get("learner_answer") == grading.BLANK:
            raise _bad_amend("%s was left blank, so there is no mistake to relabel." % qid)
        pattern = grading.sanitize_pattern(change.get("error_pattern"))
        reason = " ".join(str(change.get("reason") or "").split())
        if not pattern or not reason:
            raise _bad_amend('%s: a relabel needs the new "error_pattern" and a "reason".' % qid)
        if pattern == result["pattern"]:
            raise _bad_amend("%s is already labeled %s." % (qid, pattern))
        note = " ".join(str(change.get("note") or "").split()) or None
        log[qid] = {"at": clock.iso(now), "was": {"pattern": result["pattern"], "note": result["note"]},
                    "reason": _clip(reason, MISTAKE_NOTE_MAX_CHARS)}
        old = dict(result)
        result.update({"pattern": pattern, "note": _clip(note, MISTAKE_NOTE_MAX_CHARS)})
        q = by_id[qid]
        moves.append((q.get("concept_id") or quiz.get("concept"), q, old, result))
    for cid, q, old, new in moves:
        if cid and cur.has(cid):
            row = store.row(state, cid)
            row["mistakes"] = _move_mistake(row["mistakes"], _mistakes(quiz, [(q, old)])[0],
                                            _mistakes(quiz, [(q, new)])[0])
            store.set_row(state, cid, row)
    quiz["review"] = _review(quiz)
    payload = {"quiz_id": quiz["quiz_id"], "kind": quiz["kind"], "concept": quiz.get("concept"),
               "relabeled": [{"id": qid, "was": log[qid]["was"]["pattern"], "now": results[qid]["pattern"],
                               "reason": log[qid]["reason"]} for qid in changes]}
    saved = store.commit(home, state, "quiz_relabel", payload, now)
    dirty = _save_files(home, quiz)
    return {"quiz_id": quiz["quiz_id"], "relabeled": list(changes),
            "review": [entry for entry in quiz["review"] if entry["id"] in changes],
            "dirty": dirty + saved["dirty"], "removed": saved["removed"]}


def _move_mistake(kept, old, new):
    """A row's kept mistakes with one sighting moved from `old`'s pattern to `new`'s: the old
    entry loses one count (and goes at zero), and `new` is merged in. Unchanged when the
    old one is no longer kept."""
    kept = [dict(mistake) for mistake in kept]
    for index, mistake in enumerate(kept):
        if _mistake_key(mistake) == _mistake_key(old):
            seen = mistake.get("count") if isinstance(mistake.get("count"), int) else 1
            if seen > 2:
                mistake["count"] = seen - 1
            elif seen == 2:
                mistake.pop("count", None)
            else:
                del kept[index]
            return store.merge_mistakes([new], kept)
    return kept


def _mistake_key(mistake):
    """What makes two kept mistakes the same entry (as store.merge_mistakes counts them):
    the pattern, or for a mistake without one, its question and date."""
    pattern = " ".join(str(mistake.get("pattern") or "").replace("_", " ").lower().split())
    return ("pattern", pattern) if pattern else ("question", mistake.get("q"), mistake.get("date"))


def _unit_score(qid, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise _bad_amend('%s: "score" must be a number from 0 to 1.' % qid)
    return min(1.0, max(0.0, float(value)))


def _bad_amend(message):
    return EttaError("E_BAD_AMEND", message,
                     'Send {"q4": {"verdict": "correct", "basis": "key_error"}}; for a free response '
                     'add "score". Nothing was changed.')


def _restore_mistakes(state, quiz, cid):
    """Take back the mistakes a quiz added to a row, and nothing else (a failed test-out
    changed only those)."""
    part = _part(quiz, cid)
    if not isinstance(part.get("after"), dict) or not isinstance(part.get("before"), dict):
        return
    _restore_mistakes_of(state, cid, {"before": part["before"]["mistakes"],
                                      "after": part["after"]["mistakes"]})


def _restore_mistakes_of(state, cid, part):
    """Put a row's mistakes back to part["before"], keeping those noted since part["after"]."""
    if not isinstance(part.get("before"), list) or not isinstance(part.get("after"), list):
        return
    row = store.row(state, cid)
    since = [mistake for mistake in row["mistakes"] if mistake not in part["after"]]
    row["mistakes"] = since + copy.deepcopy(part["before"])
    store.set_row(state, cid, row)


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


def _shown(x, cleared):
    """Mastery for display (mastery.shown): two places, and under the gate it never shows
    as the gate itself (0.7975 is 0.79, not 0.80, while the concept is not complete)."""
    return mastery.shown(x, cleared)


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
