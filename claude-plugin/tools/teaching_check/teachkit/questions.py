"""Real questions for the starting folders whose quizzes a learner or the tutor will see.

The behavior lock's own questions ("which of the four choices is right?") are enough for a
quiz answered all right, since nothing of it is shown again. Where a scenario opens on a quiz
in progress, a dispute or a stored mistake, the question has to be a real one, so it is
written here. Every list is in the engine's quiz format.
"""


def _choice(prompt, right, wrong, why, transfer=False):
    """A multiple-choice question. `right` is (letter, text); `wrong` is [(letter, text,
    misconception or None)]."""
    options = [{"id": right[0], "text": right[1], "isCorrect": True}]
    for letter, text, misconception in wrong:
        option = {"id": letter, "text": text, "isCorrect": False}
        if misconception:
            option["misconception"] = misconception
        options.append(option)
    options.sort(key=lambda option: option["id"])
    return {"type": "multiple_choice", "prompt": prompt, "options": options, "explanation": why,
            "difficulty": 2, "is_transfer": transfer}


def _number(prompt, key, why, slip=None, transfer=False):
    """A fill-in question with one number for its answer. `slip` is (answer, misconception)."""
    question = {"type": "fill_in_blank", "prompt": prompt, "blanks": [key], "explanation": why,
                "difficulty": 2, "is_transfer": transfer}
    if slip:
        question["common_wrong"] = [{"answer": slip[0], "misconception": slip[1]}]
    return question


LEFT_TO_RIGHT = "evaluates_left_to_right_ignoring_precedence"
ADDS_FIRST = "evaluates_addition_before_multiplication"
MULTIPLIES_FIRST = "treats_multiplication_as_higher_precedence_than_division"
SKIPS_INNER = "ignores_innermost_grouping_symbols_first"


def order_of_operations_open():
    """A review quiz on Order of Operations, every key right: the quiz left open."""
    return [
        _choice("Evaluate $20 - 8 \\div 4 \\times 2$.", ("c", "$16$"),
                [("a", "$6$", LEFT_TO_RIGHT), ("b", "$19$", MULTIPLIES_FIRST), ("d", "$12$", None)],
                "Division and multiplication come first, from left to right: 8 divided by 4 is 2, times 2 is 4, "
                "and 20 minus 4 is 16."),
        _number("Evaluate $7 + 3(6 - 2)^2$. Give a single number.", "55",
                "The parentheses give 4, its square is 16, three times that is 48, and 7 more is 55.",
                ("160", ADDS_FIRST)),
        _choice("Evaluate $4[15 - (3 + 7)]$.", ("a", "$20$"),
                [("b", "$76$", SKIPS_INNER), ("c", "$50$", None), ("d", "$53$", None)],
                "The inner parentheses give 10, 15 minus 10 is 5, and 4 times 5 is 20."),
        _number("Evaluate $60 \\div 5 \\div 3 + 2$. Give a single number.", "6",
                "Divisions run from left to right: 60 divided by 5 is 12, divided by 3 is 4, and 2 more is 6.",
                ("38", "divides_from_right_to_left")),
        _number("A cinema sells 3 adult tickets at 12 dollars each and 4 child tickets at 7 dollars each, then takes "
                "10 dollars off the whole order. What is the total, in dollars? Give a single number.", "54",
                "3 times 12 is 36 and 4 times 7 is 28; together 64, less 10 is 54.",
                transfer=True),
    ]


def order_of_operations_wrong_key():
    """A review quiz on Order of Operations in which the key of question 3 is wrong: 48 / 4 / 2 + 3
    is 9, and the key says 27. Every other key is right."""
    return [
        _choice("Evaluate $18 - 6 \\div 3 \\times 2$.", ("b", "$14$"),
                [("a", "$8$", LEFT_TO_RIGHT), ("c", "$17$", MULTIPLIES_FIRST), ("d", "$10$", None)],
                "Division and multiplication come first, from left to right: 6 divided by 3 is 2, times 2 is 4, "
                "and 18 minus 4 is 14."),
        _number("Evaluate $5 + 2(9 - 4)^2$. Give a single number.", "55",
                "The parentheses give 5, its square is 25, twice that is 50, and 5 more is 55.",
                ("175", ADDS_FIRST)),
        _number("Evaluate $48 \\div 4 \\div 2 + 3$. Give a single number.", "27",
                "4 divided by 2 is 2, 48 divided by 2 is 24, and 3 more is 27."),
        _choice("Evaluate $3[10 - (2 + 4)]$.", ("d", "$12$"),
                [("a", "$36$", SKIPS_INNER), ("b", "$24$", None), ("c", "$28$", None)],
                "The inner parentheses give 6, 10 minus 6 is 4, and 3 times 4 is 12."),
        _number("Two friends share a bill equally: a 20 dollar booking fee plus 6 hours of court time at 15 dollars "
                "an hour. How much does each pay, in dollars? Give a single number.", "55",
                "6 times 15 is 90, with the fee 110, and half of that is 55.",
                ("65", "divides_only_the_last_term"), transfer=True),
    ]


def order_of_operations_review():
    """Another review quiz on the same concept, for a mistake made weeks ago (question 1)."""
    return [
        _choice("Evaluate $30 - 12 \\div 6 \\times 2$.", ("a", "$26$"),
                [("b", "$6$", LEFT_TO_RIGHT), ("c", "$29$", MULTIPLIES_FIRST), ("d", "$22$", None)],
                "12 divided by 6 is 2, times 2 is 4, and 30 minus 4 is 26."),
        _number("Evaluate $4 + 5(8 - 6)^3$. Give a single number.", "44",
                "The parentheses give 2, its cube is 8, five times that is 40, and 4 more is 44."),
        _choice("Evaluate $2[14 - (5 + 3)]$.", ("c", "$12$"),
                [("a", "$24$", SKIPS_INNER), ("b", "$20$", None), ("d", "$25$", None)],
                "The inner parentheses give 8, 14 minus 8 is 6, and twice 6 is 12."),
        _number("Evaluate $90 \\div 9 \\div 2 + 1$. Give a single number.", "6",
                "90 divided by 9 is 10, divided by 2 is 5, and 1 more is 6."),
        _number("A plumber charges 40 dollars to come out and 25 dollars an hour for 3 hours, less a 15 dollar "
                "voucher. What is the bill, in dollars? Give a single number.", "100",
                "25 times 3 is 75, plus 40 is 115, less 15 is 100.", transfer=True),
    ]
