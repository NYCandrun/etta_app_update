"""Quizzes: the whole flow with every kind of judgment, and every way a quiz is refused."""

import copy
import json

from lockkit import quizkit
from lockkit.play import scenario
from lockkit.quizkit import choices, fib, free, mc, standard, wrong

from ._common import steady

EVERY_MARK = {"q1": "text", "q2": "equivalent", "q3": "wrong", "q4": "slip", "q5": "blank", "q6": "equivalent",
              "q7": "odd_wrong", "q8": 0.75, "q9": "key_error", "q10": "not_transfer"}


@scenario("quiz: every kind of judgment in one sitting")
def every_kind_of_judgment(t):
    """A first quiz answered and judged in every way there is, with the quiz looked at between
    each step; then a review with a saved half, a blank rest and a set-aside repeat."""
    t.begin("Desk", profile={"name": "Gil"})
    t.ok("quiz", "status")                                   # nothing is pending yet
    t.ok("lesson", "start", "alg_001")
    t.ok("lesson", "done", "alg_001", "--rungs", 2, "--worked", "analogy")
    quiz = standard(t.new_sheet())
    t.ok("quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(quiz))
    t.ok("quiz", "status")
    t.ok("status")
    t.ok("session")
    answers = quizkit.answers_for(quiz, EVERY_MARK)
    t.ok("quiz", "submit", "--file", t.write(answers))
    t.ok("quiz", "status")
    t.ok("quiz", "submit")                                   # the lists again, nothing changed
    judgments = quizkit.judgments_for(quiz, EVERY_MARK)
    record = t.ok("quiz", "record", "--file", t.write(judgments), "--felt", "hard")
    t.ok("quiz", "review", record.get("quiz_id", "none"))
    t.ok("mistakes")
    t.ok("mistakes", "--concept", "alg_001")
    t.ok("brief", "alg_001", "--for", "retry")
    t.ok("brief", "alg_001", "--for", "explain")
    t.ok("status")

    # The next day: a review whose first two answers are saved before the learner has to stop.
    t.day(1)
    quiz = choices(t.new_sheet(), 5, transfers=1)
    t.ok("quiz", "new", "alg_001", "--kind", "review", "--file", t.write({"questions": quiz}))
    answers = quizkit.answers_for(quiz, {"q4": "repeat"})["answers"]
    t.ok("quiz", "save", "--file", t.write({"answers": {"q1": answers["q1"], "q2": answers["q2"]}}))
    t.ok("quiz", "status")
    t.wait(hours=5)
    t.ok("quiz", "status")
    t.ok("quiz", "save", "--file", t.write({"Q3": answers["q3"], "4": answers["q4"]}))      # a bare object, other spellings
    t.refused("E_INCOMPLETE", "quiz", "submit", "--file", t.write({"answers": {"q1": answers["q1"]}}))
    t.ok("quiz", "submit", "--file", t.write({"answers": dict((qid, answers[qid]) for qid in ("q1", "q2", "q3", "q4"))}),
         "--blank-rest")
    t.ok("quiz", "record", "--file", t.write({"judgments": {"q4": {"set_aside": "repeat"}}, "felt": "ok"}))
    t.ok("status")

    # A quiz recorded with no judgments file at all, and one with the bare form of the file.
    t.day(2)
    quiz = choices(t.new_sheet(), 4, transfers=1)
    t.ok("quiz", "new", "alg_001", "--kind", "review", "--file", t.write(quiz))
    t.ok("quiz", "submit", "--file", t.write(quizkit.answers_for(quiz)["answers"]))
    t.ok("quiz", "record")
    quiz = choices(t.new_sheet(), 6, transfers=2)
    t.ok("quiz", "new", "alg_001", "--kind", "review", "--file", t.write(quiz))
    t.ok("quiz", "submit", "--file", t.write(quizkit.answers_for(quiz, wrong(1))))
    t.ok("quiz", "record", "--file", t.write({"q1": {"error_pattern": "sign <b>slip</b> `x`", "note": "  two\n lines  "}}),
         "--felt", "ok")
    t.ok("mistakes")
    t.ok("rebuild")


def _without(quiz, index, key):
    out = copy.deepcopy(quiz)
    del out[index][key]
    return out


def _with(quiz, index, **changes):
    out = copy.deepcopy(quiz)
    out[index].update(changes)
    return out


def bad_quizzes(t):
    """(what is wrong, the refusal's code, the quiz file's content) for every problem the
    checker names in a standard quiz."""
    def sheet():
        return standard(t.new_sheet())

    two_right = sheet()
    two_right[0]["options"][0]["isCorrect"] = two_right[0]["options"][1]["isCorrect"] = True
    none_right = sheet()
    for option in none_right[0]["options"]:
        option["isCorrect"] = False
    same_ids = sheet()
    same_ids[0]["options"][1]["id"] = "a"
    no_text = sheet()
    del no_text[0]["options"][2]["text"]
    not_object = sheet()
    not_object[0]["options"][2] = "third choice"
    twice = sheet()
    twice[1] = copy.deepcopy(twice[0])
    no_transfer = sheet()
    for question in no_transfer:
        question["is_transfer"] = False
    # The two texts below are joined from pieces so that this file itself passes the
    # American English scan; the engine still receives the British spelling and the day-first date.
    british = _with(sheet(), 0, prompt="Problem 9001: which col" + "our does the met" + "re rule show?")
    day_first = _with(sheet(), 0, explanation="The data were taken on 25 " + "December 2030, so use that row for problem 9002.")
    fenced = _with(sheet(), 0, prompt="Problem 9003: read the figure.\n```etta-chart\n{\"funcs\": [{\"expr\": \"x\"}]}\n```")
    return [
        ("not JSON at all", "E_BAD_FILE", "{this is not JSON"),
        ("JSON inside a code fence", "E_BAD_FILE", "```json\n%s\n```\n" % json.dumps(sheet())),
        ("a JSON object without questions", "standard", {"quiz": []}),
        ("a JSON string", "standard", "\"just words\""),
        ("an empty list", "standard", []),
        ("too few questions", "standard", sheet()[:2]),
        ("the wrong number for the kind", "standard", sheet()[:6] + [mc(t.sheets, 9, transfer=True)]),
        ("no transfer question", "standard", no_transfer),
        ("a question without a type", "standard", _without(sheet(), 0, "type")),
        ("an unknown type", "standard", _with(sheet(), 0, type="matching")),
        ("a question without a prompt", "standard", _without(sheet(), 0, "prompt")),
        ("multiple choice without options", "standard", _without(sheet(), 0, "options")),
        ("one option only", "standard", _with(sheet(), 0, options=[{"id": "a", "text": "only", "isCorrect": True}])),
        ("two correct options", "standard", two_right),
        ("no correct option", "standard", none_right),
        ("option ids repeated", "standard", same_ids),
        ("an option without text", "standard", no_text),
        ("an option that is not an object", "standard", not_object),
        ("a fill-in without blanks", "standard", _without(sheet(), 5, "blanks")),
        ("a fill-in with empty blanks", "standard", _with(sheet(), 5, blanks=["", "  "])),
        ("a tolerance that is too wide", "standard", _with(sheet(), 6, tolerance=0.2)),
        ("a tolerance that is not a number", "standard", _with(sheet(), 6, tolerance="loose")),
        ("the same question twice", "standard", twice),
        ("British spelling", "standard", british),
        ("a date with the day first", "standard", day_first),
        ("a chart written into the prompt", "standard", fenced),
        ("a figure that cannot be drawn", "standard", _with(sheet(), 1, chart={"funcs": [{"expr": "x +* 2", "label": "A"}]})),
        ("a figure with an unknown key", "standard", _with(sheet(), 1, chart=dict(quizkit.FIGURE, color="red"))),
        ("a figure that is not an object", "standard", _with(sheet(), 1, chart="a parabola")),
        ("several problems at once", "standard", [{"type": "multiple_choice"}, {"prompt": "Problem 9004"}, 7]),
    ]


@scenario("quiz: files the checker refuses")
def files_the_checker_refuses(t):
    """`quiz new` with every kind of faulty quiz file, then with files that draw warnings only."""
    t.begin("Desk")
    t.ok("lesson", "start", "alg_001")
    for what, code, content in bad_quizzes(t):
        path = t.write(content, "bad%03d.json" % (t.files + 1))
        reply = t.refused("E_BAD_QUIZ" if code == "standard" else code, "quiz", "new", "alg_001", "--kind", "standard",
                          "--file", path)
        if reply.exit == 0:
            t.ok("quiz", "discard")
    t.refused("E_USAGE", "quiz", "new", "alg_001", "--kind", "essay", "--file", t.write(standard(t.new_sheet())))
    t.refused("E_USAGE", "quiz", "new", "alg_001", "--kind", "standard")
    t.refused("E_BAD_FILE", "quiz", "new", "alg_001", "--kind", "standard", "--file", t.box.path("work", "nowhere.json"))
    inside = t.put(t.inside("lessons", "quiz.json"), standard(t.new_sheet()))
    t.refused("E_BAD_FILE", "quiz", "new", "alg_001", "--kind", "standard", "--file", inside)
    t.ok("quiz", "status")

    # Files that are sealed with warnings: each is looked at and then discarded.
    number = t.new_sheet()
    five_options = standard(number)
    five_options[0]["options"].append({"id": "e", "text": "fifth choice", "isCorrect": False})
    same_text = standard(t.new_sheet())
    same_text[0]["options"][3]["text"] = same_text[0]["options"][2]["text"]
    id_as_text = standard(t.new_sheet())
    id_as_text[0]["options"][2]["text"] = "a"
    all_choice = choices(t.new_sheet(), 10, transfers=2)
    all_choice[1] = mc(t.sheets, 2)
    odd_blanks = standard(t.new_sheet())
    odd_blanks[5].update(blanks=["x = 4", "4"], common_wrong=[{"answer": "4", "misconception": "same_as_key"}, {"answer": "9"}],
                         prompt="Problem %d: solve for x and simplify. Give a single number." % (100 * t.sheets + 6))
    odd_blanks[0]["tolerance"] = 0.01
    precise = standard(t.new_sheet())
    precise[6].update(prompt="Problem %d: a ball falls for 2 s. Give its speed in m/s to two decimal places."
                             % (100 * t.sheets + 7), blanks=["19.62"], tolerance=0.05)
    text_tolerance = standard(t.new_sheet())
    text_tolerance[5].update(blanks=["north"], tolerance=0.01)
    other_names = standard(t.new_sheet())
    other_names[7]["type"] = "essay"                         # another name for a free response
    # Two options with the same text drew a warning until 1.14; a new quiz is refused for them now.
    t.refused("E_BAD_QUIZ", "quiz", "new", "alg_001", "--kind", "standard", "--file",
              t.write(same_text, "bad%03d.json" % (t.files + 1)))
    for content in (five_options, id_as_text, all_choice, odd_blanks, precise, text_tolerance, other_names):
        made = t.run("quiz", "new", "alg_001", "--kind", "standard", "--file",
                     t.write(content, "warned%03d.json" % (t.files + 1)))
        if t.expect(made.exit == 0, "a quiz sealed with warnings"):
            t.ok("quiz", "discard")


@scenario("quiz: commands out of order")
def commands_out_of_order(t):
    """Each quiz command at a moment when it cannot be run, and what the engine says."""
    t.begin("Desk")
    t.ok("lesson", "start", "alg_001")
    t.ok("quiz", "status")
    for words in (("quiz", "discard"), ("quiz", "record"), ("quiz", "submit"),
                  ("quiz", "save", "--file", t.write({"answers": {"q1": "a"}})),
                  ("quiz", "submit", "--file", t.write({"answers": {"q1": "a"}}))):
        t.refused("E_NO_PENDING_QUIZ", *words)
    quiz = standard(t.new_sheet())
    t.ok("quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(quiz))
    t.refused("E_QUIZ_PENDING", "quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(standard(t.new_sheet())))
    t.refused("E_QUIZ_PENDING", "quiz", "plan", "--kind", "mixed")
    t.refused("E_NOT_SUBMITTED", "quiz", "record")
    t.refused("E_NOT_SUBMITTED", "quiz", "record", "--file", t.write(quizkit.judgments_for(quiz)))
    t.refused("E_NOT_SUBMITTED", "quiz", "submit")
    t.ok("quiz", "discard")
    t.refused("E_NO_PENDING_QUIZ", "quiz", "discard")

    quiz = standard(t.new_sheet())
    t.ok("quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(quiz))
    t.ok("quiz", "submit", "--file", t.write(quizkit.answers_for(quiz)))
    t.refused("E_ANSWERS_IN", "quiz", "discard")
    t.refused("E_ANSWERS_IN", "quiz", "save", "--file", t.write(quizkit.answers_for(quiz)))
    t.refused("E_QUIZ_PENDING", "quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(standard(t.new_sheet())))
    t.ok("quiz", "submit", "--file", t.write(quizkit.answers_for(quiz, wrong(1))))     # a corrected transcription
    t.wait(days=5)                                                                     # submitted answers never expire
    t.ok("quiz", "status")
    t.ok("quiz", "record", "--file", t.write(quizkit.judgments_for(quiz, wrong(1))))
    t.refused("E_NO_PENDING_QUIZ", "quiz", "record")


@scenario("quiz: answers and judgments that are refused")
def answers_and_judgments_refused(t):
    """Faulty answers files and faulty judgments files, one fault at a time, on one pending
    quiz; then the judgments that are accepted after all."""
    t.begin("Desk")
    t.ok("lesson", "start", "alg_001")
    quiz = standard(t.new_sheet())
    t.ok("quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(quiz))
    good = quizkit.answers_for(quiz)["answers"]
    for code, content in (
            ("E_BAD_FILE", [1, 2, 3]),
            ("E_UNKNOWN_QUESTION", {"answers": "all of them"}),
            ("E_BAD_FILE", "{broken"),
            ("E_UNKNOWN_QUESTION", {"answers": dict(good, q11="b", extra="c")}),
            ("E_BAD_FILE", {"answers": dict(good, Q1="a")}),
            ("E_BAD_ANSWERS", {"answers": dict(good, q2=["a", "b"])}),
            ("E_BAD_ANSWERS", {"answers": dict(good, q8="x" * 4001)}),
            ("E_INCOMPLETE", {"answers": {"q1": "a"}}),
            ("E_INCOMPLETE", {"answers": {}}),
    ):
        t.refused(code, "quiz", "submit", "--file", t.write(content, "answers%03d.json" % (t.files + 1)))
    t.refused("E_BAD_FILE", "quiz", "submit", "--file", t.box.path("work", "nowhere.json"))
    t.refused("E_UNKNOWN_QUESTION", "quiz", "save", "--file", t.write({"answers": {"q99": "a"}}))
    t.ok("quiz", "save", "--file", t.write({"answers": {"q1": 2, "q6": 6006.0, "q7": None}}))     # numbers are answers too
    t.ok("quiz", "status")
    marks = {"q3": "wrong", "q5": "blank", "q6": "equivalent", "q7": "slip", "q8": 0.5}
    answers = quizkit.answers_for(quiz, marks)
    t.ok("quiz", "submit", "--file", t.write(answers))
    right = quizkit.judgments_for(quiz, marks)["judgments"]
    for code, change in (
            ("E_MISSING_JUDGMENT", {"q8": None}),
            ("E_MISSING_JUDGMENT", {"q8": {"score": 82}}),
            ("E_MISSING_JUDGMENT", {"q8": {"score": True}}),
            ("E_MISSING_JUDGMENT", {"q8": {"score": "0.5"}}),
            ("E_MISSING_JUDGMENT", {"q6": {"note": "no verdict given"}}),
            ("E_BAD_JUDGMENT", {"q1": {"override": "incorrect"}}),
            ("E_BAD_JUDGMENT", {"q1": {"verdict": "incorrect"}}),
            ("E_BAD_JUDGMENT", {"q3": {"verdict": "correct"}}),
            ("E_BAD_JUDGMENT", {"q3": {"override": "correct"}}),
            ("E_BAD_JUDGMENT", {"q3": {"override": "correct", "basis": "kindness"}}),
            ("E_BAD_JUDGMENT", {"q5": {"override": "correct", "basis": "key_error"}}),
            ("E_BAD_JUDGMENT", {"q1": {"set_aside": "boring"}}),
            ("E_BAD_JUDGMENT", {"q3": {"set_aside": "repeat"}}),
            ("E_BAD_JUDGMENT", {"q5": {"set_aside": "repeat"}}),
            ("E_BAD_JUDGMENT", {"q9": {"not_transfer": "yes"}}),
            ("E_BAD_JUDGMENT", {"q7": {"set_aside": "invalid"}}),
            ("E_UNKNOWN_QUESTION", {"q12": {"score": 1}}),
            ("E_BAD_FILE", {"Q8": {"score": 1}}),
    ):
        judgments = dict(right)
        for qid, value in change.items():
            if value is None:
                judgments.pop(qid, None)
            else:
                judgments[qid] = value
        t.refused(code, "quiz", "record", "--file", t.write({"judgments": judgments}))
    t.refused("E_BAD_FELT", "quiz", "record", "--file", t.write({"judgments": right, "felt": "easy"}))
    t.refused("E_USAGE", "quiz", "record", "--file", t.write({"judgments": right}), "--felt", "easy")
    t.refused("E_BAD_FILE", "quiz", "record", "--file", t.write([right]))
    t.refused("E_BAD_FILE", "quiz", "record", "--file", t.box.path("work", "nowhere.json"))
    everything_aside = dict((qid, {"set_aside": "repeat"}) for qid in quizkit.ids(quiz) if qid in ("q1", "q2", "q4", "q9", "q10"))
    t.run("quiz", "record", "--file", t.write({"judgments": dict(right, **everything_aside)}))
    t.ok("quiz", "status")
    t.ok("status")

    # Every question set aside: there is nothing left to record.
    t.day(1)
    quiz = choices(t.new_sheet(), 4, transfers=1)
    t.ok("quiz", "new", "alg_001", "--kind", "review", "--file", t.write(quiz))
    t.ok("quiz", "submit", "--file", t.write(quizkit.answers_for(quiz)))
    t.refused("E_BAD_JUDGMENT", "quiz", "record", "--file",
              t.write({"judgments": dict((qid, {"set_aside": "repeat"}) for qid in quizkit.ids(quiz))}))
    t.ok("quiz", "record", "--file", t.write({"judgments": {"q1": {"set_aside": "repeat"}, "q4": {"not_transfer": True},
                                                            "q2": {"not_transfer": True}, "q3": {"not_transfer": False}}}))
    t.ok("rebuild")


@scenario("quiz: left too long, damaged, and left over")
def expired_damaged_and_left_over(t):
    """A quiz that expires unanswered, a pending file that is damaged, a sealed key that is
    damaged, and a leftover copy of a quiz that is already in the record."""
    t.begin("Desk")
    t.ok("lesson", "start", "alg_001")
    quiz = standard(t.new_sheet())
    t.ok("quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(quiz))
    t.wait(hours=47)
    t.ok("quiz", "status")
    t.wait(hours=2)
    t.run("quiz", "status")
    t.refused("E_QUIZ_EXPIRED", "quiz", "submit", "--file", t.write(quizkit.answers_for(quiz)))
    t.ok("status")
    t.run("quiz", "discard")
    # After an expired quiz a new one may be sealed straight away (the old one is cleared).
    quiz = standard(t.new_sheet())
    t.ok("quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(quiz))
    t.wait(hours=50)
    quiz = standard(t.new_sheet())
    t.ok("quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(quiz))

    # The pending file is damaged.
    pending = t.inside("pending", "quiz.json")
    whole = t.read(pending)
    t.put(pending, whole[:len(whole) // 2], note="the scenario cut pending/quiz.json in half")
    t.ok("quiz", "status")                                   # says that the quiz is damaged
    t.refused("E_PENDING_CORRUPT", "quiz", "record")
    t.refused("E_PENDING_CORRUPT", "quiz", "submit", "--file", t.write(quizkit.answers_for(quiz)))
    t.ok("status")
    t.ok("doctor")
    t.ok("quiz", "discard")

    # The sealed answer key inside the pending file is damaged.
    quiz = standard(t.new_sheet())
    t.ok("quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(quiz))

    def spoil(value):
        for key in sorted(value):
            if isinstance(value[key], str) and len(value[key]) > 200:
                value[key] = value[key][:100] + "AAAA" + value[key][104:]
                return
    t.change_json(pending, spoil, "the scenario changed four characters of the sealed key in pending/quiz.json", indent=None)
    t.run("quiz", "status")
    t.run("quiz", "submit", "--file", t.write(quizkit.answers_for(quiz)))
    t.run("quiz", "record")
    t.run("quiz", "discard")

    # A quiz recorded, and its pending copy put back afterward.
    t.run("quiz", "discard")
    quiz = standard(t.new_sheet())
    t.ok("quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(quiz))
    t.ok("quiz", "submit", "--file", t.write(quizkit.answers_for(quiz)))
    kept = t.read(pending)
    t.ok("quiz", "record", "--file", t.write(quizkit.judgments_for(quiz)))
    t.put(pending, kept, note="the scenario put back the pending copy of a quiz that is already recorded")
    t.ok("quiz", "status")
    t.refused("E_ALREADY_RECORDED", "quiz", "record", "--file", t.write(quizkit.judgments_for(quiz)))
    t.ok("status")
    t.ok("doctor")
    t.run("quiz", "discard")
    t.ok("status")
    t.ok("rebuild")


@scenario("quiz: who may sit which kind")
def who_may_sit_which_kind(t):
    """Each kind of quiz asked for when the learner may not sit it, and concept names that
    match nothing or too much."""
    t.begin("Desk")

    def new(kind, *concept):
        count = quizkit.KINDS.get(kind, (6, 1))[0]
        return ("quiz", "new") + concept + ("--kind", kind, "--file", t.write(choices(t.new_sheet(), count, transfers=1)))

    t.refused("E_NO_CONCEPT", *new("standard"))
    t.refused("E_NO_CONCEPT", *new("testout"))
    t.refused("E_UNKNOWN_CONCEPT", *new("standard", "alg_999"))
    t.refused("E_UNKNOWN_CONCEPT", *new("standard", "no", "such", "topic"))
    t.refused("E_AMBIGUOUS_CONCEPT", *new("standard", "equations"))
    t.refused("E_LOCKED", *new("standard", "alg_002"))
    t.refused("E_LOCKED", "lesson", "start", "alg_002")
    t.refused("E_LOCKED", "lesson", "done", "alg_002")
    t.refused("E_NOT_ATTEMPTED", *new("review", "alg_001"))
    t.refused("E_NOT_ATTEMPTED", *new("retry", "alg_001"))
    t.refused("E_NOT_PLACED", *new("check", "alg_001"))
    t.refused("E_TESTOUT_TOO_FAR", *new("testout", "trig_007"))
    t.refused("E_TESTOUT_TOO_FAR", *new("testout", "mech_010"))
    t.refused("E_USAGE", *new("mixed", "alg_001"))
    t.refused("E_NO_PLAN", *new("mixed"))
    t.refused("E_NO_PLAN", *new("milestone"))
    t.refused("E_NOT_ENOUGH_DUE", "quiz", "plan", "--kind", "mixed")
    t.refused("E_MILESTONE_NOT_DUE", "quiz", "plan", "--kind", "milestone")
    t.refused("E_USAGE", "quiz", "plan")
    t.refused("E_USAGE", "quiz", "plan", "--kind", "standard")
    # The concept may be named by its title, in any letter case.
    t.ok(*new("standard", "Real", "Number", "System"))
    t.ok("quiz", "discard")
    t.ok(*new("standard", "real number system"))
    t.ok("quiz", "discard")

    # A test-out on one concept: failed, refused again the same day, passed the next day.
    t.testout("alg_004", marks=wrong(1, 2, 3))
    t.refused("E_TESTOUT_LIMIT", *new("testout", "alg_004"))
    t.ok("status")
    t.ok("brief", "alg_004", "--for", "lesson")
    t.day(1)
    t.testout("alg_004", marks=wrong(8))
    t.refused("E_ALREADY_ATTEMPTED", *new("testout", "alg_004"))
    t.refused("E_ALREADY_ATTEMPTED", "next", "alg_004", "--testout")
    t.refused("E_NOT_PLACED", *new("check", "alg_004"))
    t.refused("E_NOT_PLACED", *new("check", "alg_010"))
    # Faults in a quiz file that only a concept already quizzed, or one placed, can show.
    t.refused("E_BAD_QUIZ", "quiz", "new", "alg_004", "--kind", "review", "--file", t.write(standard(t.new_sheet())))
    t.refused("E_BAD_QUIZ", "quiz", "new", "alg_004", "--kind", "retry", "--file", t.write(standard(t.new_sheet())[:2]))
    t.refused("E_BAD_QUIZ", "quiz", "new", "alg_001", "--kind", "check",
              "--file", t.write(choices(t.new_sheet(), 6, transfers=2)))
    t.refused("E_BAD_QUIZ", "quiz", "new", "alg_001", "--kind", "check",
              "--file", t.write(choices(t.new_sheet(), 5, transfers=1)))
    t.ok("outline", "algebra", "--module", 1)
    t.ok("session")
    placed = "alg_001"
    t.ok("brief", placed, "--for", "check")
    t.check(placed)
    t.ok("status")
    t.ok("rebuild")


@scenario("quiz: figures in questions")
def figures_in_questions(t):
    """A quiz whose questions show a function plot, a line chart, a scatter chart and a bar
    chart: the figures are drawn into the folder, shown again by quiz status, and kept with
    the record."""
    t.begin("Desk")
    t.ok("lesson", "start", "alg_001")
    number = t.new_sheet()
    quiz = standard(number)
    quiz[0]["chart"] = quizkit.FIGURE
    quiz[1]["chart"] = {"title": "Height against time", "xlabel": "t (s)", "ylabel": "h (m)", "kind": "line",
                        "data": [{"label": "A", "points": [[0, 0], [1, 4.9], [2, 19.6], [3, 44.1]]}]}
    quiz[2]["chart"] = {"title": "Readings", "kind": "scatter",
                        "data": [{"label": "A", "points": [[1, 2], [2, 3.9], [3, 6.1]]},
                                 {"label": "B", "points": [[1, 1], [2, 1.5], [3, 2.2]]}]}
    quiz[3]["chart"] = quizkit.BARS
    quiz[7]["chart"] = {"funcs": [{"expr": "sin(x)", "label": "curve 1"}, {"expr": "1/x", "label": "curve 2"}],
                        "domain": [-6.3, 6.3], "range": [-2, 2]}
    made = t.ok("quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(quiz))
    t.ok("quiz", "status")
    marks = {"q1": "wrong", "q8": 0.4}
    t.ok("quiz", "submit", "--file", t.write(quizkit.answers_for(quiz, marks)))
    record = t.ok("quiz", "record", "--file", t.write(quizkit.judgments_for(quiz, marks)))
    t.ok("quiz", "review", record.get("quiz_id", "none"))
    t.ok("dashboard")
    # The same figure over a new problem is a new question; a discarded quiz takes its figures with it.
    again = standard(t.new_sheet())
    again[0]["chart"] = quizkit.FIGURE
    t.ok("quiz", "new", "alg_001", "--kind", "retry", "--file", t.write(again[:4] + [mc(t.sheets, 5, transfer=True)]))
    t.ok("quiz", "discard")
    t.ok("doctor")
    t.ok("rebuild")


@scenario("quiz: questions asked before")
def questions_asked_before(t):
    """A quiz that repeats an earlier one whole, in another order, under new wording, and one
    that repeats a failed test-out's questions; fresh questions are accepted."""
    t.begin("Desk")
    t.ok("lesson", "start", "alg_001")
    first_number = t.new_sheet()
    first = standard(first_number)
    t.sit("alg_001", "standard", quiz=copy.deepcopy(first), marks=wrong(3))
    t.refused("E_STALE_QUIZ", "quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(first))
    t.refused("E_STALE_QUIZ", "quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(list(reversed(first))))
    shouting = copy.deepcopy(first)
    for question in shouting:
        question["prompt"] = "  " + question["prompt"].upper() + "  "
    t.refused("E_STALE_QUIZ", "quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(shouting))
    reworded = copy.deepcopy(first)
    for question in reworded:
        question["prompt"] = question["prompt"].replace("Problem", "Exercise number")
    t.refused("E_STALE_QUIZ", "quiz", "new", "alg_001", "--kind", "standard", "--file", t.write(reworded))
    one_old = choices(t.new_sheet(), 4, transfers=1)
    one_old[0] = copy.deepcopy(first[0])
    t.refused("E_STALE_QUIZ", "quiz", "new", "alg_001", "--kind", "retry", "--file", t.write(one_old))
    t.ok("quiz", "new", "alg_001", "--kind", "retry", "--file", t.write(choices(t.new_sheet(), 4, transfers=1)))
    t.ok("quiz", "discard")
    # The questions of a failed test-out may not be asked again.
    asked = choices(t.new_sheet(), 8, transfers=2)
    t.sit("alg_004", "testout", quiz=copy.deepcopy(asked), marks=wrong(1, 2, 3, 4))
    t.day(1)
    t.refused("E_STALE_QUIZ", "quiz", "new", "alg_004", "--kind", "testout", "--file", t.write(asked))
    t.ok("quiz", "new", "alg_004", "--kind", "testout", "--file", t.write(choices(t.new_sheet(), 8, transfers=2)))
    t.ok("quiz", "discard")
    # The same questions on another concept are not a repeat.
    t.ok("quiz", "new", "alg_004", "--kind", "testout", "--file", t.write(first[:6] + first[8:]))
    t.ok("quiz", "discard")


@scenario("quiz: sheets written by hand")
def sheets_written_by_hand(t):
    """A week of study without sheets, then a mixed sheet and a milestone sheet written with
    faults (a concept that was not planned, too many questions on one concept, no concept
    named) before the sheets that are accepted; a plan made twice, and a plan left for a day."""
    t.begin("Desk", profile={"name": "Hal"})
    learner = steady("Hal")
    learner.spice = False
    planned = None
    for n in range(0, 12):
        if n:
            t.day(n)
        attempt = t.run("quiz", "plan", "--kind", "mixed")
        if attempt.exit == 0:
            planned = attempt
            break
        t.study(learner, new_limit=2, mixed=False)
    if not t.expect(planned is not None, "three reviews came due within twelve days"):
        return
    chosen = [item["id"] for item in planned["concepts"]]
    per = planned["questions"]["per_concept"]
    t.ok("quiz", "plan", "--kind", "mixed")                              # asking again gives the same plan
    t.ok("session")
    stranger = quizkit.sheet(t.new_sheet(), chosen[:-1] + ["mech_001"], per, transfer_first=True)
    t.refused("E_BAD_QUIZ", "quiz", "new", "--kind", "mixed", "--file", t.write(stranger))
    lopsided = quizkit.sheet(t.new_sheet(), [chosen[0]] * 3 + chosen[1:], per, transfer_first=True)
    t.refused("E_BAD_QUIZ", "quiz", "new", "--kind", "mixed", "--file", t.write(lopsided))
    unnamed = quizkit.sheet(t.new_sheet(), chosen, per, transfer_first=True)
    del unnamed[0]["concept_id"]
    t.refused("E_BAD_QUIZ", "quiz", "new", "--kind", "mixed", "--file", t.write(unnamed))
    t.refused("E_USAGE", "quiz", "new", chosen[0], "--kind", "mixed",
              "--file", t.write(quizkit.sheet(t.new_sheet(), chosen, per, transfer_first=True)))
    # One concept's share goes badly, another has one slip, the rest are right.
    good = quizkit.sheet(t.new_sheet(), chosen, per, transfer_first=True)
    marks = dict(("q%d" % k, "wrong") for k in range(1, per + 1))
    marks["q%d" % (per + 1)] = "slip"
    t.ok("quiz", "new", "--kind", "mixed", "--file", t.write(good))
    t.ok("quiz", "status")
    t.ok("quiz", "submit", "--file", t.write(quizkit.answers_for(good, marks)))
    record = t.ok("quiz", "record", "--file", t.write(quizkit.judgments_for(good, marks)))
    t.ok("quiz", "review", record.get("quiz_id", "none"))
    t.run("quiz", "plan", "--kind", "mixed")
    t.ok("session")
    t.ok("status")

    # The milestone: planned, left for a day (the plan is for the day it was made), planned again.
    for n in range(12, 20):
        t.day(n)
        status = t.ok("status")
        if (status.get("milestone") or {}).get("due"):
            break
        t.study(learner, new_limit=2, mixed=False)
    first_plan = t.run("quiz", "plan", "--kind", "milestone")
    if not t.expect(first_plan.exit == 0, "the milestone came due"):
        return
    t.day(20)
    stale = quizkit.sheet(t.new_sheet(), [item["id"] for item in first_plan["concepts"]], first_plan["questions"]["per_concept"])
    t.run("quiz", "new", "--kind", "milestone", "--file", t.write(stale))
    t.run("quiz", "discard")
    chosen, record = t.sheet("milestone", marks=wrong(1, 4))
    t.ok("status")
    t.refused("E_MILESTONE_NOT_DUE", "quiz", "plan", "--kind", "milestone")
    t.ok("badges")
    t.ok("rebuild")
