"""Checks a typed fill-in-the-blank answer against the accepted answers.

Both sides are EVALUATED to a number and compared within a tolerance, so "1/2", "0.5"
and "$0.50$" all agree. Anything the small parser cannot read falls back to a text
comparison.

How a text is read: `_tokenize` settles everything in it that is not arithmetic (white
space, the "$", the comma), `_Parser` works out the tokens, and `evaluate` runs the two.
`numeric_value` is `evaluate` held to the real numbers at every step, and it is the one
way in: `compare` and every other module read a number through it.

The module began as a port of the desktop app's `grading/math_eq.rs`. That app was a
prototype with no users, so nothing here is held to its behavior any more. `equivalent`
is what is left of the app's comparison; the engine does not use it (it is kept for the
tests that state their cases through it). `compare` is what grading uses, and it has
none of the app's quirks that credited a wrong answer or refused a right one:

- the absolute allowance of MATH_TOLERANCE near zero (any small number matched
  any other: a power-of-ten slip on G was "correct"). `equivalent` keeps it
  only for a key of exactly 0, and `compare` sends that case to the tutor;
- the case-blind text match (mW for MW);
- the deleted space between two letters of a text answer ("10 m s", meter seconds, matched
  "10 ms", milliseconds);
- the deleted space between two numbers ("1 1/2" was read as 11/2, and "3 4"
  as 34). A whole number, a space and a proper fraction is read as the mixed
  number it is (1 1/2 is 1.5); any other two numbers side by side are not a
  number at all, and neither are two that only a "$" stands between ("1 $2");
- the dropped trailing "=" when it is the answer ("=" became empty, so a blank
  matched it) or the end of a relation sign ("<=" became "<");
- a value reached through infinity or an undefined step (1/(1/0) came out as 0);
- two different whole numbers called equal because they are within one part
  in 10^9 of each other (1000000008 for 1000000007), or because a float cannot
  tell them apart (2^53 + 1 for 2^53, written out in digits or worked out);
- a comma read as a thousands separator where it is not one ("0,125" was 125, and
  the point "(2,100)" was 2100);
- a product, quotient or power too small for a float, which came out as 0
  ("10^(-400)" for a key of 0);
- a sum whose small part a float loses beside a large one: "(10^16 + 2.5) - 10^16" is 5/2
  and still comes out as 2, but it is no longer credited for 2 (for a key of 2.5 it is
  marked incorrect, and the tutor credits it when verifying).

`compare` adds a third outcome, "uncertain", for answers the parser could not
read and for texts that match only when case, or a space between two letters, is
ignored, so the tutor adjudicates them instead of the key deciding. A blank is never
correct.

This parser is separate from `plotexpr` (the chart grammar), but the two agree on
the order of operations: a power is worked out before a leading minus, so -2^2
is -(2^2) = -4, as in standard notation, and (-2)^2 is 4.

What this module owns: reading one typed answer or one accepted answer as a number
or as text, and the three-way comparison built on that. It knows nothing about
questions, quizzes or the learner's record.

What it must never do: raise on any text (an unreadable answer is None or
"uncertain", never an error), credit a blank, or let a key decide a match that
needs the letter case, a space between two letters, or the rule for a key of 0,
ignored: those go to the tutor.

What a reviewer should hold it to:
- What a space, a comma or a "$" means in a number is decided in `_tokenize` and nowhere
  else: nothing deletes or tests them before the text is read. (The text comparison
  has its own, simpler rule in `_text_form`.)
- `compare` returns "correct", "incorrect" or "uncertain" and nothing else, and
  "incorrect" only when both sides were read as numbers.
- An expression nests at most DEPTH_MAX deep (brackets, signs in a row and powers of
  powers each count), wherever `evaluate` is called from: `_Parser.factor` counts the
  levels, and every way the parser calls itself passes through it. A deeper one is
  unreadable.

Reading order: `evaluate` with `_tokenize`, `_mixed_number` and `_Parser` (the parser),
then `normalize`, `_text_form`, `_close` and `equivalent` (the text form and how close
two numbers must be), then `numeric_value` and `compare` (what grading uses) with
`_exact_match` and `_ExactParser`, then the tolerance helpers.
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
# Signs a phone's keyboard, a word processor or a pasted formula writes in place of the ASCII
# ones: the minus sign, the multiplication sign and the two raised dots, the division sign.
_SIGNS = {"\u2212": "-", "\u00d7": "*", "\u00b7": "*", "\u22c5": "*", "\u00f7": "/"}
_GREEK_PI = "\u03c0"
_ASCII_LOWER = {ord(upper): ord(upper.lower()) for upper in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}

# A number as it is written, from its first character: digits, with thousands separators
# (1,000 or 12,345,678) or without, and an optional decimal part; or a decimal part alone
# (.5). A number with separators does not start with 0: "0,125" is a decimal comma or two
# numbers, never 125.
_WRITTEN_NUMBER = re.compile(r"(?:[1-9][0-9]{0,2}(?:,[0-9]{3})+|[0-9]+)(?:\.[0-9]*)?|\.[0-9]+")
# "(2,100)": the number 2100 in parentheses, or the point (2, 100). Only a person can tell,
# and the same goes for "(2,100.5)". "(2,000)" can only be the number: nobody writes a
# coordinate as 000.
_PAIR_OR_NUMBER = re.compile(r"\(\s*[-\u2212]?\d{1,3},[1-9]\d{2}(?:\.\d*)?\s*\)")
# White space between two numbers, as a token: "1 1/2" is the tokens 1, this, 1, "/" and 2.
_GAP = " "
# The most digits a whole number is kept exactly for. A finite float has at most 309 digits
# before the point; the bound keeps int() from refusing a longer run of digits (thousands of
# leading zeros).
_WHOLE_DIGITS_MAX = 400
# The most digits each part of a mixed number has: a length someone would write by hand.
_MIXED_DIGITS_MAX = 15
# White space with a digit (or a decimal point) on each side, in an answer compared as text:
# two numbers side by side, as in "1 1/2 m". Any white space counts, a non-breaking space
# included.
_DIGIT_GAP = re.compile(r"(?<=[0-9.])\s+(?=[0-9.])")
# Spaces with a letter on each side, in an answer compared as text: "m s" (meter seconds)
# is not "ms" (milliseconds).
_LETTER_GAP = re.compile(r"(?<=[A-Za-z]) +(?=[A-Za-z])")
_KEPT_GAP = re.compile("%s|%s" % (_DIGIT_GAP.pattern, _LETTER_GAP.pattern))
# The longest value `_ExactParser` carries, as the bits of its numerator and denominator
# together (about 1,200 digits; the largest finite float has 1,024 bits). It bounds the work:
# a power is refused before it is worked out when it would be longer.
_EXACT_BITS_MAX = 4096
# Whole numbers below this size are held exactly by a float.
_EXACT_WHOLE_LIMIT = 2.0 ** 53
# Two whole numbers this close, relative to their size, may be one number that float rounding
# split (four units in the last place); a wider gap is two different whole numbers.
_ROUNDING_GAP = 4 * 2.0 ** -52
# MATH_TOLERANCE as a fraction, for `_exact_match`.
_EXACT_TOLERANCE = fractions.Fraction(constants.MATH_TOLERANCE)
# How deep an expression may nest and still be read: a bracket, a leading minus and an
# exponent each open one level, so ((1)) is 2 deep, --1 is 2 and 2^3^2 is 2. The same number
# as the chart grammar's (plotexpr.DEPTH_MAX), and far more than anyone types.
DEPTH_MAX = 32


# --- the parser ----------------------------------------------------------------

def evaluate(text, finite_steps=False):
    """The value of a numeric expression, or None if `text` is not one.

    A mixed number is one ("1 1/2" is 1.5, and "-2 1/4" is -2.25): a whole number, white
    space and a proper fraction, as the whole answer. No other text with two numbers side
    by side is ("3 4", "1 000", "1 3/2").

    `finite_steps` is the stricter reading grading uses: also None when a number in
    the text or any step of the calculation was infinite or undefined, or when a product,
    quotient or power of nonzero numbers was too small to hold and came out as 0. Floating
    point carries on from such a step (1/(1/0) is 0, sqrt(-1)^0 is 1, and 10^(-400) is 0),
    but that is not a value the learner's arithmetic reaches."""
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
        return None  # unreadable, or junk left over after the expression
    if finite_steps and parser.left_the_reals:
        return None
    return value if math.isfinite(value) else None


def _bare(text):
    """`text` trimmed, without the "x =" a learner may write before the answer ("x = 4" is
    "4"). Everything that reads an answer as a number starts from this."""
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
        """The token for `written`, a text `_WRITTEN_NUMBER` matched."""
        token = float.__new__(cls, written.replace(",", ""))
        token.written = written
        return token

    def whole(self):
        """The whole number this writes out in digits, as an int ("1,000" is 1000), or None
        when it has a decimal point or more digits than are kept."""
        digits = self.written.replace(",", "")
        return int(digits) if digits.isdigit() and len(digits) <= _WHOLE_DIGITS_MAX else None

    def part_of_a_mixed_number(self):
        """True for a short whole number written in digits alone."""
        return self.written.isdigit() and len(self.written) <= _MIXED_DIGITS_MAX


def _tokenize(text):
    """The tokens of `text`, or None when it holds anything that is not part of a numeric
    expression. Numbers become `_Number`s; operators, parentheses and "sqrt" stay strings; the
    names pi and e become their values. The signs of `_SIGNS` are read as the ASCII signs
    they stand for, and the Greek letter as pi.

    Everything in an answer that is not arithmetic is settled here, and nowhere else:
    - One plus sign that opens the expression is dropped: "+5" is 5. No other plus sign
      without a number before it is read ("2*+3", "++5").
    - A "$" is dropped (a price, or the marks around a formula). It does not join what
      stands on its two sides: "1$2" is not 12.
    - White space only separates tokens ("p i" is not pi). Between two numbers it becomes the
      token _GAP, which the grammar has no place for, so two numbers side by side are not a
      number ("3 4" is not 34); `evaluate` reads the one exception, a mixed number.
    - A comma is read only inside a number, as a thousands separator ("1,000", never "0,125"
      or "1,0000"), so the point "(1, 2)" is not the number 12. A number with one separator,
      alone in parentheses, is not read either: "(2,100)" and "(2,100.5)" may be points."""
    tokens = []
    spaced = False  # white space since the last token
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
                return None  # an unknown word, so not a numeric expression
            tokens.append(_NAMES[name])
        elif ch == _GREEK_PI:
            tokens.append(math.pi)
            i += 1
        else:
            return None
        spaced = False
    return tokens[1:] if tokens[:1] == ["+"] else tokens


def _mixed_number(tokens):
    """The value, as an exact fraction, of tokens that spell a mixed number ("1 1/2", "-2 1/4",
    "x = $3 3/8$"), else None: an optional minus, a whole number, white space, numerator "/"
    denominator.

    The fraction must be a proper one (3/8, not 9/8 or 1/0), which is what tells a
    mixed number from two numbers that merely sit side by side."""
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


class _ExactParser(_Parser):
    """The same grammar worked out in exact fractions, for `_exact_match`.

    A method returns None, as on any failure, for what has no exact value here or is not
    worth one: pi, e, a square root, a power that is not a whole number, a division by 0,
    and a value longer than _EXACT_BITS_MAX."""

    def seen(self, value):
        """`value`, or None when it has grown too long to carry."""
        return value if _bits(value) <= _EXACT_BITS_MAX else None

    def term(self):
        """A product or quotient of factors, worked out left to right."""
        total = self.factor()
        while total is not None and self.peek() in ("*", "/"):
            op = self.take()
            right = self.factor()
            if right is None or (op == "/" and right == 0):
                return None
            total = self.seen(total * right if op == "*" else total / right)
        return total

    def power(self):
        """An atom, raised to a whole-number factor when a "^" follows."""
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
        """A written number, or an expression in parentheses."""
        token = self.take()
        if isinstance(token, _Number) and len(token.written) <= _WHOLE_DIGITS_MAX:
            digits, _, decimals = token.written.replace(",", "").partition(".")
            return fractions.Fraction(int(digits + decimals), 10 ** len(decimals))
        if token == "(":
            return self._closing_paren(self.expr())
        return None


def _bits(value):
    """How long the fraction `value` is: the bits of its numerator and of its denominator."""
    return value.numerator.bit_length() + value.denominator.bit_length()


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
    if math.isinf(exponent):
        return math.inf  # 0^(-infinity), which Python before 3.11 refuses; floor() would raise
    whole = exponent == math.floor(exponent)
    if base < 0 and not whole:
        return math.nan  # negative base with a fractional power
    # Otherwise: zero to a negative power, or a result too large to hold.
    odd = whole and math.fmod(exponent, 2.0) != 0
    negative = math.copysign(1.0, base) < 0 and odd
    return -math.inf if negative else math.inf


# --- the text form, closeness and `equivalent` -------------------------------

def normalize(text):
    """Text form used when a side is not numeric: trimmed, no trailing '=' after an
    expression, no '$' or spaces (but see `_text_form`), ASCII lower case. The space
    `_text_form` keeps between two letters goes too."""
    return _LETTER_GAP.sub("", _text_form(text)).translate(_ASCII_LOWER)


def _text_form(text):
    """normalize() without the lower-casing and with the spaces between letters: what
    `compare` matches text on.

    Case carries meaning in a unit or symbol (mW and MW differ by 10^9), and so does a
    space between two letters (m s and ms), so `compare` treats a match that needs either
    ignored as uncertain.

    Three things the app threw away are kept, because each made different answers equal.
    A trailing "=" goes ("4 =" is 4) unless it is the whole answer or the end of a
    relation sign: "=", "<=", ">=" and "!=" stay as written. Spaces go, except that
    white space between two numbers stays as one space ("1 1/2 m" is not "11/2 m"), and
    so do spaces between two letters ("10 m s" is not "10 ms"; "10ms" is still "10 ms")."""
    out = str(text).strip()
    cut = out.rstrip("=").strip()
    if cut and cut[-1] not in "<>!":
        out = cut
    pieces = _KEPT_GAP.split(out.replace("$", ""))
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
    """The app's comparison: same number, or (if either side is not numeric) same text.

    Nothing in the engine calls this; `compare` is what grades. It is kept for the tests
    that state their cases through it."""
    x, y = evaluate(a), evaluate(b)
    if x is not None and y is not None:
        return _close(x, y)
    return normalize(a) == normalize(b)


# --- what grading uses -------------------------------------------------------

def numeric_value(text):
    """The number the engine reads in `text`, an answer or a key alike, or None: `evaluate`
    with every step held to the real numbers. This is the one way in for everything that
    asks whether a text is a number, and for `compare`.

    None is "not readable as a number", never an error, and such a text is compared as
    text instead: a comma that is not a thousands separator ("(1, 2)", "0,125"), a number
    in parentheses that may be a point ("(2,100)"), two numbers side by side that are not
    a mixed number ("3 4", "1 000", "1 3/2"), and a value reached through infinity, an
    undefined step ("1/(1/0)") or a step too small to hold ("10^(-400)")."""
    return evaluate(text, finite_steps=True)


def compare(answer, accepted, tolerance=None):
    """Grade `answer` against the accepted answers.

    "correct"   - equivalent to one of them
    "incorrect" - the answer is empty (checked first: a blank matches no key), or
                  it and at least one accepted answer are both numbers and they
                  differ (a real numeric mismatch)
    "uncertain" - the parser could not read one side (e.g. "2pi", "(1, 2)",
                  "2x+1", "3 4", "1/(1/0)", "10^(-400)"), or the texts match only when case is
                  ignored ("5 mW" for "5 MW") or a space between two letters is
                  ("10 m s" for "10 ms"), or the key is exactly 0 and the
                  answer is a tiny number that is not 0 ("1.6*10^(-19)", or the
                  float residue of "0.1+0.2-0.3"), with a tolerance or without;
                  the tutor decides before any verdict is shown

    `tolerance` is a fill-in question's relative tolerance (0 < t <= TOLERANCE_MAX):
    a number within t * |accepted| of an accepted number is correct, so a learner
    who rounds 9.81 to 9.8 is not marked wrong. None keeps the exact rule
    (`_close`: equal to about one part in 10^9, so a power-of-ten slip on a
    small value is never accepted; two whole numbers both written out in digits
    are compared exactly, however large). With a tolerance or without, a match is
    withdrawn when both sides can be worked out exactly and their exact values do
    not match by the same rule (`_exact_match`).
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
    """The whole number that `text` writes out in digits ("1,000", "x = -12", "$40$"), as an
    int, or None for anything else (a decimal point, an operator). It reads the tokens
    `evaluate` reads."""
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

    A float loses a small part beside a large one, so "(10^16 + 2.5) - 10^16" is 2.0 and
    exactly 5/2, and "2^53 + 1" is 2^53. The exact values are held to the rule the floats
    were (`_number_match`): within the question's `tolerance` when it has a usable one
    (`relative`), else within MATH_TOLERANCE of each other; and against a key of exactly 0,
    where a relative tolerance allows nothing, only 0 is right by the key and a number
    within MATH_TOLERANCE of it goes to the tutor. Without a tolerance two whole numbers
    that differ are never the same, whatever their size: the gap `_close` allows for is
    float rounding, and there is none here.

    `compare` asks this once the floats have matched, so it only ever takes a credit away.
    When either side has no exact value (see `_ExactParser`) the match stands."""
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
    """The value of the numeric expression `text`, a mixed number included, as an exact
    fraction, or None when `_ExactParser` cannot give one."""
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
    """How a numeric answer stands against one numeric accepted answer: "correct",
    "uncertain" (for the tutor) or None (no match).

    `relative` says whether the question carries a usable `tolerance`. With one, the
    answer is right when it is the accepted number or within the tolerance of it.

    A key of exactly 0 is the same case with a tolerance and without: a relative tolerance
    allows nothing around 0, so only 0 itself is right by the key."""
    if accepted_value == 0 and value != 0:
        # Within MATH_TOLERANCE of a key of 0 is float residue or a wrong small
        # number (an electron's charge for a net force of 0); only a person can tell.
        return "uncertain" if _close(value, accepted_value) else None
    if relative:
        if value == accepted_value or within_tolerance(value, accepted_value, tolerance):
            return "correct"
        return None
    return "correct" if _close(value, accepted_value) else None


def _text_match(answer, text, item):
    """How an answer stands against one accepted answer when either is not a number:
    "correct" when the texts match as written (`text` is the answer's `_text_form`),
    "uncertain" when they match only with the letter case, or a space between two letters,
    ignored, else None."""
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
    """True for a tolerance a question may carry: a finite number above 0 (not a bool), and not
    a whole number too large for a float."""
    if isinstance(tolerance, bool) or not isinstance(tolerance, (int, float)):
        return False
    try:
        return math.isfinite(tolerance) and tolerance > 0
    except OverflowError:
        return False
