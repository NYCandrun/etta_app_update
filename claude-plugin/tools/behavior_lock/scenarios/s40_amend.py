"""Amendments and relabels of recorded quizzes: every kind, and every refusal."""

from lockkit import quizkit
from lockkit.play import scenario
from lockkit.quizkit import choices, standard, wrong

from ._common import steady

KEY_ERROR = {"verdict": "correct", "basis": "key_error"}
EQUIVALENT = {"verdict": "correct", "basis": "equivalent_answer", "feedback": "The same value, written another way."}


def amend(t, quiz_id, changes, code=None, name=None):
    words = ("quiz", "amend", quiz_id, "--file", t.write(changes, name))
    return t.refused(code, *words) if code else t.ok(*words)


def first_quiz(t, marks):
    """A lesson and a first quiz on alg_001. Returns the quiz id."""
    t.ok("lesson", "start", "alg_001")
    t.ok("lesson", "done", "alg_001")
    return t.sit("alg_001", "standard", marks=marks).get("quiz_id", "none")


@scenario("amend: every kind of correction, one after another")
def every_kind_of_correction(t):
    """A failed first quiz corrected step by step: a key error, a regrade of the written
    answer, an equivalent answer (the quiz becomes a pass), then a right answer set aside as a
    repeat and another marked as not a transfer question, and two mistakes relabeled. The
    quiz is read back after each change."""
    t.begin("Desk", profile={"name": "Ida"})
    quiz_id = first_quiz(t, {"q1": "wrong", "q2": "slip", "q3": "blank", "q6": "wrong", "q8": 0.5})
    t.ok("status")
    for changes in (
            {"q1": KEY_ERROR},
            {"q8": {"basis": "regrade", "score": 0.8, "feedback": "The example was there after all."}},
            {"q2": EQUIVALENT},
            {"q4": {"basis": "repeat"}},
            {"q10": {"basis": "not_transfer"}},
            {"q6": {"basis": "relabel", "error_pattern": "misreads_the_sign", "note": "read plus as minus",
                    "reason": "the learner explained what they did"}},
    ):
        amend(t, quiz_id, changes)
        t.ok("quiz", "review", quiz_id)
    t.ok("status")
    t.ok("mistakes")
    t.ok("brief", "alg_001", "--for", "review")
    t.ok("dashboard")
    t.ok("doctor")
    t.ok("rebuild")


@scenario("amend: a pass that becomes a fail, and the other way round")
def pass_and_fail_change_places(t):
    """Two learners in two folders. One passed narrowly, and two right answers are then set
    aside: the pass becomes a fail. The other failed narrowly, and two answers are then
    credited in one amendment: the fail becomes a pass and completes the concept."""
    t.begin("Narrow pass")
    quiz_id = first_quiz(t, wrong(1, 2))
    t.ok("status")
    amend(t, quiz_id, {"q3": {"basis": "repeat"}, "q4": {"basis": "repeat"}, "q9": {"basis": "not_transfer"}})
    t.ok("quiz", "review", quiz_id)
    t.ok("status")
    t.ok("session")
    t.ok("rebuild")

    t.begin("Narrow fail")
    quiz_id = first_quiz(t, {"q1": "wrong", "q2": "wrong", "q6": "slip", "q8": 0.6, "q9": "wrong"})
    t.ok("status")
    amend(t, quiz_id, {"q1": KEY_ERROR, "q2": KEY_ERROR, "Q8": {"basis": "regrade", "score": 1}, "9": EQUIVALENT})
    t.ok("quiz", "review", quiz_id)
    t.ok("status")
    t.ok("session")
    t.ok("rebuild")


@scenario("amend: changes that are refused")
def changes_that_are_refused(t):
    """One recorded quiz, and every faulty changes file; then each question amended once and
    a second amendment of it refused."""
    t.begin("Desk")
    quiz_id = first_quiz(t, {"q1": "wrong", "q2": "slip", "q3": "blank", "q6": "wrong", "q8": 0.5})
    for code, changes in (
            ("E_BAD_AMEND", {}),
            ("E_BAD_FILE", [{"q1": KEY_ERROR}]),
            ("E_BAD_FILE", "{broken"),
            ("E_UNKNOWN_QUESTION", {"q11": KEY_ERROR}),
            ("E_BAD_FILE", {"q1": KEY_ERROR, "Q1": KEY_ERROR}),
            ("E_BAD_AMEND", {"q1": {"verdict": "correct"}}),
            ("E_BAD_AMEND", {"q1": {"verdict": "correct", "basis": "kindness"}}),
            ("E_BAD_AMEND", {"q1": "correct"}),
            ("E_BAD_AMEND", {"q3": KEY_ERROR}),
            ("E_BAD_AMEND", {"q1": {"verdict": "incorrect", "basis": "key_error"}}),
            ("E_BAD_AMEND", {"q1": {"basis": "regrade"}}),
            ("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 0.9, "verdict": "incorrect"}}),
            ("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 0.6, "verdict": "correct"}}),
            ("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 0.4}}),
            ("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 0.5}}),
            ("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": 8}}),
            ("E_BAD_AMEND", {"q8": {"basis": "regrade", "score": "high"}}),
            ("E_BAD_AMEND", {"q4": KEY_ERROR}),
            ("E_BAD_AMEND", {"q1": {"basis": "repeat"}}),
            ("E_BAD_AMEND", {"q3": {"basis": "not_transfer"}}),
            ("E_BAD_AMEND", {"q4": {"basis": "not_transfer"}}),
            ("E_BAD_AMEND", {"q4": {"basis": "relabel", "error_pattern": "anything", "reason": "none"}}),
            ("E_BAD_AMEND", {"q3": {"basis": "relabel", "error_pattern": "anything", "reason": "none"}}),
            ("E_BAD_AMEND", {"q1": {"basis": "relabel", "error_pattern": "anything"}}),
            ("E_BAD_AMEND", {"q1": {"basis": "relabel", "reason": "no new label"}}),
            ("E_BAD_AMEND", {"q1": {"basis": "relabel", "error_pattern": quizkit.KNOWN_SLIP, "reason": "the same label"}}),
            ("E_BAD_AMEND", {"q1": {"basis": "relabel", "error_pattern": "new_label", "reason": "mixed"}, "q2": KEY_ERROR}),
    ):
        amend(t, quiz_id, changes, code=code, name="changes%03d.json" % (t.files + 1))
    t.refused("E_UNKNOWN_QUIZ", "quiz", "amend", "q-20200101-000000-alg_001", "--file", t.write({"q1": KEY_ERROR}))
    t.refused("E_UNKNOWN_QUIZ", "quiz", "amend", "not-a-quiz-id", "--file", t.write({"q1": KEY_ERROR}))
    t.refused("E_UNKNOWN_QUIZ", "quiz", "amend", "../../state", "--file", t.write({"q1": KEY_ERROR}))
    t.refused("E_UNKNOWN_QUIZ", "quiz", "review", "q-20200101-000000-alg_001")
    t.refused("E_UNKNOWN_QUIZ", "quiz", "review", "q-20310303-150400-alg_001/../x")
    t.refused("E_BAD_FILE", "quiz", "amend", quiz_id, "--file", t.box.path("work", "nowhere.json"))
    t.refused("E_USAGE", "quiz", "amend", quiz_id)
    t.ok("quiz", "review", quiz_id)                                      # nothing has changed so far

    amend(t, quiz_id, {"q1": KEY_ERROR})
    amend(t, quiz_id, {"q1": EQUIVALENT}, code="E_ALREADY_AMENDED")
    amend(t, quiz_id, {"q1": {"basis": "repeat"}}, code="E_ALREADY_AMENDED")
    amend(t, quiz_id, {"q4": {"basis": "repeat"}})
    amend(t, quiz_id, {"q4": {"basis": "repeat"}}, code="E_ALREADY_AMENDED")
    amend(t, quiz_id, {"q5": {"basis": "repeat"}, "q4": {"basis": "not_transfer"}}, code="E_ALREADY_AMENDED")
    amend(t, quiz_id, {"q10": {"basis": "not_transfer"}})
    amend(t, quiz_id, {"q9": {"basis": "not_transfer"}})
    relabel = {"q2": {"basis": "relabel", "error_pattern": "copies_the_wrong_number", "reason": "seen in the working"}}
    amend(t, quiz_id, relabel)
    amend(t, quiz_id, {"q2": dict(relabel["q2"], error_pattern="another_label")}, code="E_ALREADY_AMENDED")
    amend(t, quiz_id, {"q2": KEY_ERROR})                                 # a relabel does not use up the amendment
    t.ok("quiz", "review", quiz_id)
    t.ok("status")
    t.ok("rebuild")


@scenario("amend: too late")
def too_late(t):
    """The quizzes that can no longer be amended: a placement, a quiz that is not the newest
    on its concept, and the share of a mixed sheet whose concept has been quizzed since; a
    relabel is still taken on an older quiz."""
    t.begin("Desk", place=True, profile={"name": "Jo"})
    placed = t.placement(marks=wrong(1, 2, 3, 4, 5, 6))
    amend(t, placed.get("quiz_id", "none"), {"q1": KEY_ERROR}, code="E_AMEND_TOO_LATE")
    first = first_quiz(t, wrong(1, 9))
    second = t.retry("alg_001", marks=wrong(2)).get("quiz_id", "none")
    amend(t, first, {"q1": KEY_ERROR}, code="E_AMEND_TOO_LATE")
    amend(t, first, {"q1": {"basis": "relabel", "error_pattern": "rushes_the_first_step", "reason": "said so"}})
    amend(t, second, {"q2": KEY_ERROR})
    t.ok("quiz", "review", first)
    t.ok("quiz", "review", second)

    # A mixed sheet: one of its concepts is reviewed afterward, the others are not.
    learner = steady("Jo")
    learner.spice = False
    sheet_id, chosen = None, []
    for n in range(1, 14):
        t.day(n)
        attempt = t.run("quiz", "plan", "--kind", "mixed")
        if attempt.exit == 0:
            chosen = [item["id"] for item in attempt["concepts"]]
            per = attempt["questions"]["per_concept"]
            quiz = quizkit.sheet(t.new_sheet(), chosen, per, transfer_first=True)
            marks = {"q1": "wrong", "q%d" % (per + 1): "wrong", "q%d" % (2 * per + 2): "slip"}
            t.ok("quiz", "new", "--kind", "mixed", "--file", t.write(quiz))
            t.ok("quiz", "submit", "--file", t.write(quizkit.answers_for(quiz, marks)))
            sheet_id = t.ok("quiz", "record", "--file", t.write(quizkit.judgments_for(quiz, marks))).get("quiz_id")
            break
        t.study(learner, new_limit=2, mixed=False)
    if not t.expect(sheet_id, "a mixed sheet was taken"):
        return
    t.review(chosen[0], brief=False)
    amend(t, sheet_id, {"q1": KEY_ERROR}, code="E_AMEND_TOO_LATE")                       # its concept was quizzed since
    amend(t, sheet_id, {"q1": KEY_ERROR, "q%d" % (per + 1): KEY_ERROR}, code="E_AMEND_TOO_LATE")
    amend(t, sheet_id, {"q%d" % (per + 1): KEY_ERROR})                                   # the second concept's share
    amend(t, sheet_id, {"q%d" % (2 * per + 2): {"basis": "relabel", "error_pattern": "new_label", "reason": "asked"}})
    amend(t, sheet_id, {"q%d" % (2 * per + 1): {"basis": "repeat"}})
    t.ok("quiz", "review", sheet_id)
    t.ok("status")
    t.ok("rebuild")


@scenario("amend: test-outs")
def test_outs_amended(t):
    """A passed test-out on a whole subject that an amendment turns into a fail (everything it
    placed is taken back), a failed one that an amendment turns into a pass, and a failed
    test-out on one concept amended after the concept was learned by lesson (too late)."""
    t.begin("Desk")
    capstone = "alg_059"
    passed = t.testout(capstone, marks=wrong(1, 2))
    t.ok("status")
    taken = amend(t, passed.get("quiz_id", "none"), {"q3": {"basis": "repeat"}, "q4": {"basis": "repeat"}})
    t.ok("status")
    t.ok("quiz", "review", passed.get("quiz_id", "none"))
    t.ok("session")
    t.day(1)
    failed = t.testout(capstone, marks=wrong(1, 2, 3))
    t.ok("status")
    amend(t, failed.get("quiz_id", "none"), {"q1": KEY_ERROR})
    t.ok("status")
    t.ok("progress")
    # One concept: a failed test-out, then the lesson and a quiz, then the test-out amended.
    t.begin("One concept")
    failed = t.testout("alg_001", marks=wrong(1, 2, 3, 4))
    amend(t, failed.get("quiz_id", "none"), {"q1": {"basis": "relabel", "error_pattern": "guessing", "reason": "said so"}})
    t.ok("lesson", "start", "alg_001")
    t.sit("alg_001", "standard")
    amend(t, failed.get("quiz_id", "none"), {"q2": KEY_ERROR}, code="E_AMEND_TOO_LATE")
    t.ok("status")
    t.ok("rebuild")


@scenario("amend: a quiz file behind its record")
def quiz_file_behind_its_record(t):
    """An amendment is saved in the history, but the quiz's own files are put back as they
    were before it (as when they could not be written). `doctor` reports it, another change is
    refused until the first is finished, and the same command sent again finishes it."""
    t.begin("Desk")
    quiz_id = first_quiz(t, wrong(1, 2, 3))
    month = t.inside("quizzes", quiz_id[2:6] + "-" + quiz_id[6:8])
    before = dict((name, t.read(month + "/" + name)) for name in t.listdir(month))
    changes = {"q1": KEY_ERROR}
    amend(t, quiz_id, changes)
    for name, text in sorted(before.items()):
        t.put(month + "/" + name, text, note="the scenario put %s back as it was before the amendment" % name)
    t.ok("doctor")
    t.ok("status")
    t.refused("E_BAD_AMEND", "quiz", "review", quiz_id)
    amend(t, quiz_id, {"q2": KEY_ERROR}, code="E_BAD_AMEND")
    amend(t, quiz_id, {"q2": {"basis": "relabel", "error_pattern": "x", "reason": "y"}}, code="E_BAD_AMEND")
    amend(t, quiz_id, changes)                                           # the same change again: the files are written
    t.ok("doctor")
    t.ok("quiz", "review", quiz_id)
    amend(t, quiz_id, {"q2": KEY_ERROR})
    # The same with a relabel.
    before = dict((name, t.read(month + "/" + name)) for name in t.listdir(month))
    relabel = {"q3": {"basis": "relabel", "error_pattern": "new_label", "reason": "asked the learner"}}
    amend(t, quiz_id, relabel)
    for name, text in sorted(before.items()):
        t.put(month + "/" + name, text, note="the scenario put %s back as it was before the relabel" % name)
    t.ok("doctor")
    amend(t, quiz_id, {"q4": {"basis": "repeat"}}, code="E_BAD_AMEND")
    amend(t, quiz_id, relabel)
    t.ok("doctor")
    t.ok("rebuild")
