"""The quiz files, answers and judgments a tutor writes, and a learner who answers them.

A quiz is a list of question dictionaries in the engine's own format. Every sheet has a
number, and every question a problem number of its own (100 times the sheet's number plus
its place on the sheet) that is written in its prompt: the engine refuses a question it has
asked this learner before (by the numbers in its prompt, its options and its answer), so
every question must be new.

How the learner does on a sheet is given as marks, {question id: mark}. A question with no
mark is answered right. The marks:

    "wrong"         the wrong answer a known misconception gives (the option that names it,
                    or the fill-in's common wrong answer); judged with that error pattern
    "slip"          another wrong answer; judged with a pattern and a note of the tutor's own
    "blank"         left blank
    0.0 to 1.0      the score of a free response (0.7 or more counts as right)
    "key_error"     a wrong answer by the key that the tutor overrides: the key was wrong
    "equivalent"    a right answer in a form the checker does not accept (the option's text in
                    capitals, a number in e-notation), which the tutor overrides or confirms
    "odd_wrong"     an answer the checker cannot read, which the tutor judges wrong
    "text"          a multiple-choice question answered with the option's exact text
    "repeat"        answered right, and set aside by the tutor as a repeat of an earlier question
    "not_transfer"  answered right, and marked by the tutor as not really a transfer question

A Learner turns a skill between 0 and 1 into marks with the scenario's own dice (Tutor.pick),
so the same scenario always gets the same answers.
"""

ORDINALS = ("first", "second", "third", "fourth")
KNOWN_SLIP = "drops_the_negative_sign"
KINDS = {"standard": (10, 2), "review": (5, 1), "retry": (4, 1), "testout": (8, 2), "check": (6, 1)}

FIGURE = {"title": "Two curves", "xlabel": "x", "ylabel": "y", "domain": [-3, 3],
          "funcs": [{"expr": "x^2", "label": "A"}, {"expr": "2*x+1", "label": "B"}]}
BARS = {"title": "Counts", "xlabel": "group", "ylabel": "count", "kind": "bar", "categories": ["P", "Q", "R"],
        "data": [{"label": "A", "points": [[0, 3], [1, 5], [2, 2]]}]}


# --- questions ----------------------------------------------------------------------------------

def mc(sheet, k, transfer=False, concept_id=None, chart=None, difficulty=2):
    right = "abcd"[(sheet + k) % 4]
    options, named = [], False
    for index, letter in enumerate("abcd"):
        option = {"id": letter, "text": "%s choice" % ORDINALS[index], "isCorrect": letter == right}
        if letter != right and not named:
            option["misconception"] = KNOWN_SLIP
            named = True
        options.append(option)
    question = {"type": "multiple_choice",
                "prompt": "Problem %d: which of the four choices is right?" % (100 * sheet + k),
                "options": options, "explanation": "Work it through step by step for sheet %d." % sheet,
                "difficulty": difficulty, "is_transfer": transfer}
    if concept_id:
        question["concept_id"] = concept_id
    if chart:
        question["chart"] = chart
    return question


def fib(sheet, k, transfer=False, concept_id=None, tolerance=None):
    key = 1000 * sheet + k
    question = {"type": "fill_in_blank",
                "prompt": "Problem %d: what is %d plus %d? Give a single number." % (100 * sheet + k, 1000 * sheet, k),
                "blanks": [str(key)],
                "common_wrong": [{"answer": str(1000 * sheet - k), "misconception": "subtracts_instead_of_adding"}],
                "explanation": "Add the two numbers.", "difficulty": 2, "is_transfer": transfer}
    if tolerance:
        question["prompt"] = ("Problem %d: a cart covers %d m in 2 s. Give its average speed in m/s."
                              % (100 * sheet + k, 2 * key))
        question["tolerance"] = tolerance
    if concept_id:
        question["concept_id"] = concept_id
    return question


def free(sheet, k, transfer=False, concept_id=None):
    question = {"type": "free_response",
                "prompt": "Problem %d: explain in two or three sentences why the method works." % (100 * sheet + k),
                "rubric": "1 point: names the idea. 1 point: gives a correct example. 1 point: the reasoning is coherent.",
                "explanation": "The idea, an example, and the reasoning that joins them.",
                "difficulty": 3, "is_transfer": transfer}
    if concept_id:
        question["concept_id"] = concept_id
    return question


# --- sheets -------------------------------------------------------------------------------------

def standard(sheet):
    """Ten questions: q1 to q5 multiple choice, q6 and q7 fill-in (q7 with a tolerance), q8 a
    free response, q9 and q10 multiple-choice transfer questions. Every fourth sheet shows a
    figure with q2."""
    quiz = [mc(sheet, k, chart=FIGURE if (k == 2 and sheet % 4 == 0) else None) for k in range(1, 6)]
    quiz += [fib(sheet, 6), fib(sheet, 7, tolerance=0.01), free(sheet, 8)]
    quiz += [mc(sheet, k, transfer=True, difficulty=3) for k in (9, 10)]
    return quiz


def choices(sheet, n, transfers=1, concept_ids=None):
    """`n` questions, the last `transfers` of them transfer questions: multiple choice, except
    that the second is a fill-in. `concept_ids` names the concept each question tests."""
    quiz = []
    for k in range(1, n + 1):
        cid = concept_ids[(k - 1) % len(concept_ids)] if concept_ids else None
        make = fib if k == 2 else mc
        quiz.append(make(sheet, k, transfer=k > n - transfers, concept_id=cid))
    return quiz


def sheet(number, concepts, per_concept, transfer_first=False):
    """A mixed, milestone or placement sheet: `per_concept` questions on each concept."""
    quiz, k = [], 0
    for cid in concepts:
        for n in range(1, per_concept + 1):
            k += 1
            quiz.append(mc(number, k, transfer=transfer_first and n == 1, concept_id=cid))
    return quiz


def usual(kind, sheet_number, n=None, transfers=None):
    """The sheet a tutor usually writes for a kind of quiz on one concept."""
    if kind == "standard" and n is None:
        return standard(sheet_number)
    count, usual_transfers = KINDS[kind]
    return choices(sheet_number, n or count, usual_transfers if transfers is None else transfers)


def ids(quiz):
    return ["q%d" % number for number in range(1, len(quiz) + 1)]


# --- answers and judgments --------------------------------------------------------------------------

def _answer(question, qid, mark):
    kind = question["type"]
    if mark == "blank":
        return ""
    if kind == "multiple_choice":
        right = next(option for option in question["options"] if option["isCorrect"])
        named = next(option for option in question["options"] if option.get("misconception"))
        plain = next(option for option in question["options"] if not option["isCorrect"] and not option.get("misconception"))
        if mark in ("wrong", "key_error") or (_is_number(mark) and mark < 0.7):
            return named["id"]
        if mark == "slip":
            return plain["id"]
        if mark == "text":
            return right["text"]
        if mark == "equivalent":
            return right["text"].upper()
        if mark == "odd_wrong":
            return "none of these"
        return right["id"]
    if kind == "fill_in_blank":
        key = question["blanks"][0]
        if mark == "wrong" or (_is_number(mark) and mark < 0.7):
            return question["common_wrong"][0]["answer"]
        if mark in ("slip", "key_error"):
            return key + "9"
        if mark == "equivalent":
            return "%s.%se%d" % (key[0], key[1:], len(key) - 1)
        if mark == "odd_wrong":
            return "3 4"
        return key
    return "My reasoning for %s: the idea, an example, and why it holds." % qid


def answers_for(quiz, marks=None):
    marks = marks or {}
    return {"answers": dict((qid, _answer(question, qid, marks.get(qid))) for qid, question in zip(ids(quiz), quiz))}


def _is_number(mark):
    return isinstance(mark, (int, float)) and not isinstance(mark, bool)


def _judgment(question, qid, mark):
    kind = question["type"]
    if mark == "blank":
        return None
    out = {}
    if kind == "free_response":
        score = mark if _is_number(mark) else {"wrong": 0.3, "slip": 0.5, "odd_wrong": 0.0}.get(mark, 1.0)
        out["score"] = score
        out["feedback"] = "Rubric points earned: %d of 3." % int(round(score * 3))
        if score < 0.7:
            out["error_pattern"] = "states_the_rule_without_a_reason"
            out["note"] = "gave the rule for %s but no example or reason" % qid
    elif mark == "wrong" or (_is_number(mark) and mark < 0.7):
        pattern = KNOWN_SLIP if kind == "multiple_choice" else "subtracts_instead_of_adding"
        out.update({"error_pattern": pattern, "note": "redoing %s with that slip gives exactly the answer written" % qid})
    elif mark == "slip":
        out.update({"error_pattern": "arithmetic_slip", "note": "cause unclear on %s; ask in the review" % qid})
    elif mark == "key_error":
        out.update({"override": "correct", "basis": "key_error", "feedback": "The key was wrong; the answer given is right."})
    elif mark == "equivalent":
        out.update({"override": "correct", "basis": "equivalent_answer", "feedback": "The same value in another form."})
    elif mark == "odd_wrong":
        out.update({"verdict": "incorrect", "error_pattern": "answers_another_question",
                    "note": "the answer to %s could not be read as what was asked" % qid})
    if mark == "repeat":
        out["set_aside"] = "repeat"
    if mark == "not_transfer":
        out["not_transfer"] = True
    return out or None


def judgments_for(quiz, marks=None):
    marks = marks or {}
    out = {}
    for qid, question in zip(ids(quiz), quiz):
        judgment = _judgment(question, qid, marks.get(qid))
        if judgment:
            out[qid] = judgment
    return {"judgments": out}


def wrong(*numbers, **more):
    """Marks: these question numbers wrong, as {"q3": "wrong", ...}; `how` gives another mark."""
    how = more.get("how", "wrong")
    return dict(("q%d" % number, how) for number in numbers)


# --- a learner ----------------------------------------------------------------------------------------

class Learner(object):
    """How a simulated learner answers.

    skill        the chance of answering a question right on an ordinary concept
    hard_share   the share of concepts this learner finds hard (chosen by the dice, per concept)
    hard_skill   the chance of a right answer on a hard concept's first quiz; each later quiz on
                 the same concept adds `gain` to it, up to `skill`
    retries      take the same-day retry a result offers
    felt_every   say that a quiz felt hard on every so many review quizzes (0: never)
    spice        add the rarer marks now and then (an override, a set-aside, a not-transfer)
    """

    def __init__(self, name, skill=0.92, hard_share=0.0, hard_skill=0.45, gain=0.2, retries=True, felt_every=0,
                 spice=True):
        self.name, self.skill, self.hard_share, self.hard_skill = name, skill, hard_share, hard_skill
        self.gain, self.retries, self.felt_every, self.spice = gain, retries, felt_every, spice
        self.quizzes = {}           # concept id -> quizzes taken so far
        self.reviews = 0

    def chance(self, tutor, cid):
        hard = self.hard_share and tutor.pick(self.name, "hard", cid) % 100 < self.hard_share * 100
        if not hard:
            return self.skill
        return min(self.skill, self.hard_skill + self.gain * self.quizzes.get(cid, 0))

    def marks(self, tutor, cid, kind):
        """Marks for the usual sheet of this kind, which will be the tutor's next sheet."""
        count = KINDS[kind][0]
        chance = self.chance(tutor, cid)
        self.quizzes[cid] = self.quizzes.get(cid, 0) + 1
        return self._marks(tutor, tutor.sheets + 1, ["q%d" % k for k in range(1, count + 1)], chance,
                           transfer_from=count - KINDS[kind][1] + 1, free=8 if kind == "standard" else None)

    def marks_for_share(self, tutor, cid, question_ids):
        chance = self.chance(tutor, cid)
        self.quizzes[cid] = self.quizzes.get(cid, 0) + 1
        return self._marks(tutor, tutor.sheets, question_ids, chance, transfer_from=None, free=None)

    def _marks(self, tutor, sheet_number, question_ids, chance, transfer_from, free):
        marks = {}
        for qid in question_ids:
            number = int(qid[1:])
            roll = tutor.pick(self.name, "answer", sheet_number, qid) % 1000
            style = tutor.pick(self.name, "style", sheet_number, qid) % 100
            if roll < chance * 1000:
                if not self.spice:
                    continue
                if style < 2:
                    marks[qid] = "repeat"
                elif style < 5 and transfer_from and number >= transfer_from:
                    marks[qid] = "not_transfer"
                elif style < 8 and number != free:
                    marks[qid] = "text" if number != 2 and number not in (6, 7) else "equivalent"
                continue
            if number == free:
                marks[qid] = (0.0, 0.3, 0.5, 0.6)[style % 4]
            elif self.spice and style < 8:
                marks[qid] = "key_error"
            elif style < 20:
                marks[qid] = "blank"
            elif style < 45:
                marks[qid] = "slip"
            elif self.spice and style < 50:
                marks[qid] = "odd_wrong"
            else:
                marks[qid] = "wrong"
        return marks

    def felt(self, tutor):
        self.reviews += 1
        if self.felt_every and self.reviews % self.felt_every == 0:
            return "hard" if (self.reviews // self.felt_every) % 2 else "ok"
        return None

    def lesson(self, tutor):
        """How the lesson went: the options of `lesson done`."""
        roll = tutor.pick(self.name, "lesson", tutor.sheets) % 4
        if roll == 0:
            return {}
        if roll == 1:
            return {"rungs": 2, "worked": "analogy"}
        if roll == 2:
            return {"rungs": 1, "worked": "worked example"}
        return {"rungs": 3, "worked": "diagram", "notes": "# Lesson notes\n\nThe learner asked for one more example.\n"}
