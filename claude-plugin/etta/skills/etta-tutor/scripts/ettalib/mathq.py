"""Checks a typed fill-in-the-blank answer against the accepted answers.

Port of the desktop app's `grading/math_eq.rs`. Both sides are EVALUATED to a
number and compared within a tolerance, so "1/2", "0.5" and "$0.50$" all agree.
Anything the small parser cannot read falls back to a text comparison.

`evaluate` reproduces the Rust behavior exactly, quirks included, and
`equivalent` is the app's comparison built on it. Grading does not use either
directly: `compare` is what grading uses, and it drops the app's quirks that
credited a wrong answer or refused a right one:

- the absolute allowance of MATH_TOLERANCE near zero (any small number matched
  any other: a power-of-ten slip on G was "correct"). `equivalent` keeps it
  only for a key of exactly 0, and `compare` sends that case to the tutor;
- the case-blind text match (mW for MW);
- the deleted space between two numbers ("1 1/2" was read as 11/2, and "3 4"
  as 34). A whole number, a space and a proper fraction is read as the mixed
  number it is (1 1/2 is 1.5); any other two numbers side by side are not a
  number at all;
- the dropped trailing "=" when it is the answer ("=" became empty, so a blank
  matched it) or the end of a relation sign ("<=" became "<");
- a value reached through infinity or an undefined step (1/(1/0) came out as 0);
- two different whole numbers called equal because they are within one part
  in 10^9 of each other (1000000008 for 1000000007), or because a float cannot
  tell them apart (2^53 + 1 for 2^53, both written out in digits);
- a comma read as a thousands separator where it is not one ("0,125" was 125, and
  the point "(2,100)" was 2100);
- a product, quotient or power too small for a float, which came out as 0
  ("10^(-400)" for a key of 0).

`compare` adds a third outcome, "uncertain", for answers the parser could not
read and for texts that match only when case is ignored, so the tutor
adjudicates them instead of the key deciding. A blank is never correct.

This parser is separate from `plotexpr` (the chart grammar), but the two agree on
the order of operations: a power is worked out before a leading minus, so -2^2
is -(2^2) = -4, as in standard notation, and (-2)^2 is 4.

What this module owns: reading one typed answer or one accepted answer as a number
or as text, and the three-way comparison built on that. It knows nothing about
questions, quizzes or the learner's record.

What it must never do: raise on any text (an unreadable answer is None or
"uncertain", never an error), credit a blank, or let a key decide a match that
needs the letter case, or the rule for a key of 0, ignored: those go to the tutor.

What a reviewer should hold it to:
- `evaluate` and `equivalent` stay the app's behavior, quirks included; every
  correction of a quirk lives in `numeric_value`, `_text_form`, `_close` or `compare`.
- `compare` returns "correct", "incorrect" or "uncertain" and nothing else, and
  "incorrect" only when both sides were read as numbers.
- An expression nests at most DEPTH_MAX deep (brackets, signs in a row and powers of
  powers each count), wherever `evaluate` is called from: `_Parser.factor` counts the
  levels, and every way the parser calls itself passes through it. A deeper one is
  unreadable.

Reading order: `evaluate` with `_tokenize` and `_Parser` (the app's parser), then
`normalize`, `_text_form`, `_close` and `equivalent` (the app's comparison), then
`numeric_value` and `compare` (what grading uses), then the tolerance helpers.
"""

import math
import re

from . import constants

_ASCII_DIGITS = "0123456789"
_NUMBER_CHARS = _ASCII_DIGITS + "."      # what a written number is made of
_ASCII_LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
_OPERATORS = "+-*/^()"
_NAMES = {"pi": math.pi, "e": math.e, "sqrt": "sqrt"}
_ASCII_LOWER = {ord(upper): ord(upper.lower()) for upper in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}

# A number written with thousands separators, e.g. 1,000 or 12,345,678. It does not start
# with 0: "0,125" is a decimal comma or two numbers, never 125.
_THOUSANDS = re.compile(r"(?<![\d.,])[1-9]\d{0,2}(?:,\d{3})+(?![\d,])")
# "(2,100)": the number 2100 in parentheses, or the point (2, 100). Only a person can tell.
# "(2,000)" can only be the number: nobody writes a coordinate as 000.
_PAIR_OR_NUMBER = re.compile(r"\(\s*-?\d{1,3},[1-9]\d{2}\s*\)")
# A whole number written out in digits, once the text is cleaned the way `evaluate` cleans it.
# A finite float has at most 309 digits before the point; the bound keeps int() from refusing
# a longer run of digits (thousands of leading zeros).
_WHOLE_NUMBER = re.compile(r"-?[0-9]{1,400}\Z")
# White space with a digit (or a decimal point) on each side: two numbers side by side,
# as in "1 1/2" or "3 4". Any white space counts, a non-breaking space included.
_DIGIT_GAP = re.compile(r"(?<=[0-9.])\s+(?=[0-9.])")
# A mixed number: an optional minus, a whole number, white space, numerator/denominator
# (each of a length someone would write by hand).
_MIXED_NUMBER = re.compile(r"(-?)\s*([0-9]{1,15})\s+([0-9]{1,15})\s*/\s*([0-9]{1,15})\Z")
# Whole numbers below this size are held exactly by a float.
_EXACT_WHOLE_LIMIT = 2.0 ** 53
# Two whole numbers this close, relative to their size, may be one number that float rounding
# split (four units in the last place); a wider gap is two different whole numbers.
_ROUNDING_GAP = 4 * 2.0 ** -52
# How deep an expression may nest and still be read: a bracket, a leading minus and an
# exponent each open one level, so ((1)) is 2 deep, --1 is 2 and 2^3^2 is 2. The same number
# as the chart grammar's (plotexpr.DEPTH_MAX), and far more than anyone types.
DEPTH_MAX = 32


# --- the Rust `eval` ---------------------------------------------------------

def evaluate(text, finite_steps=False):
    """The value of a numeric expression, or None if `text` is not one.

    `finite_steps` is the stricter reading grading uses: also None when a number in
    the text or any step of the calculation was infinite or undefined, or when a product,
    quotient or power of nonzero numbers was too small to hold and came out as 0. Floating
    point carries on from such a step (1/(1/0) is 0, sqrt(-1)^0 is 1, and 10^(-400) is 0),
    but that is not a value the learner's arithmetic reaches."""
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
    except RecursionError:  # a backstop only: DEPTH_MAX stops the parser long before this
        return None
    if value is None or parser.pos != len(tokens):
        return None  # unreadable, or junk left over after the expression
    if finite_steps and parser.left_the_reals:
        return None
    return value if math.isfinite(value) else None


def _strip_repeated_prefix(text, prefix):
    """`text` without every leading copy of `prefix` ("x=x=4" is "4")."""
    while text.startswith(prefix):
        text = text[len(prefix):]
    return text


def _tokenize(text):
    """The tokens of `text`, or None when it holds anything that is not part of a numeric
    expression. Numbers become floats; operators, parentheses and "sqrt" stay strings; the
    names pi and e become their values."""
    tokens = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch in _OPERATORS:
            tokens.append(ch)
            i += 1
        elif ch in _NUMBER_CHARS:
            start, i = i, _run_end(text, i, _NUMBER_CHARS)
            try:
                tokens.append(float(text[start:i]))
            except ValueError:  # "." or "1.2.3"
                return None
        elif ch in _ASCII_LETTERS:
            start, i = i, _run_end(text, i, _ASCII_LETTERS)
            name = text[start:i]
            if name not in _NAMES:
                return None  # an unknown word, so not a numeric expression
            tokens.append(_NAMES[name])
        else:
            return None
    return tokens


def _run_end(text, start, allowed):
    """The index just past the run of `allowed` characters that begins at `start`."""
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

    Every way the grammar calls itself (a bracket, a leading minus, an exponent) passes
    through `factor`, which counts the levels open and reads nothing past DEPTH_MAX.
    """

    def __init__(self, tokens):
        """Start at the first of `tokens` (the list `_tokenize` made)."""
        self.tokens = tokens
        self.pos = 0
        self.depth = 0  # levels of nesting open at this point (see DEPTH_MAX)
        # A number or a step was infinite or undefined, or a step was too small to hold.
        self.left_the_reals = False

    def seen(self, value):
        """`value`, noting it when it is not a finite number."""
        if not math.isfinite(value):
            self.left_the_reals = True
        return value

    def peek(self):
        """The next token without taking it, or None at the end."""
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def take(self):
        """The next token, moving past it; None at the end (the position then stays)."""
        token = self.peek()
        if token is not None:
            self.pos += 1
        return token

    def expr(self):
        """A sum or difference of terms, worked out left to right."""
        total = self.term()
        while total is not None and self.peek() in ("+", "-"):
            op = self.take()
            right = self.term()
            if right is None:
                return None
            total = self.seen(total + right if op == "+" else total - right)
        return total

    def term(self):
        """A product or quotient of factors, worked out left to right."""
        total = self.factor()
        while total is not None and self.peek() in ("*", "/"):
            op = self.take()
            right = self.factor()
            if right is None:
                return None
            left = total
            total = self.seen(total * right if op == "*" else _divide(total, right))
            if total == 0 and left != 0 and (op == "/" or right != 0):
                self.left_the_reals = True  # too small for a float: the result is not really 0
        return total

    def factor(self):
        """A power, or the negative of a factor (so -2^2 is -4, and --2 is 2). None when
        the expression nests more than DEPTH_MAX deep: every caller passes a None on, so the
        whole text is then unreadable."""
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
        """An atom, raised to a factor when a "^" follows (2^3^2 is 2^(3^2))."""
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
        """A number, an expression in parentheses, or sqrt of one."""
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
        """`value` once its closing parenthesis has been taken; None when it is missing."""
        if value is None or self.take() != ")":
            return None
        return value


# Rust floats never raise: 1/0 is infinity and sqrt(-1) is NaN, and such a value
# can still lead to a finite result (1/(1/0) is 0). These helpers give Python's
# float operations the same behavior.

def _divide(a, b):
    """a / b as a float that never raises: x/0 is an infinity with the sign of both
    sides, and 0/0 (or NaN/0) is NaN."""
    try:
        return a / b
    except ZeroDivisionError:
        if a == 0 or math.isnan(a):
            return math.nan
        return math.copysign(math.inf, a) * math.copysign(1.0, b)


def _sqrt(value):
    """The square root; NaN for a negative number, where Python would raise."""
    try:
        return math.sqrt(value)
    except ValueError:
        return math.nan


def _power(base, exponent):
    """base ** exponent as a float that never raises: NaN for a negative base with a
    fractional power, and an infinity (negative for a negative base and an odd power) for
    zero to a negative power or a result too large to hold."""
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
    """Text form used when a side is not numeric: trimmed, no trailing '=' after an
    expression, no '$' or spaces (but see `_text_form`), ASCII lower case."""
    return _text_form(text).translate(_ASCII_LOWER)


def _text_form(text):
    """normalize() without the lower-casing: what `compare` matches text on.

    Case carries meaning in a unit or symbol (mW and MW differ by 10^9), so
    `compare` treats a match that needs the case ignored as uncertain.

    Two things the app threw away are kept, because each made different answers equal.
    A trailing "=" goes ("4 =" is 4) unless it is the whole answer or the end of a
    relation sign: "=", "<=", ">=" and "!=" stay as written. Spaces go, except that
    white space between two numbers stays as one space: "1 1/2 m" is not "11/2 m"."""
    out = str(text).strip()
    cut = out.rstrip("=").strip()
    if cut and cut[-1] not in "<>!":
        out = cut
    pieces = _DIGIT_GAP.split(out.replace("$", ""))
    return " ".join(piece.replace(" ", "") for piece in pieces)


def _close(x, y):
    """Relative tolerance; an absolute allowance (MATH_TOLERANCE) only when `y`,
    the accepted value, is exactly 0, so float residue such as 0.1+0.2-0.3 is
    close to a key of 0 (`compare` does not credit that by itself: the same
    allowance fits a wrong small answer, so the tutor judges it).

    There is no absolute allowance otherwise: it would accept any small number
    for any other small number (4.5*10^(-11) for 4.5*10^(-10), 0 for G).

    Two different whole numbers are never close. The tolerance is for rounding in
    decimal arithmetic, and a float holds a whole number below 2^53 exactly, so
    1000000008 is simply not 1000000007. The one exception is a gap that float
    rounding itself can make: from about 4.5*10^15 up every float is a whole number,
    so 8.2*10^15 lands on 8199999999999999, one away from 82*10^14, and that is the
    same number written another way. Such a gap (a few units in the last place)
    goes on to the relative test."""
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
    """True for a whole number small enough (below 2^53) for a float to hold exactly."""
    return abs(value) < _EXACT_WHOLE_LIMIT and value == math.floor(value)


def equivalent(a, b):
    """The Rust `equivalent`: same number, or (if either side is not numeric) same text."""
    x, y = evaluate(a), evaluate(b)
    if x is not None and y is not None:
        return _close(x, y)
    return normalize(a) == normalize(b)


# --- what grading uses -------------------------------------------------------

def numeric_value(text):
    """The number grading reads in `text`, or None: `evaluate`, made strict.

    The Rust parser deletes every comma (thousands separators), so it reads the
    point "(1, 2)" as the number 12. Trusting that would mark "(1, 23)" equal
    to "(12, 3)", so a comma that is not a thousands separator makes the text
    unreadable here and it is compared as text instead. So does one comma inside
    parentheses with a number of three digits after it: "(2,100)" may be the point
    (2, 100).

    It deletes every space too, so it reads the mixed number "1 1/2" as 11/2.
    Here a whole number, a space and a proper fraction is the mixed number it
    looks like (1 1/2 is 1.5, and -2 1/4 is -2.25), in an answer and in a key
    alike. Any other text with two numbers side by side ("3 4", "1 000",
    "1 3/2") is unreadable, and so is one whose value is reached through
    infinity, an undefined step ("1/(1/0)") or a step too small to hold ("10^(-400)").
    """
    text = str(text)
    if "," in _THOUSANDS.sub("", text) or _PAIR_OR_NUMBER.search(text):
        return None
    mixed = _mixed_number(text)
    if mixed is not None:
        return mixed
    if _DIGIT_GAP.search(text):
        return None
    return evaluate(text, finite_steps=True)


def _mixed_number(text):
    """The value of a mixed number such as "1 1/2", "-2 1/4" or "x = $3 3/8$", else None.

    The fraction must be a proper one (3/8, not 9/8 or 1/0), which is what tells a
    mixed number from two numbers that merely sit side by side."""
    cleaned = _strip_repeated_prefix(str(text).strip(), "x=")
    cleaned = _strip_repeated_prefix(cleaned, "x =")
    found = _MIXED_NUMBER.match(cleaned.replace("$", "").strip())
    if not found:
        return None
    whole, numerator, denominator = (int(digits) for digits in found.groups()[1:])
    if not numerator < denominator:
        return None
    value = (whole * denominator + numerator) / denominator
    return -value if found.group(1) else value


def compare(answer, accepted, tolerance=None):
    """Grade `answer` against the accepted answers.

    "correct"   - equivalent to one of them
    "incorrect" - the answer is empty (checked first: a blank matches no key), or
                  it and at least one accepted answer are both numbers and they
                  differ (a real numeric mismatch)
    "uncertain" - the parser could not read one side (e.g. "2pi", "(1, 2)",
                  "2x+1", "3 4", "1/(1/0)", "10^(-400)"), or the texts match only when case is
                  ignored ("5 mW" for "5 MW"), or the key is exactly 0 and the
                  answer is a tiny number that is not 0 ("1.6*10^(-19)", or the
                  float residue of "0.1+0.2-0.3"); the tutor decides before any
                  verdict is shown

    `tolerance` is a fill-in question's relative tolerance (0 < t <= TOLERANCE_MAX):
    a number within t * |accepted| of an accepted number is correct, so a learner
    who rounds 9.81 to 9.8 is not marked wrong. None keeps the exact rule
    (`_close`: equal to about one part in 10^9, so a power-of-ten slip on a
    small value is never accepted; two whole numbers both written out in digits
    are compared exactly, however large).
    """
    answer = "" if answer is None else str(answer)
    if not answer.strip():
        return "incorrect"
    value = numeric_value(answer)
    accepted_values = [numeric_value(item) for item in accepted]
    relative = usable_tolerance(tolerance)
    text = _text_form(answer)
    whole = None if relative or value is None else _whole_number(answer)
    for_the_tutor = False  # a match the key cannot be trusted to decide
    for item, item_value in zip(accepted, accepted_values):
        if value is not None and item_value is not None:
            item_whole = None if whole is None else _whole_number(item)
            if item_whole is not None:
                # Digits against digits: a float cannot tell 2^53 + 1 from 2^53.
                match = "correct" if whole == item_whole else None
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


def _whole_number(text):
    """The whole number that `text` writes out in digits ("1,000", "x = -12", "$40$"), as an
    int, or None for anything else (a decimal point, an operator).

    Only for text `numeric_value` has read as a number: a comma in it is then a thousands
    separator. The text is cleaned the way `evaluate` cleans it."""
    cleaned = _strip_repeated_prefix(str(text).strip(), "x=")
    cleaned = _strip_repeated_prefix(cleaned, "x =")
    cleaned = "".join(ch for ch in cleaned if ch not in "$," and not ch.isspace())
    return int(cleaned) if _WHOLE_NUMBER.match(cleaned) else None


def _number_match(value, accepted_value, relative, tolerance):
    """How a numeric answer stands against one numeric accepted answer: "correct",
    "uncertain" (for the tutor) or None (no match).

    `relative` says whether the question carries a usable `tolerance`. With one, the
    answer is right when it is the accepted number or within the tolerance of it."""
    if relative:
        if value == accepted_value or within_tolerance(value, accepted_value, tolerance):
            return "correct"
        return None
    if accepted_value == 0 and value != 0:
        # Within MATH_TOLERANCE of a key of 0 is float residue or a wrong small
        # number (an electron's charge for a net force of 0); only a person can tell.
        return "uncertain" if _close(value, accepted_value) else None
    return "correct" if _close(value, accepted_value) else None


def _text_match(answer, text, item):
    """How an answer stands against one accepted answer when either is not a number:
    "correct" when the texts match as written (`text` is the answer's `_text_form`),
    "uncertain" when they match only with the letter case ignored, else None."""
    if text and text == _text_form(item):
        return "correct"
    if normalize(answer) == normalize(item):
        return "uncertain"
    return None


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
