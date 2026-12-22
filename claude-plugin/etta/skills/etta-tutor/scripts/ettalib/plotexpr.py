"""Safe math-expression compiler for function plots (port of src/lib/plotExpr.ts).

`compile("x^2 - 1")` turns tutor-written text into a Python function of x. It
is a small hand-written parser: nothing is ever passed to eval/exec, and only
the functions and constants listed below can be named.

Grammar (same as the app):
    add     := mul (("+" | "-") mul)*
    mul     := unary (("*" | "/") unary)*
    unary   := ("-" | "+") unary | power
    power   := postfix ("^" unary)?        right-associative; -x^2 is -(x^2)
    postfix := number | x | pi | e | func "(" add ")" | "(" add ")"
Implicit multiplication is inserted only after a number or a ")": 2x, 2sin(x),
(x+1)(x-1).

Limits: SRC_MAX characters, TOKEN_MAX tokens, and brackets (a function call's
brackets included) nested at most DEPTH_MAX deep. The app counted its depth
once per grammar level, so only five brackets fitted; here the depth is the
real bracket depth. Sign chains (---x) and power chains (2^3^2) are read with
loops rather than recursion, so the character cap is all that bounds them.

A bad expression raises ValueError when compiled. The compiled function itself
never raises: a domain error (1/0, sqrt(-1), ln(-1)) returns NaN or +/-inf, as
JavaScript does, and the chart renderer draws a gap there.

This parser is deliberately separate from `mathq` (answer checking), which has
the opposite unary-minus rule.

What this module must never do: pass text to eval or exec, look a name up anywhere but
in FUNCS and CONSTS, or return a compiled function that can raise.

Invariants a reviewer should hold it to:
  - every character of the source is skipped as white space, becomes part of exactly one
    token, or is refused (_tokenize);
  - the parser recurses only where a bracket opens, and counts the brackets (DEPTH_MAX);
  - where Python would raise or differ from JavaScript, the JavaScript result is given
    (_div, _pow, _round and the wrapped functions in FUNCS).

Reading order: the arithmetic helpers and FUNCS; _tokenize with _number_end and
_name_end; _insert_implicit_mul; _Parser from parse_add down to parse_postfix, one
method per line of the grammar above; then compile, the only public function.
"""

import math

SRC_MAX = 256       # characters
TOKEN_MAX = 512
DEPTH_MAX = 32      # brackets nested inside one another, e.g. sin(cos(x)) is 2 deep

NAN = float("nan")
INF = float("inf")

NAME_SHOWN_MAX = 24   # characters of a bad name or number quoted back in an error

_DIGITS = "0123456789"
_LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"


# --- arithmetic that behaves like JavaScript instead of raising ----------------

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
    """Wrap a logarithm as JavaScript has it: the log of 0 is -infinity, of a negative number NaN."""
    safe = _or_nan(fn)
    return lambda v: -INF if v == 0 else safe(v)


def _sinh(v):
    """sinh, with an overflow giving infinity of the argument's sign."""
    try:
        return math.sinh(v)
    except OverflowError:
        return math.copysign(INF, v)


def _floor(v):
    """Math.floor as a float; NaN and the infinities are returned as they are."""
    return float(math.floor(v)) if math.isfinite(v) else v


def _ceil(v):
    """Math.ceil as a float; NaN and the infinities are returned as they are."""
    return float(math.ceil(v)) if math.isfinite(v) else v


def _round(v):
    """JavaScript Math.round: halves go up (2.5 -> 3, -2.5 -> -2)."""
    if not math.isfinite(v):
        return v
    low = math.floor(v)
    return float(low + 1 if v - low >= 0.5 else low)


def _div(a, b):
    """Division as JavaScript has it: a nonzero number over zero is infinite, with the sign the
    two signs give; 0/0 and NaN/0 are NaN."""
    try:
        return a / b
    except ZeroDivisionError:
        if a == 0 or a != a:
            return NAN
        return math.copysign(INF, a) * math.copysign(1.0, b)


def _pow(base, exponent):
    """Power as JavaScript has it. Never raises: see the comments for each case that differs from math.pow."""
    # JavaScript gives NaN where C (and so math.pow) gives 1: 1^inf, 1^NaN.
    if exponent != exponent or (abs(base) == 1 and math.isinf(exponent)):
        return NAN
    try:
        return math.pow(base, exponent)
    except ValueError:
        # 0 to a negative power is infinite; a negative base with a
        # fractional power has no real value.
        return INF if base == 0 else NAN
    except OverflowError:
        return -INF if base < 0 and exponent % 2 == 1 else INF


FUNCS = {
    "sin": _or_nan(math.sin),
    "cos": _or_nan(math.cos),
    "tan": _or_nan(math.tan),
    "asin": _or_nan(math.asin),
    "acos": _or_nan(math.acos),
    "atan": math.atan,
    "sinh": _sinh,
    "cosh": _or_nan(math.cosh),
    "tanh": math.tanh,
    "exp": _or_nan(math.exp),
    "ln": _log(math.log),
    "log": _log(math.log10),     # bare log is base 10, as in the app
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
    """A name or number as quoted in an error message: never the whole 256 characters."""
    return text if len(text) <= NAME_SHOWN_MAX else text[:NAME_SHOWN_MAX - 1] + "\u2026"


def _tokenize(src):
    """Split the source into (kind, value) pairs.

    Kinds: "num" (value is a float), "ident", "op", "lparen", "rparen".
    """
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
    """The index just past the number that starts at `start`: digits with at most one
    decimal point, then an optional exponent (1e3, 1.5e-3)."""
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
    """The index just past the name that starts at `start`. A run of letters and
    digits is ONE name ("log10", "xy"); it is never split into x*y."""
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
# Each parse step returns a function of x; the finished tree of small functions
# is the compiled expression.

def _binary(op, left, right):
    """A function of x that applies `op` to the values of `left` and `right` at x."""
    return lambda x: op(left(x), right(x))


def _add(a, b):
    return a + b


def _sub(a, b):
    return a - b


def _mul(a, b):
    return a * b


def _negate(operand):
    """A function of x that gives minus the value of `operand` at x."""
    return lambda x: -operand(x)


_END = ("end", "")
_SIGNS = (("op", "-"), ("op", "+"))


class _Parser:
    """Recursive descent. Only brackets recurse, and they are counted, so the
    parser's own nesting stays a small multiple of DEPTH_MAX."""

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0
        self.depth = 0   # brackets currently open

    def peek(self):
        """The next token without taking it (_END after the last one)."""
        return self.tokens[self.pos] if self.pos < len(self.tokens) else _END

    def take(self):
        """The next token, moving past it."""
        token = self.peek()
        self.pos += 1
        return token

    def parse(self):
        """The whole expression as a function of x; ValueError when tokens are left over."""
        fn = self.parse_add()
        if self.pos != len(self.tokens):
            kind, value = self.peek()
            if kind in ("num", "ident", "lparen"):   # two operands side by side: "x x", "x sin(x)"
                shown = _short("%g" % value if kind == "num" else value)
                raise ValueError("a * is missing before '%s': write products with *" % shown)
            raise ValueError("unexpected %r" % (value,))
        return fn

    def parse_add(self):
        """add := mul (("+" | "-") mul)*, grouped from the left."""
        left = self.parse_mul()
        while self.peek() in (("op", "+"), ("op", "-")):
            op = _add if self.take()[1] == "+" else _sub
            left = _binary(op, left, self.parse_mul())
        return left

    def parse_mul(self):
        """mul := unary (("*" | "/") unary)*, grouped from the left."""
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
        """unary := ("-" | "+")* power."""
        # The sign applies to the whole power, so -x^2 is -(x^2).
        negative = self.take_signs()
        fn = self.parse_power()
        return _negate(fn) if negative else fn

    def parse_power(self):
        """power := postfix ("^" unary)*, grouped from the right and read with a loop."""
        # The base has no leading sign, so -3^2 is -(3^2) while (-3)^2 is 9.
        # Each exponent is a unary, so 2^-3 works, and the chain groups to the
        # right: 2^3^2 is 2^(3^2), 2^-3^2 is 2^(-(3^2)).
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
        """A number, x, a constant, a function call or a bracketed expression; ValueError for anything else."""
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
    """Compile an expression in x to a function float -> float, or raise ValueError."""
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
