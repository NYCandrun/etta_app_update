"""Checks a typed fill-in-the-blank answer against the accepted answers.

Both sides are EVALUATED to a number and compared within a tolerance, so "1/2", "0.5"
and "$0.50$" all agree. A pair in which either side is not a number is compared as text.

`compare` is what grading uses, and `numeric_value` is how every other module reads a number.

What must always hold:
- Nothing here raises on any text: an unreadable answer is None or "uncertain", never an error.
- A blank is never correct.
- The key does not decide a match that holds only when the letter case or a space between two
  letters is ignored, or a tiny answer to a key of exactly 0: the tutor does ("uncertain").
- What a space, a comma or a "$" means in a number is decided in `_tokenize` and nowhere
  else: nothing deletes or tests them before the text is read.
"""

import fractions
import math
import re

from . import constants

_ASCII_DIGITS = "0123456789"
_NUMBER_CHARS = _ASCII_DIGITS + "."      # what a written number is made of
_ASCII_LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_OPERATORS = "+-*/^()"
_NAMES = {"pi": math.pi, "e": math.e, "sqrt": "sqrt"}
# The minus sign, the multiplication sign and the two raised dots, the division sign.
_SIGNS = {"\u2212": "-", "\u00d7": "*", "\u00b7": "*", "\u22c5": "*", "\u00f7": "/"}
_GREEK_PI = "\u03c0"
_ASCII_LOWER = {ord(upper): ord(upper.lower()) for upper in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}

# A written number. One with thousands separators does not start with 0: "0,125" is a decimal
# comma or two numbers, never 125.
_WRITTEN_NUMBER = re.compile(r"(?:[1-9][0-9]{0,2}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+")
# "(2,100)": the number 2100 in parentheses, or the point (2, 100). Only a person can tell.
# "(2,000)" can only be the number: nobody writes a coordinate as 000.
_PAIR_OR_NUMBER = re.compile(r"\(\s*[-\u2212]?\d{1,3},[1-9]\d{2}(?:\.\d*)?\s*\)")
# White space between two numbers, as a token.
_GAP = " "
# The most digits a whole number is kept exactly for. A finite float has at most 309 before the
# point; the bound keeps int() from refusing thousands of leading zeros.
_WHOLE_DIGITS_MAX = 400
# The most digits each part of a mixed number has: a length someone would write by hand.
_MIXED_DIGITS_MAX = 15
# In an answer compared as text: the white space between two numbers ("1 1/2 m"), and the
# spaces between two letters ("m s", meter seconds, is not "ms", milliseconds).
_DIGIT_GAP = re.compile(r"(?<=[0-9.])\s+(?=[0-9.])")
_LETTER_GAP = re.compile(r"(?<=[A-Za-z]) +(?=[A-Za-z])")
_KEPT_GAP = re.compile("%s|%s" % (_DIGIT_GAP.pattern, _LETTER_GAP.pattern))
# The longest value `_ExactParser` carries, as the bits of its numerator and denominator
# together: a power that would be longer is refused before it is worked out.
_EXACT_BITS_MAX = 4096
_EXACT_WHOLE_LIMIT = 2.0 ** 53
# Four units in the last place, relative to a number's size (see _close).
_ROUNDING_GAP = 4 * 2.0 ** -52
_EXACT_TOLERANCE = fractions.Fraction(constants.MATH_TOLERANCE)
# How deep an expression may nest and still be read: a bracket, a leading minus and an
# exponent each open one level. The same number as the chart grammar's (plotexpr.DEPTH_MAX).
DEPTH_MAX = 32


# --- the parser ----------------------------------------------------------------

def evaluate(text, finite_steps=False):
    """The value of a numeric expression, or None if `text` is not one. A mixed number is one, as
    the whole answer ("1 1/2" is 1.5).

    `finite_steps` is the stricter reading grading uses: also None when a number in the text or
    any step of the calculation was infinite, undefined, or too small to hold. Floating point
    carries on from such a step (1/(1/0) is 0, sqrt(-1)^0 is 1, and 10^(-400) is 0), but that is
    not a value the learner's arithmetic reaches."""
    tokens = _tokenize(_bare(text))
    if not tokens:
        return None
    if _GAP in tokens:
        mixed = _mixed_number(tokens)
        return None if mixed is None else float(mixed)
    parser = _Parser(tokens)
    try:
        value = parser.expr()
    except RecursionError:  # a backstop only: DEPTH_MAX stops the parser long before this
        return None
    if value is None or parser.pos != len(tokens):
        return None
    if finite_steps and parser.left_the_reals:
        return None
    return value if math.isfinite(value) else None


def _bare(text):
    # without the "x =" a learner may write before the answer
    cleaned = _strip_repeated_prefix(str(text).strip(), "x=")
    return _strip_repeated_prefix(cleaned, "x =")


def _strip_repeated_prefix(text, prefix):
    """`text` without every leading copy of `prefix` ("x=x=4" is "4")."""
    start = 0
    while text.startswith(prefix, start):       # by position: no copy of the text per prefix
        start += len(prefix)
    return text[start:]


class _Number(float):
    """A number token: the value a written number is read as, with the text it was written as
    kept ("1,000"), because a float cannot tell 2^53 + 1 from 2^53."""

    def __new__(cls, written):
        token = float.__new__(cls, written.replace(",", ""))
        token.written = written
        return token

    def whole(self):
        """The whole number this writes out in digits ("1,000" is 1000), or None when it has a decimal
        point or more digits than are kept."""
        digits = self.written.replace(",", "")
        return int(digits) if digits.isdigit() and len(digits) <= _WHOLE_DIGITS_MAX else None

    def part_of_a_mixed_number(self):
        return self.written.isdigit() and len(self.written) <= _MIXED_DIGITS_MAX


def _tokenize(text):
    """The tokens of `text`, or None when it holds anything that is not part of a numeric
    expression. Numbers become `_Number`s; operators, parentheses and "sqrt" stay strings; pi and
    e become their values.

    - One plus sign that opens the expression is dropped. No other plus sign without a value
      before it is read ("2*+3").
    - A "$" is dropped, but it does not join two numbers: "1$2" is not read as the number 12.
    - White space only separates tokens. Between two numbers it becomes the token _GAP, which the
      grammar has no place for, so "3 4" is not 34; `evaluate` reads the one exception, a mixed
      number.
    - A comma is read only inside a number, as a thousands separator, so the point "(1, 2)" is
      not the number 12."""
    tokens = []
    spaced = False
    i = 0
    while i < len(text):
        ch = _SIGNS.get(text[i], text[i])
        if ch == "$":
            i += 1
            continue
        if ch.isspace():
            spaced = True
            i += 1
            continue
        if ch in _OPERATORS:
            if ch == "(" and _PAIR_OR_NUMBER.match(text, i):
                return None
            tokens.append(ch)
            i += 1
        elif ch in _NUMBER_CHARS:
            found = _WRITTEN_NUMBER.match(text, i)
            if not found:
                return None  # "."
            i = found.end()
            if i < len(text) and text[i] in _NUMBER_CHARS + ",":
                return None  # "1.2.3", "1,0000", or a comma that separates no thousands
            if tokens and isinstance(tokens[-1], _Number):
                if not spaced:
                    return None  # "1$2"
                tokens.append(_GAP)
            tokens.append(_Number(found.group()))
        elif ch in _ASCII_LETTERS:
            start, i = i, _run_end(text, i, _ASCII_LETTERS)
            name = text[start:i]
            if name not in _NAMES:
                return None
            tokens.append(_NAMES[name])
        elif ch == _GREEK_PI:
            tokens.append(math.pi)
            i += 1
        else:
            return None
        spaced = False
    return tokens[1:] if tokens[:1] == ["+"] else tokens


def _mixed_number(tokens):
    """The value, as an exact fraction, of tokens that spell a mixed number ("-2 1/4"), else None.
    The fraction must be a proper one (3/8, not 9/8 or 1/0), which is what tells a mixed number
    from two numbers that merely sit side by side."""
    parts = tokens[1:] if tokens[0] == "-" else tokens
    if len(parts) != 5 or parts[1] != _GAP or parts[3] != "/":
        return None
    numbers = parts[0], parts[2], parts[4]
    if not all(isinstance(part, _Number) and part.part_of_a_mixed_number() for part in numbers):
        return None
    whole, numerator, denominator = (part.whole() for part in numbers)
    if not numerator < denominator:
        return None
    value = fractions.Fraction(whole * denominator + numerator, denominator)
    return -value if tokens[0] == "-" else value


def _run_end(text, start, allowed):
    end = start
    while end < len(text) and text[end] in allowed:
        end += 1
    return end


class _Parser:
    """Recursive descent over the token list; every method returns None on failure.

    expr   := term (('+' | '-') term)*
    term   := factor (('*' | '/') factor)*
    factor := '-' factor | power           a leading minus applies after the power: -2^2 is -4
    power  := atom ('^' factor)?           right-associative; the exponent may be negative: 2^-2
    atom   := number | '(' expr ')' | 'sqrt' '(' expr ')'

    Every way the grammar calls itself passes through `factor`, which counts the levels open
    and reads nothing past DEPTH_MAX."""

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0
        self.depth = 0
        # A number or a step was infinite or undefined, or a step was too small to hold.
        self.left_the_reals = False

    def seen(self, value):
        if not math.isfinite(value):
            self.left_the_reals = True
        return value

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self):
        token = self.peek()
        if token is not None:
            self.pos += 1
        return token

    def expr(self):
        total = self.term()
        while total is not None and self.peek() in ("+", "-"):
            op = self.take()
            right = self.term()
            if right is None:
                return None
            total = self.seen(total + right if op == "+" else total - right)
        return total

    def term(self):
        total = self.factor()
        while total is not None and self.peek() in ("*", "/"):
            op = self.take()
            right = self.factor()
            if right is None:
                return None
            left = total
            total = self.seen(total * right if op == "*" else _divide(total, right))
            if total == 0 and left != 0 and (op == "/" or right != 0):
                self.left_the_reals = True  # too small for a float: not really 0
        return total

    def factor(self):
        if self.depth > DEPTH_MAX:
            return None
        self.depth += 1
        if self.peek() == "-":
            self.take()
            value = self.factor()
            value = None if value is None else -value
        else:
            value = self.power()
        self.depth -= 1
        return value

    def power(self):
        base = self.atom()
        if base is None or self.peek() != "^":
            return base
        self.take()
        exponent = self.factor()
        if exponent is None:
            return None
        value = self.seen(_power(base, exponent))
        if value == 0 and base != 0:
            self.left_the_reals = True  # too small for a float: the result is not really 0
        return value

    def atom(self):
        token = self.take()
        if isinstance(token, float):
            return self.seen(token)  # a number with hundreds of digits is read as infinity
        if token == "(":
            return self._closing_paren(self.expr())
        if token == "sqrt":
            if self.take() != "(":
                return None
            value = self._closing_paren(self.expr())
            return None if value is None else self.seen(_sqrt(value))
        return None

    def _closing_paren(self, value):
        if value is None or self.take() != ")":
            return None
        return value


class _ExactParser(_Parser):
    """The same grammar worked out in exact fractions, for `_exact_match`. None, as on any
    failure, for what has no exact value here (pi, e, a square root, a power that is not a whole
    number) and for a value longer than _EXACT_BITS_MAX."""

    def seen(self, value):
        return value if _bits(value) <= _EXACT_BITS_MAX else None

    def term(self):
        total = self.factor()
        while total is not None and self.peek() in ("*", "/"):
            op = self.take()
            right = self.factor()
            if right is None or (op == "/" and right == 0):
                return None
            total = self.seen(total * right if op == "*" else total / right)
        return total

    def power(self):
        base = self.atom()
        if base is None or self.peek() != "^":
            return base
        self.take()
        exponent = self.factor()
        if exponent is None or exponent.denominator != 1 or (base == 0 and exponent < 0):
            return None
        if _bits(base) * abs(exponent) > _EXACT_BITS_MAX:
            return None
        return base ** exponent

    def atom(self):
        token = self.take()
        if isinstance(token, _Number) and len(token.written) <= _WHOLE_DIGITS_MAX:
            digits, _, decimals = token.written.replace(",", "").partition(".")
            return fractions.Fraction(int(digits + decimals), 10 ** len(decimals))
        if token == "(":
            return self._closing_paren(self.expr())
        return None


def _bits(value):
    return value.numerator.bit_length() + value.denominator.bit_length()


# Float operations that never raise, unlike Python's own: 1/0 is infinity and sqrt(-1) is NaN.
# `_Parser.seen` notes such a value, which can still lead to a finite result.

def _divide(a, b):
    """x/0 is an infinity with the sign of both sides, and 0/0 (or NaN/0) is NaN."""
    try:
        return a / b
    except ZeroDivisionError:
        if a == 0 or math.isnan(a):
            return math.nan
        return math.copysign(math.inf, a) * math.copysign(1.0, b)


def _sqrt(value):
    try:
        return math.sqrt(value)
    except ValueError:
        return math.nan


def _power(base, exponent):
    """NaN for a negative base with a fractional power, and an infinity (negative for a negative
    base and an odd power) for zero to a negative power or a result too large to hold."""
    try:
        return math.pow(base, exponent)
    except (ValueError, OverflowError):
        pass
    if math.isinf(exponent):
        return math.inf  # 0^(-infinity), which Python before 3.11 refuses; floor() would raise
    whole = exponent == math.floor(exponent)
    if base < 0 and not whole:
        return math.nan
    odd = whole and math.fmod(exponent, 2.0) != 0
    negative = math.copysign(1.0, base) < 0 and odd
    return -math.inf if negative else math.inf


# --- the text form, closeness and `equivalent` -------------------------------

def normalize(text):
    """The text form with everything ignored that may be: `_text_form`, in lower case, without
    the spaces between letters."""
    return _LETTER_GAP.sub("", _text_form(text)).translate(_ASCII_LOWER)


def _text_form(text):
    """What `compare` matches text on: trimmed, without a trailing "=", "$" signs or spaces, but
    with what makes two answers different. Case is kept (mW and MW differ by 10^9), and so are
    the spaces between two letters ("m s" is not "ms") and between two numbers ("1 1/2 m" is not
    "11/2 m"). A trailing "=" stays when it is the whole answer or the end of a relation sign."""
    out = str(text).strip()
    cut = out.rstrip("=").strip()
    if cut and cut[-1] not in "<>!":
        out = cut
    pieces = _KEPT_GAP.split(out.replace("$", ""))
    return " ".join(piece.replace(" ", "") for piece in pieces)


def _close(x, y):
    """Whether two numbers agree to MATH_TOLERANCE, relative to their size.

    There is no absolute allowance, which would accept any small number for any other (0 for G),
    except when `y`, the accepted value, is exactly 0, for float residue such as 0.1+0.2-0.3.
    `compare` leaves that case to the tutor, because the same allowance fits a wrong small answer.

    Two different whole numbers are never close (1000000008 is not 1000000007), unless float
    rounding itself can make the gap (_ROUNDING_GAP): 8.2*10^15 comes out as 8199999999999999, one
    away from 82*10^14."""
    if x == y:
        return True
    diff = abs(x - y)
    if _exact_whole(x) and _exact_whole(y) and diff > _ROUNDING_GAP * max(abs(x), abs(y)):
        return False
    tolerance = constants.MATH_TOLERANCE
    if y == 0:
        return diff <= tolerance
    return diff <= tolerance * max(abs(x), abs(y))


def _exact_whole(value):
    """True for a whole number small enough for a float to hold exactly."""
    return abs(value) < _EXACT_WHOLE_LIMIT and value == math.floor(value)


def equivalent(a, b):
    """Same number, or (if either side is not numeric) same text: a looser comparison than
    `compare`. Nothing in the engine calls it; it is kept for tests."""
    x, y = evaluate(a), evaluate(b)
    if x is not None and y is not None:
        return _close(x, y)
    return normalize(a) == normalize(b)


# --- what grading uses -------------------------------------------------------

def numeric_value(text):
    """The number the engine reads in `text`, an answer or a key alike, or None when it is not
    readable as one: `evaluate` with every step held to the real numbers."""
    return evaluate(text, finite_steps=True)


def compare(answer, accepted, tolerance=None):
    """Grade `answer` against the accepted answers.

    "correct"   - equivalent to one of them
    "incorrect" - the answer is empty, or it and at least one accepted answer are both numbers
                  and they differ
    "uncertain" - the answer, or every accepted answer, cannot be read as a number ("2pi",
                  "(1, 2)", "3 4", "10^(-400)"), or the texts match only when case ("5 mW" for
                  "5 MW") or a space between two letters is ignored, or the key is exactly 0 and
                  the answer a tiny number that is not 0; the tutor decides before any verdict is
                  shown

    `tolerance` is a fill-in question's relative tolerance (0 < t <= TOLERANCE_MAX), so a learner
    who rounds 9.81 to 9.8 is not marked wrong. None keeps the exact rule (`_close`); two whole
    numbers both written out in digits are then compared exactly, however large."""
    answer = "" if answer is None else str(answer)
    if not answer.strip():
        return "incorrect"
    value = numeric_value(answer)
    accepted_values = [numeric_value(item) for item in accepted]
    relative = usable_tolerance(tolerance)
    text = _text_form(answer)
    whole = None if relative or value is None else _whole_number(answer)
    for_the_tutor = False
    for item, item_value in zip(accepted, accepted_values):
        if value is not None and item_value is not None:
            item_whole = None if whole is None else _whole_number(item)
            if item_whole is not None:
                # Digits against digits: a float cannot tell 2^53 + 1 from 2^53.
                match = "correct" if whole == item_whole else None
            else:
                match = _number_match(value, item_value, relative, tolerance)
                if match == "correct":
                    match = _exact_match(answer, item, relative, tolerance)
        else:
            match = _text_match(answer, text, item)
        if match == "correct":
            return "correct"
        for_the_tutor = for_the_tutor or match == "uncertain"
    if for_the_tutor:
        return "uncertain"
    if value is not None and any(v is not None for v in accepted_values):
        return "incorrect"
    return "uncertain"


def _whole_number(text):
    """The whole number that `text` writes out in digits ("1,000", "x = -12", "$40$"), or None for
    anything else (a decimal point, an operator)."""
    tokens = _tokenize(_bare(text)) or []
    negative = tokens[:1] == ["-"]
    digits = tokens[1:] if negative else tokens
    if len(digits) != 1 or not isinstance(digits[0], _Number):
        return None
    whole = digits[0].whole()
    return -whole if negative and whole is not None else whole


def _exact_match(answer, item, relative, tolerance):
    """How an answer that matches the accepted answer `item` as a float stands against it once
    both are worked out exactly: "correct", "uncertain" (for the tutor) or None (no match).

    A float loses a small part beside a large one: "(10^16 + 2.5) - 10^16" is 2.0 and exactly 5/2.
    The exact values are held to the rule the floats were (`_number_match`), except that without a
    tolerance two whole numbers that differ are never the same: there is no float rounding here.

    `compare` asks this once the floats have matched, so it only ever takes a credit away: the
    answer above is not credited for a key of 2, and is still marked incorrect for a key of 2.5.
    When either side has no exact value the match stands."""
    exact, accepted = exact_value(answer), exact_value(item)
    if exact is None or accepted is None or exact == accepted:
        return "correct"
    if accepted == 0:
        return "uncertain" if abs(exact) <= _EXACT_TOLERANCE else None
    allowed = 0
    if relative:
        allowed = fractions.Fraction(min(float(tolerance), constants.TOLERANCE_MAX)) * abs(accepted)
    elif exact.denominator == accepted.denominator == 1:
        return None
    # In fractions throughout: an exact value may be too large to turn back into a float.
    crumb = _EXACT_TOLERANCE * max(abs(exact), abs(accepted))
    return "correct" if abs(exact - accepted) <= allowed + crumb else None


def exact_value(text):
    """`text` as an exact fraction, a mixed number included, or None when `_ExactParser` cannot
    give one."""
    tokens = _tokenize(_bare(text))
    if not tokens:
        return None
    if _GAP in tokens:
        return _mixed_number(tokens)
    parser = _ExactParser(tokens)
    try:
        value = parser.expr()
    except RecursionError:
        return None
    return value if parser.pos == len(tokens) else None


def _number_match(value, accepted_value, relative, tolerance):
    """For a pair of numbers: "correct", "uncertain" (for the tutor) or None (no match)."""
    if accepted_value == 0 and value != 0:
        # Float residue or a wrong small number (an electron's charge for a net force of 0):
        # only a person can tell. A relative tolerance allows nothing around 0.
        return "uncertain" if _close(value, accepted_value) else None
    if relative:
        if value == accepted_value or within_tolerance(value, accepted_value, tolerance):
            return "correct"
        return None
    return "correct" if _close(value, accepted_value) else None


def _text_match(answer, text, item):
    """For a pair in which either side is not a number: "correct" when the texts match as written
    (`text` is the answer's `_text_form`), "uncertain" when they match only by `normalize`, else
    None."""
    if text and text == _text_form(item):
        return "correct"
    if normalize(answer) == normalize(item):
        return "uncertain"
    return None


def within_tolerance(value, accepted, tolerance):
    """True when `value` lies within the relative `tolerance` of `accepted`. The allowance has no
    absolute floor, which would accept 0 for G = 6.67e-11. A tolerance above TOLERANCE_MAX is held
    to TOLERANCE_MAX."""
    if not usable_tolerance(tolerance):
        return False
    allowed = min(float(tolerance), constants.TOLERANCE_MAX) * abs(accepted)
    # Exactly at the edge counts, whatever floating point makes of the subtraction.
    crumb = constants.MATH_TOLERANCE * max(abs(value), abs(accepted))
    return abs(value - accepted) <= allowed + crumb


def usable_tolerance(tolerance):
    """True for a tolerance a question may carry: a finite number above 0."""
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)):
        return False
    try:
        return math.isfinite(tolerance) and tolerance > 0
    except OverflowError:
        return False
