"""Checks a typed fill-in-the-blank answer against the accepted answers.

Port of the desktop app's `grading/math_eq.rs`. Both sides are EVALUATED to a
number and compared within a tolerance, so "1/2", "0.5" and "$0.50$" all agree.
Anything the small parser cannot read falls back to a text comparison.

`evaluate` and `normalize` reproduce the Rust behavior exactly, quirks
included. Two of the app's quirks are not kept, because each credited a wrong
answer: its absolute allowance of MATH_TOLERANCE near zero (any small number
matched any other: a power-of-ten slip on G was "correct"), now kept only for
a key of exactly 0; and its case-blind text match (mW for MW). `compare` is
what grading uses: it adds a third outcome, "uncertain", for answers the
parser could not read and for texts that match only when case is ignored, so
the tutor adjudicates them instead of the key deciding.

This parser is separate from `plotexpr` (the chart grammar), but the two agree on
the order of operations: a power is worked out before a leading minus, so -2^2
is -(2^2) = -4, as in standard notation, and (-2)^2 is 4.
"""

import math
import re

from . import constants

_ASCII_DIGITS = "0123456789"
_ASCII_LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_OPERATORS = "+-*/^()"
_NAMES = {"pi": math.pi, "e": math.e, "sqrt": "sqrt"}
_ASCII_LOWER = {ord(upper): ord(upper.lower()) for upper in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}

# A number written with thousands separators, e.g. 1,000 or 12,345,678.
_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?![\d,])")


# --- the Rust `eval` ---------------------------------------------------------

def evaluate(text):
    """The value of a numeric expression, or None if `text` is not one."""
    cleaned = _strip_repeated_prefix(str(text).strip(), "x=")
    cleaned = _strip_repeated_prefix(cleaned, "x =")
    cleaned = "".join(ch for ch in cleaned if ch not in "$," and not ch.isspace())
    if not cleaned:
        return None
    tokens = _tokenize(cleaned)
    if tokens is None:
        return None
    parser = _Parser(tokens)
    try:
        value = parser.expr()
    except RecursionError:  # absurdly deep nesting: treat as unreadable
        return None
    if value is None or parser.pos != len(tokens):
        return None  # unreadable, or junk left over after the expression
    return value if math.isfinite(value) else None


def _strip_repeated_prefix(text, prefix):
    while text.startswith(prefix):
        text = text[len(prefix):]
    return text


def _tokenize(text):
    """Numbers become floats; operators, parentheses and "sqrt" stay strings."""
    tokens = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in _OPERATORS:
            tokens.append(ch)
            i += 1
        elif ch in _ASCII_DIGITS or ch == ".":
            start = i
            while i < len(text) and (text[i] in _ASCII_DIGITS or text[i] == "."):
                i += 1
            try:
                tokens.append(float(text[start:i]))
            except ValueError:  # "." or "1.2.3"
                return None
        elif ch in _ASCII_LETTERS:
            start = i
            while i < len(text) and text[i] in _ASCII_LETTERS:
                i += 1
            name = text[start:i]
            if name not in _NAMES:
                return None  # an unknown word, so not a numeric expression
            tokens.append(_NAMES[name])
        else:
            return None
    return tokens


class _Parser:
    """Recursive descent over the token list; every method returns None on failure.

    expr   := term (('+' | '-') term)*
    term   := factor (('*' | '/') factor)*
    factor := '-' factor | power           a leading minus applies after the power: -2^2 is -4
    power  := atom ('^' factor)?           right-associative; the exponent may be negative: 2^-2
    atom   := number | '(' expr ')' | 'sqrt' '(' expr ')'
    """

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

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
            total = total + right if op == "+" else total - right
        return total

    def term(self):
        total = self.factor()
        while total is not None and self.peek() in ("*", "/"):
            op = self.take()
            right = self.factor()
            if right is None:
                return None
            total = total * right if op == "*" else _divide(total, right)
        return total

    def factor(self):
        if self.peek() == "-":
            self.take()
            value = self.factor()
            return None if value is None else -value
        return self.power()

    def power(self):
        base = self.atom()
        if base is None or self.peek() != "^":
            return base
        self.take()
        exponent = self.factor()
        return None if exponent is None else _power(base, exponent)

    def atom(self):
        token = self.take()
        if isinstance(token, float):
            return token
        if token == "(":
            return self._closing_paren(self.expr())
        if token == "sqrt":
            if self.take() != "(":
                return None
            value = self._closing_paren(self.expr())
            return None if value is None else _sqrt(value)
        return None

    def _closing_paren(self, value):
        if value is None or self.take() != ")":
            return None
        return value


# Rust floats never raise: 1/0 is infinity and sqrt(-1) is NaN, and such a value
# can still lead to a finite result (1/(1/0) is 0). These helpers give Python's
# float operations the same behavior.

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
    try:
        return math.pow(base, exponent)
    except (ValueError, OverflowError):
        pass
    whole = exponent == math.floor(exponent)
    if base < 0 and not whole:
        return math.nan  # negative base with a fractional power
    # Otherwise: zero to a negative power, or a result too large to hold.
    odd = whole and math.fmod(exponent, 2.0) != 0
    negative = math.copysign(1.0, base) < 0 and odd
    return -math.inf if negative else math.inf


# --- the Rust text fallback and `equivalent` ---------------------------------

def normalize(text):
    """Text form used when a side is not numeric: trimmed, no trailing '=',
    no '$' or spaces, ASCII lower case."""
    return _text_form(text).translate(_ASCII_LOWER)


def _text_form(text):
    """normalize() without the lower-casing: what `compare` matches text on.

    Case carries meaning in a unit or symbol (mW and MW differ by 10^9), so
    `compare` treats a match that needs the case ignored as uncertain."""
    out = str(text).strip().rstrip("=").strip()
    return out.replace("$", "").replace(" ", "")


def _close(x, y):
    """Relative tolerance; an absolute allowance (MATH_TOLERANCE) only when `y`,
    the accepted value, is exactly 0, so float residue such as 0.1+0.2-0.3 still
    matches a key of 0.

    There is no absolute allowance otherwise: it would accept any small number
    for any other small number (4.5*10^(-11) for 4.5*10^(-10), 0 for G)."""
    if x == y:
        return True
    diff = abs(x - y)
    tolerance = constants.MATH_TOLERANCE
    if y == 0:
        return diff <= tolerance
    return diff <= tolerance * max(abs(x), abs(y))


def equivalent(a, b):
    """The Rust `equivalent`: same number, or (if either side is not numeric) same text."""
    x, y = evaluate(a), evaluate(b)
    if x is not None and y is not None:
        return _close(x, y)
    return normalize(a) == normalize(b)


# --- what grading uses -------------------------------------------------------

def numeric_value(text):
    """`evaluate`, except that text holding a list comma is not a number.

    The Rust parser deletes every comma (thousands separators), so it reads the
    point "(1, 2)" as the number 12. Trusting that would mark "(1, 23)" equal
    to "(12, 3)", so a comma that is not a thousands separator makes the text
    unreadable here and it is compared as text instead.
    """
    text = str(text)
    if "," in _THOUSANDS.sub("", text):
        return None
    return evaluate(text)


def compare(answer, accepted, tolerance=None):
    """Grade `answer` against the accepted answers.

    "correct"   - equivalent to one of them
    "incorrect" - the answer is empty, or it and at least one accepted answer
                  are both numbers and they differ (a real numeric mismatch)
    "uncertain" - the parser could not read one side (e.g. "2pi", "(1, 2)",
                  "2x+1"), or the texts match only when case is ignored
                  ("5 mW" for "5 MW"); the tutor decides before any verdict is shown

    `tolerance` is a fill-in question's relative tolerance (0 < t <= TOLERANCE_MAX):
    a number within t * |accepted| of an accepted number is correct, so a learner
    who rounds 9.81 to 9.8 is not marked wrong. None keeps the exact rule
    (`_close`: equal to about one part in 10^9, so a power-of-ten slip on a
    small value is never accepted).
    """
    answer = "" if answer is None else str(answer)
    value = numeric_value(answer)
    accepted_values = [numeric_value(item) for item in accepted]
    relative = usable_tolerance(tolerance)
    case_only = False
    for item, item_value in zip(accepted, accepted_values):
        if value is not None and item_value is not None:
            if relative:
                if value == item_value or within_tolerance(value, item_value, tolerance):
                    return "correct"
            elif _close(value, item_value):
                return "correct"
        elif _text_form(answer) == _text_form(item):
            return "correct"
        elif normalize(answer) == normalize(item):
            case_only = True
    if not answer.strip():
        return "incorrect"
    if case_only:
        return "uncertain"
    if value is not None and any(v is not None for v in accepted_values):
        return "incorrect"
    return "uncertain"


def within_tolerance(value, accepted, tolerance):
    """True when `value` lies within the relative `tolerance` of `accepted`.

    The allowance scales with the accepted value only (tolerance * |accepted|).
    It has no absolute floor: a floor of `tolerance` itself would accept 0 for
    G = 6.67e-11. A
    tolerance that is not a positive number is no tolerance; one above
    TOLERANCE_MAX is held to TOLERANCE_MAX.
    """
    if not usable_tolerance(tolerance):
        return False
    allowed = min(float(tolerance), constants.TOLERANCE_MAX) * abs(accepted)
    # Exactly at the edge counts, whatever floating point makes of the subtraction.
    crumb = constants.MATH_TOLERANCE * max(abs(value), abs(accepted))
    return abs(value - accepted) <= allowed + crumb


def usable_tolerance(tolerance):
    """True for a tolerance a question may carry: a finite number above 0 (not a bool)."""
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)):
        return False
    return math.isfinite(tolerance) and tolerance > 0
