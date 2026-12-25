"""Safe math-expression compiler for function plots.

`compile("x^2 - 1")` turns tutor-written text into a function from float to float. It is a small
hand-written parser: text is never passed to eval or exec, and a name is looked up only in FUNCS and
CONSTS.

Grammar:
    add     := mul (("+" | "-") mul)*
    mul     := unary (("*" | "/") unary)*
    unary   := ("-" | "+") unary | power
    power   := postfix ("^" unary)?        right-associative; -x^2 is -(x^2)
    postfix := number | x | pi | e | func "(" add ")" | "(" add ")"
Implicit multiplication is inserted only after a number or a ")": 2x, 2sin(x),
(x+1)(x-1).

Limits: SRC_MAX characters, TOKEN_MAX tokens, and brackets (a function call's included) nested at
most DEPTH_MAX deep. The parser recurses only where a bracket opens, and counts the brackets. Sign
chains (---x) and power chains (2^3^2) are read with loops, so only the character limit bounds them.

A bad expression raises ValueError when compiled. The compiled function itself never raises: a
domain error (1/0, sqrt(-1), ln(-1)) gives NaN or an infinity, and the chart renderer draws a gap
there.

This parser is deliberately separate from `mathq` (answer checking). The two agree on the order of
operations: both read -x^2 as -(x^2).
"""

import math

SRC_MAX = 256       # characters
TOKEN_MAX = 512
DEPTH_MAX = 32      # brackets nested inside one another: sin(cos(x)) is 2 deep

NAN = float("nan")
INF = float("inf")

NAME_SHOWN_MAX = 24   # characters of a bad name or number quoted in an error
TRIG_DUST = 2.0 ** -51   # sin, cos and tan: a value below this share of the argument is rounding, so 0
SUM_DUST = 2.0 ** -48    # a sum or difference below this share of its larger part is rounding, so 0
ODD_ROOTS = (3, 5)       # x^(1/3), x^(4/5): these roots have a value at negative x too

_DIGITS = "0123456789"
_LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


# --- arithmetic that gives NaN or an infinity instead of raising ----------------------------------

def _or_nan(fn, overflow=INF):
    """Wrap a math.* function: a domain error gives NaN, an overflow gives `overflow`."""
    def safe(v):
        try:
            return fn(v)
        except ValueError:
            return NAN
        except OverflowError:
            return overflow
    return safe


def _log(fn):
    safe = _or_nan(fn)
    return lambda v: -INF if v == 0 else safe(v)


def _trig(fn):
    """sin, cos or tan, exactly 0 at its zeros and, for tan, infinite at its poles. No float is exactly
    pi, so math.sin(math.pi) is 1.2e-16 and math.tan(math.pi / 2) is 1.6e16; ten such values on the
    samples of tan(pi*x/2) flattened the whole picture."""
    safe = _or_nan(fn)

    def settled(v):
        y, dust = safe(v), TRIG_DUST * abs(v)
        if dust > 1:    # all rounding: the wave is far too fast to draw, and chart._too_fast must see it
            return y
        return 0.0 if abs(y) < dust else INF if abs(y) * dust > 1 else y
    return settled


def _sinh(v):
    try:
        return math.sinh(v)
    except OverflowError:
        return math.copysign(INF, v)


def _whole(v):
    """The whole number that rounding just missed (0.6 / 0.2 is 2.9999999999999996), else v itself."""
    return float(round(v)) if abs(v - round(v)) <= 1e-14 * abs(v) else v


def _floor(v):
    return float(math.floor(_whole(v))) if math.isfinite(v) else v


def _ceil(v):
    return float(math.ceil(_whole(v))) if math.isfinite(v) else v


def _round(v):
    """Round to the nearest whole number, halves up (2.5 -> 3, -2.5 -> -2), unlike Python's round()."""
    if not math.isfinite(v):
        return v
    return _floor(v + 0.5)


def _div(a, b):
    """A nonzero number over zero is infinite, with the sign the two signs give (a zero has one too);
    0/0 and NaN/0 are NaN."""
    try:
        return a / b
    except ZeroDivisionError:
        if a == 0 or a != a:
            return NAN
        return math.copysign(INF, a) * math.copysign(1.0, b)


def _pow(base, exponent):
    # math.pow gives 1 for 1^NaN and for 1 or -1 to an infinite power; no value is right there, so
    # NaN.
    if exponent != exponent or (abs(base) == 1 and math.isinf(exponent)):
        return NAN
    try:
        return math.pow(base, exponent)
    except ValueError:
        # 0 to a negative power is infinite; a negative base with a fractional power has no real
        # value, unless the power is an odd root: the cube root of -8 is -2.
        if base == 0:
            return INF
        for root in ODD_ROOTS:
            times = exponent * root
            if times == math.floor(times):
                return _pow(-base, exponent) * (-1 if times % 2 else 1)
        return NAN
    except OverflowError:
        return -INF if base < 0 and exponent % 2 == 1 else INF


FUNCS = {
    "sin": _trig(math.sin),
    "cos": _trig(math.cos),
    "tan": _trig(math.tan),
    "asin": _or_nan(math.asin),
    "acos": _or_nan(math.acos),
    "atan": math.atan,
    "sinh": _sinh,
    "cosh": _or_nan(math.cosh),
    "tanh": math.tanh,
    "exp": _or_nan(math.exp),
    "ln": _log(math.log),
    "log": _log(math.log10),     # bare log is base 10
    "log10": _log(math.log10),
    "log2": _log(math.log2),
    "sqrt": _or_nan(math.sqrt),
    "abs": math.fabs,
    "floor": _floor,
    "ceil": _ceil,
    "round": _round,
}

CONSTS = {"pi": math.pi, "e": math.e}


# --- tokens ----------------------------------------------------------------------

def _short(text):
    return text if len(text) <= NAME_SHOWN_MAX else text[:NAME_SHOWN_MAX - 1] + "\u2026"


def _tokenize(src):
    """Split the source into (kind, value) pairs: "num" (value is a float), "ident", "op", "lparen",
    "rparen"."""
    tokens = []
    i = 0
    n = len(src)
    while i < n:
        c = src[i]
        if c in " \t\n\r":
            i += 1
            continue
        if len(tokens) >= TOKEN_MAX:
            raise ValueError("expression has too many terms")

        nxt = src[i + 1] if i + 1 < n else ""
        if c in _DIGITS or (c == "." and nxt != "" and nxt in _DIGITS):
            end = _number_end(src, i)
            value = float(src[i:end])
            if not math.isfinite(value):
                raise ValueError("number is too large: %s" % _short(src[i:end]))
            tokens.append(("num", value))
            i = end
            continue

        if c in _LETTERS:
            end = _name_end(src, i)
            tokens.append(("ident", src[i:end]))
            i = end
            continue

        if c == "(":
            tokens.append(("lparen", c))
        elif c == ")":
            tokens.append(("rparen", c))
        elif c in "+-*/^":
            tokens.append(("op", c))
        else:
            raise ValueError("character not allowed in an expression: %r" % c)
        i += 1
    return tokens


def _number_end(src, start):
    i = start
    n = len(src)
    seen_dot = False
    while i < n:
        d = src[i]
        if d in _DIGITS:
            i += 1
        elif d == "." and not seen_dot:
            seen_dot = True
            i += 1
        else:
            break
    # Optional exponent. With no digits after the "e", the "e" is left alone
    # and read next as the constant e.
    if i < n and src[i] in "eE":
        j = i + 1
        if j < n and src[j] in "+-":
            j += 1
        if j < n and src[j] in _DIGITS:
            while j < n and src[j] in _DIGITS:
                j += 1
            i = j
    return i


def _name_end(src, start):
    """A run of letters and digits is one name ("log10", "xy"); it is never split into x*y."""
    i = start + 1
    n = len(src)
    while i < n and (src[i] in _LETTERS or src[i] in _DIGITS):
        i += 1
    return i


def _insert_implicit_mul(tokens):
    """2x -> 2*x, 2(x+1) -> 2*(x+1), (x+1)(x-1) -> (x+1)*(x-1). Nothing else."""
    out = []
    for token in tokens:
        if out:
            prev_kind = out[-1][0]
            kind = token[0]
            prev_ends_operand = prev_kind in ("num", "rparen")
            starts_operand = kind in ("num", "ident", "lparen")
            num_then_num = prev_kind == "num" and kind == "num"   # "2 3" stays an error
            if prev_ends_operand and starts_operand and not num_then_num:
                out.append(("op", "*"))
        out.append(token)
    return out


# --- parser ----------------------------------------------------------------------
# Each parse step returns a function of x; the finished tree of small functions is the compiled
# expression.

def _binary(op, left, right):
    return lambda x: op(left(x), right(x))


def _add(a, b):
    """a + b, and 0 where only rounding keeps the two from canceling (0.2^2 - 0.04 is 6.9e-18)."""
    total = a + b
    return 0.0 if abs(total) < SUM_DUST * max(abs(a), abs(b)) else total


def _sub(a, b):
    return _add(a, -b)


def _mul(a, b):
    return a * b


def _negate(operand):
    return lambda x: -operand(x)


_END = ("end", "")
_SIGNS = (("op", "-"), ("op", "+"))


class _Parser:
    """Recursive descent. Only brackets recurse, and they are counted (DEPTH_MAX)."""

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0
        self.depth = 0   # brackets currently open

    def peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else _END

    def take(self):
        token = self.peek()
        self.pos += 1
        return token

    def parse(self):
        fn = self.parse_add()
        if self.pos != len(self.tokens):
            kind, value = self.peek()
            if kind in ("num", "ident"):   # two operands side by side: "x x", "x sin(x)", "x 2"
                shown = _short("%g" % value if kind == "num" else value)
                raise ValueError("a * is missing before '%s': write products with *" % shown)
            raise ValueError("unexpected %r" % (value,))
        return fn

    def parse_add(self):
        left = self.parse_mul()
        while self.peek() in (("op", "+"), ("op", "-")):
            op = _add if self.take()[1] == "+" else _sub
            left = _binary(op, left, self.parse_mul())
        return left

    def parse_mul(self):
        left = self.parse_unary()
        while self.peek() in (("op", "*"), ("op", "/")):
            op = _mul if self.take()[1] == "*" else _div
            left = _binary(op, left, self.parse_unary())
        return left

    def take_signs(self):
        """Read a run of leading signs; True when they come to a minus (---x is -x)."""
        negative = False
        while self.peek() in _SIGNS:
            if self.take()[1] == "-":
                negative = not negative
        return negative

    def parse_unary(self):
        negative = self.take_signs()
        fn = self.parse_power()
        return _negate(fn) if negative else fn

    def parse_power(self):
        # The base has no leading sign, so -3^2 is -(3^2) while (-3)^2 is 9. Each exponent is a
        # unary, so 2^-3 works, and the chain groups to the right: 2^3^2 is 2^(3^2), 2^-3^2 is
        # 2^(-(3^2)).
        bases = [self.parse_postfix()]
        exponent_signs = []    # exponent_signs[i] is the sign in front of bases[i + 1]
        while self.peek() == ("op", "^"):
            self.take()
            exponent_signs.append(self.take_signs())
            bases.append(self.parse_postfix())
        fn = bases[-1]
        for base, negative in zip(reversed(bases[:-1]), reversed(exponent_signs)):
            fn = _binary(_pow, base, _negate(fn) if negative else fn)
        return fn

    def parse_postfix(self):
        kind, value = self.take()
        if kind == "num":
            return lambda x: value
        if kind == "lparen":
            return self.parse_bracketed()
        if kind == "ident":
            if self.peek()[0] == "lparen":
                if value == "x":
                    raise ValueError("x is the variable, not a function: write x*(...)")
                if value in CONSTS:
                    raise ValueError("%s is a number, not a function: write %s*(...)" % (value, value))
                if value not in FUNCS:
                    raise ValueError("unknown function: %s" % _short(value))
                self.take()
                func = FUNCS[value]
                argument = self.parse_bracketed()
                return lambda x: func(argument(x))
            if value == "x":
                return lambda x: x
            if value in CONSTS:
                constant = CONSTS[value]
                return lambda x: constant
            if value in FUNCS:
                raise ValueError("%s needs brackets, e.g. %s(x)" % (value, value))
            raise ValueError("unknown name: %s (the variable is x; write products with *)" % _short(value))
        if kind == "end":
            raise ValueError("expression ends too early")
        if (kind, value) == ("op", "*") and self.pos >= 2 and self.tokens[self.pos - 2] == ("op", "*"):
            raise ValueError("write a power with ^, not **")
        raise ValueError("unexpected %r" % (value,))

    def parse_bracketed(self):
        """The inside of ( ... ) after the opening bracket has been taken."""
        self.depth += 1
        if self.depth > DEPTH_MAX:
            raise ValueError("brackets are nested more than %d deep" % DEPTH_MAX)
        inner = self.parse_add()
        if self.take()[0] != "rparen":
            raise ValueError("missing closing bracket")
        self.depth -= 1
        return inner


def compile(expr):
    if not isinstance(expr, str):
        raise ValueError("expression must be text")
    if len(expr) == 0 or len(expr) > SRC_MAX:
        raise ValueError("expression must be 1 to %d characters long" % SRC_MAX)
    tokens = _tokenize(expr)
    if not tokens:
        raise ValueError("expression is empty")
    tokens = _insert_implicit_mul(tokens)
    if len(tokens) > TOKEN_MAX:
        raise ValueError("expression has too many terms")
    root = _Parser(tokens).parse()
    return lambda x: root(float(x))
