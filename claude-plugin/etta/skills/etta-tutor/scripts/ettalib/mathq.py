"""Checks a typed fill-in-the-blank answer against the accepted answers (`compare`).

Both sides are evaluated to a number, so "1/2", "0.5" and "$0.50$" all agree; a pair in which either
side is not a number is compared as text. Nothing here raises, whatever the text.
"""

import fractions
import math
import re

from . import constants

_ASCII_DIGITS = "0123456789"
_NUMBER_CHARS = _ASCII_DIGITS + "."
_ASCII_LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_OPERATORS = "+-*/^()"
_NAMES = {"pi": math.pi, "e": math.e, "sqrt": "sqrt"}
# The minus sign, the multiplication sign and the two raised dots, the division sign.
_SIGNS = {"\u2212": "-", "\u00d7": "*", "\u00b7": "*", "\u22c5": "*", "\u00f7": "/"}
_GREEK_PI = "\u03c0"
_ASCII_LOWER = {ord(upper): ord(upper.lower()) for upper in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}

# A number with thousands separators cannot start with 0: "0,125" is a decimal comma or two numbers, never 125.
_WRITTEN_NUMBER = re.compile(r"(?:[1-9][0-9]{0,2}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+")
# "(2,100)": the number 2100 in parentheses, or the point (2, 100). Only a person can tell.
# "(2,000)" can only be the number.
_PAIR_OR_NUMBER = re.compile(r"\(\s*[-\u2212]?\d{1,3},[1-9]\d{2}(?:\.\d*)?\s*\)")
# White space between two numbers, as a token.
_GAP = " "
# A longer number has no exact value here: int() refuses thousands of digits.
_WHOLE_DIGITS_MAX = 400
# Of each part of a mixed number.
_MIXED_DIGITS_MAX = 15
# The spaces that count in an answer compared as text: "1 1/2 m" is not "11/2 m", and "m s" (meter
# seconds) is not "ms".
_DIGIT_GAP = re.compile(r"(?<=[0-9.])\s+(?=[0-9.])")
_LETTER_GAP = re.compile(r"(?<=[A-Za-z]) +(?=[A-Za-z])")
_KEPT_GAP = re.compile("%s|%s" % (_DIGIT_GAP.pattern, _LETTER_GAP.pattern))
# The largest fraction `_ExactParser` works with, in bits of numerator and denominator together.
_EXACT_BITS_MAX = 4096
_EXACT_WHOLE_LIMIT = 2.0 ** 53
# Four units in the last place, relative to a number's size.
_ROUNDING_GAP = 4 * 2.0 ** -52
_EXACT_TOLERANCE = fractions.Fraction(constants.MATH_TOLERANCE)
# How deep an expression may nest: a bracket, a leading minus and an exponent each open one level.
DEPTH_MAX = 32


# --- the parser ----------------------------------------------------------------

def evaluate(text, finite_steps=False):
    """The value of a numeric expression or a mixed number ("1 1/2" is 1.5), or None if `text` is neither.

    With `finite_steps`, also None when a number or a step was infinite, undefined or too small for a float.
    Floating point would carry on to a wrong value (1/(1/0) is 0, sqrt(-1)^0 is 1)."""
    tokens = _tokenize(_bare(text))
    if not tokens:
        return None
    if _GAP in tokens:
        mixed = _mixed_number(tokens)
        return None if mixed is None else float(mixed)
    parser = _Parser(tokens)
    try:
        value = parser.expr()
    except RecursionError:  # a backstop: DEPTH_MAX stops the parser long before this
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
    while text.startswith(prefix, start):
        start += len(prefix)
    return text[start:]


class _Number(float):
    """A number token. It keeps the text it was written as, because a float cannot tell 2^53 + 1 from 2^53."""

    def __new__(cls, written):
        token = float.__new__(cls, written.replace(",", ""))
        token.written = written
        return token

    def whole(self):
        """The whole number this writes out ("1,000" is 1000), or None with a decimal point or too many digits."""
        digits = self.written.replace(",", "")
        return int(digits) if digits.isdigit() and len(digits) <= _WHOLE_DIGITS_MAX else None

    def part_of_a_mixed_number(self):
        return self.written.isdigit() and len(self.written) <= _MIXED_DIGITS_MAX


def _tokenize(text):
    """The tokens of `text`, or None when it holds anything that is not part of a numeric
    expression. Numbers become `_Number`s; operators, parentheses and "sqrt" stay strings; pi and
    e become their values.

    White space between two numbers becomes the token _GAP, which the grammar has no place for: "3 4" is
    not 34. A comma is read only as a thousands separator: the point "(1, 2)" is not 12. A "$" is dropped
    but does not join two numbers. One plus sign that opens the expression is dropped."""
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
    The fraction must be a proper one, which tells a mixed number from two numbers side by side."""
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

    All recursion passes through `factor`, which holds it to DEPTH_MAX."""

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
            self.left_the_reals = True  # too small for a float: not really 0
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
    """The same grammar, worked out in exact fractions. A value with no exact fraction here (pi, e, a square
    root, a fractional power) or longer than _EXACT_BITS_MAX is a failure, so it gives None."""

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

def _divide(a, b):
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
    """base^exponent. 0^0 is NaN, not 1: in calculus it is an indeterminate form, so it is not a finished answer."""
    if base == 0 and exponent == 0:
        return math.nan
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
    """`_text_form` in lower case, without the spaces between letters."""
    return _LETTER_GAP.sub("", _text_form(text)).translate(_ASCII_LOWER)


def _text_form(text):
    """What `compare` matches text on: without a trailing "=", "$" signs or the spaces that do not count.
    Case is kept (mW is not MW). A trailing "=" stays when it is the whole answer or ends a relation sign."""
    out = str(text).strip()
    cut = out.rstrip("=").strip()
    if cut and cut[-1] not in "<>!":
        out = cut
    pieces = _KEPT_GAP.split(out.replace("$", ""))
    return " ".join(piece.replace(" ", "") for piece in pieces)


def _close(x, y):
    """Whether two numbers agree to MATH_TOLERANCE, relative to their size.

    An absolute tolerance would accept any small number for any other (0 for G). One is used only when `y`,
    the accepted value, is exactly 0, to allow float residue such as sqrt(2)^2 - 2.
    Two different whole numbers are never close (1000000008 is not 1000000007), unless float rounding
    alone can explain the difference: 8.2*10^15 comes out as 8199999999999999."""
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
    """Same number, or (if either side is not numeric) same text. Only tests call it."""
    x, y = evaluate(a), evaluate(b)
    if x is not None and y is not None:
        return _close(x, y)
    return normalize(a) == normalize(b)


# --- what grading uses -------------------------------------------------------

def numeric_value(text):
    """The number the engine reads in `text`, an answer or a key alike, or None."""
    return evaluate(text, finite_steps=True)


def compare(answer, accepted, tolerance=None):
    """Grade `answer` against the accepted answers.

    "correct"   - equivalent to one of them
    "incorrect" - the answer is empty, or it and at least one accepted answer are both numbers
                  and they differ
    "uncertain" - the tutor decides: the answer, or every accepted answer, cannot be read as a number
                  ("2pi", "3 4"), or the texts match only when case ("5 mW" for "5 MW") or a space
                  between two letters is ignored, or the key is exactly 0 and the answer a tiny number

    `tolerance` is a fill-in question's relative tolerance. None allows only for rounding (`_close`)."""
    answer = "" if answer is None else str(answer)
    if not answer.strip():
        return "incorrect"
    value = numeric_value(answer)
    accepted_values = [numeric_value(item) for item in accepted]
    relative = usable_tolerance(tolerance)
    text = _text_form(answer)
    exact = None if value is None else exact_value(answer)
    for_the_tutor = False
    for item, item_value in zip(accepted, accepted_values):
        if value is not None and item_value is not None:
            item_exact = None if exact is None else exact_value(item)
            if item_exact is not None:
                match = _exact_match(exact, item_exact, relative, tolerance)
            else:
                match = _number_match(value, item_value, relative, tolerance)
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


def _exact_match(exact, accepted, relative, tolerance):
    """`_number_match` for two exact fractions. A float loses a small part beside a large one:
    "(10^16 + 2.5) - 10^16" comes out as 2.0, not 5/2. Without a tolerance, two whole numbers that differ
    never match, because fractions have no rounding to allow for."""
    if exact == accepted:
        return "correct"
    if accepted == 0:
        return "uncertain" if abs(exact) <= _EXACT_TOLERANCE else None
    allowed = 0
    if relative:
        allowed = fractions.Fraction(min(float(tolerance), constants.TOLERANCE_MAX)) * abs(accepted)
    elif exact.denominator == accepted.denominator == 1:
        return None
    # Compared as fractions: an exact value may be too large for a float.
    crumb = _EXACT_TOLERANCE * max(abs(exact), abs(accepted))
    return "correct" if abs(exact - accepted) <= allowed + crumb else None


def exact_value(text):
    """`text` as an exact fraction, or None when `_ExactParser` cannot give one."""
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
        # Float residue or a wrong small number (an electron's charge for a net force of 0): only a
        # person can tell.
        return "uncertain" if _close(value, accepted_value) else None
    if relative:
        if value == accepted_value or within_tolerance(value, accepted_value, tolerance):
            return "correct"
        return None
    return "correct" if _close(value, accepted_value) else None


def _text_match(answer, text, item):
    """For a pair in which either side is not a number: "correct", "uncertain" (for the tutor) or None
    (no match). `text` is the answer's `_text_form`."""
    if text and text == _text_form(item):
        return "correct"
    if normalize(answer) == normalize(item):
        return "uncertain"
    return None


def within_tolerance(value, accepted, tolerance):
    if not usable_tolerance(tolerance):
        return False
    allowed = min(float(tolerance), constants.TOLERANCE_MAX) * abs(accepted)
    # An answer exactly at the edge counts, even when float rounding puts it just outside.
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
