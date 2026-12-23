"""Whether an answer only writes back an expression that its question shows.

"3/(8)" for "Write 3/8 as a decimal" works nothing out, and neither does "(3*4)+2^3" where the
prompt has $3 \\cdot 4 + 2^{3}$. Compared as text those differ, so both sides are read: the
answer into one expression, the prompt into every expression it shows, and an answer repeats
the prompt when it has the shape of one of them. A shape keeps the numbers, the signs and their
order, and drops what only groups or lays out.

What it does: `repeats` (an answer against a prompt) and `same` (two answers). grading.py asks
both; it decides what follows.

What it must never do: work anything out (mathq.py does), or take a part of an expression for
the whole. sqrt(2) is not in \\sqrt{2gh}, 5/2 is not in 5/(2x) or in (-5)/2, and 1/2 is not in
f(1)/2: a learner who writes one of those worked it out.

What a reviewer should hold it to:
- When in doubt it says False, and the answer is graded by the key as if this module were not
  there. A prompt is cut only where one expression ends (an equals sign, a comma, a word that
  is surely one), and a piece counts only when all of it can be read. One with anything else in
  it, |x|, n!, 50%, "2 3/8", "3/8 m", "1/2 bh", shows nothing.
- It nests no deeper than mathq reads (mathq.DEPTH_MAX).

Reading order: `repeats`, `same` and `_whole`; `_shown` and `_pieces` (where a prompt is cut);
`_spelled` (one spelling for each sign); `_Reader` (the grammar and the shapes).
"""

import re

from . import mathq

# A formula in a prompt. One longer than this is read as words.
_FORMULA = re.compile(r"(?<!\\)\$\$(.{1,2000}?)(?<!\\)\$\$|(?<!\\)\$(.{1,2000}?)(?<!\\)\$"
                      r"|\\\((.{1,2000}?)\\\)|\\\[(.{1,2000}?)\\\]", re.DOTALL)
_A_FORMULA = "\0"      # stands for each of them among the words
_ONLY_A_POWER = re.compile(r"\$\s*\^\s*\{?(-?\d)\}?\s*\$")      # "m/s$^2$"

# Units, as they follow a value. Beside a formula and in \text{} any may stand but mg, kT and kK,
# which are products too. Among words only those that are seldom a product of letters: "3/8 m",
# "1/2 kT" and "1/2 mV^2" may be formulas.
_POWER = r"(?:\^?\{?-?\d\}?)?"
_UNDER = r"(?:\s?[/*\s]\s?(?:[kcm]?m|k?g|m?s|hr?|min|yr|K|C|mol)" + _POWER + ")*"
_UNIT = (r"(?:(?!mg|k[TK])[kcmnpMG\u00b5\u03bc]?(?:Hz|Pa|eV|pc|mol|[mgsNJWVAKCTFH])"
         r"|rad|min|hr?|yr|AU|ly|ft|in|mi|\u03a9|\u00b0C?)"
         + _POWER + _UNDER)
_UNIT_LAST = {
    True: re.compile(r"(?:[/*]?\\(?:text|textrm|mathrm|rm)\s*\{[\s~]*" + _UNIT + r"[\s~]*\}" + _POWER + r")+\s*\Z"),
    False: re.compile(r"(?<=\s)(?:m/s|(?:[kcm]m|kg|[kMG]?Hz|kPa|[kM]?eV|k[JNW]|mol)" + _POWER
                      + _UNDER.replace(r"\s?[/*\s]\s?", "/") + ")" + _POWER + r"\s*\Z")}
# A formula with nothing beside it that belongs to it, among the words of its piece.
_ALONE = re.compile(r"[\s(\[]*\0[\s)\]]*(?:" + _UNIT + r"[\s)\]]*)?")

# Markdown around words or a formula (**3/8**, *3/8*, __3/8__), and a blank to fill in (____).
_EMPHASIS = re.compile(r"(?<![^\s(])[*_]{1,3}(?=\S)|(?<=\S)[*_]{1,3}(?=[\s.,;:?!)]|\Z)|_{2,}")
# What marks a question, its part or an item of a list: "(2) -3^2", "b) 3/8", "- 3/8". In the
# middle of a line "(b)" may be a factor, so there it has to follow the end of something.
_LABEL = re.compile(r"^[ \t]*[-*+\u2022][ \t]+"
                    r"|(?:^[ \t]*\(?|(?<=[.,:;?!\0]\s)\()(?:\d{1,2}|[a-h]|[iv]+)\)\s(?!\s*(?:[*/+^=]|-\s))",
                    re.MULTILINE)
# Where one expression surely ends, in a formula: not at the end of a line whose next one
# begins with a sign (after white space, "&" and \quad). No \text but these is an end: in
# \sqrt{2} \text{ side} it is a factor.
_CUT = (r"-{0,2}>|[=<?\u2248\u2260\u2264\u2265\u2192]|(?<!\\)[,;:]|\.(?!\d)"
        r"|(?:\\\\|&|\\q?quad(?![A-Za-z]))(?!(?:[\s&]|\\q?quad(?![A-Za-z])){0,6}[*/+-])"
        r"|\\(?:approx|sim|equiv|leq?|geq?|neq?|[lg]t|to|(?:long)?[Rr]ightarrow|implies|iff)(?![A-Za-z])"
        r"|\\(?:begin|end)\{(?:aligned|align\*?|gathered|equation\*?)\}"
        r"|\\text(?:rm)?\{\s*(?:and|or|as|to|at|for|if|in(?!\s*\})|is|when|where|with|then|than|which)(?![A-Za-z])"
        r"[^{}]*\}")
_FORMULA_CUT = re.compile(_CUT)
# Among words, a word ends one too, but only one that is surely a word: of four letters or more,
# or one of these. "bh", "AB" and "mgh" are products, "theta", "Vrms" and what the prompt sets
# ("freq = 1") are names, "sin", "sint", "less than 1" and "3/8 of 16" go on, and so does what
# stands before a sign ("2 pi rad / T").
_FUNCTIONS = r"(?:arc|a)?(?:sin|cos|tan|sec|csc|cot)h?|ln|log|exp|abs|max|min|det"
_LETTERS = (r"alpha|beta|gamma|delta|epsilon|zeta|theta|kappa|lambda|sigma|omega|hbar"
            r"|[a-z](?:rms|max|min|avg|tot|esc|orb|circ)")
_SHORT_WORDS = (r"an|as|at|be|do|if|in|is|it|no|on|or|so|to|up|we|and|any|are|but|can|for|get|had|has|how|its|let"
                r"|not|now|out|put|say|see|the|use|was|who|why|you|rad|deg|cup|day|kg|cm|km|mm")
_GOES_ON = r"integral|square|cube|root|sine|cosine|less|more|added|subtracted|multiplied|raised"
_A_WORD = (r"(?!(?i:" + _FUNCTIONS + "|" + _LETTERS + "|" + _GOES_ON + r"|pi|sqrt)(?![A-Za-z]))"
           r"(?!(?!using)[A-Za-z]{0,3}(?:sin|cos|tan|sec|csc|cot|log|exp)h?(?:theta|phi|[a-z]{0,2})(?![A-Za-z]))"
           r"(?:(?=[A-Z]?[a-z])(?i:" + _SHORT_WORDS + r")|(?<=[a-z]\s)of|of(?=\s(?:an?|the)\s)"
           r"|(?<![\w)\]}]\s)[A-Z][a-z]{3,}|[a-z]{4,})(?![\w(])(?:'[a-z]+)?")
_IS_SET = re.compile(r"(?<![A-Za-z])([A-Za-z]{2,})\s?=")
# A remark is not a part of it: "3/8 (as a decimal)", "3/8 (2 d.p.)", "3/8 - no calculator".
_REMARK = (r"(?:[Aa]n?\s(?:single|exact|decimal|whole|mixed|simplified|fraction|number)"
           r"|\d+\s?(?:decimal|place|digit|sig|d\.?p|s\.?f|mark|point)"
           r"|(?i:as|in|to|give|no|not|without|round|rounded|use|exact|nearest|decimal|answer|whole|enter|show|write"
           r"|express|leave|simplify|simplified|hint)(?![A-Za-z(]))")
_WORDS_CUT = re.compile(_CUT + r"|\n(?!\s?[*/+^])|[\"\u201c\u201d\u2018\u2019\u2014\u2026#`]"
                        r"|(?<![\w)\]}])'|(?<=\d)'(?!\w)"
                        r"|(?<![\w\\)\]}^])" + _A_WORD + r"(?!\)?\s?(?:[*/^+|]|-\s[\d(\\\0]|per(?!\w)))"
                        r"|\s(?=[(\[]" + _REMARK + r"[^()\[\]]{0,80}[)\]](?!\s?[(*/^])|-\s" + _REMARK + ")")

# Each sign as it may be written, and the one spelling it is read in. In words too: the cut
# above then sees that "2 pi times the radius" goes on. A "|" is one the reader does not know.
_SPELLINGS = tuple((re.compile(written), sign) for written, sign in (
    (r"(?<=\d)(?:\{,\}|\\,)(?=\d{3}(?!\d))", ""),            # 1{,}000 and 1\,000
    (r"\\(?:times|cdot|ast)(?![A-Za-z])\s*|\\\*|[\u00d7\u00b7\u22c5\u2217]", "*"),
    (r"(?<=\d)(?:\s+[xX]\s+(?=\d)|[xX](?=10\^))", "*"),
    (r"\\div(?![A-Za-z])\s*|\u00f7", "/"),
    ("[\u2212\u2013]", "-"),
    (r"(?<![\\\w])(?:times|multiplied\s+by)(?!\w)", "*"),
    (r"(?<![\\\w])divided\s+by(?!\w)", "/"),
    (r"(?<![\\\w])over(?!\w)", "|"),           # "2 pi over T", but also "from 0 to 60 over 8 s"
    (r"(?<![\\\w])plus(?!\w)", "+"),
    (r"(?<![\\\w])minus(?!\w)", "-"),
    (r"\s*percent(?!\w)", "%"),
    (r"\s+squared(?!\w)", "^2"),
    (r"\s+cubed(?!\w)", "^3"),
    # What a pair of brackets holds that the grammar has no name for: \\left. ... \\right|, <1, 2>.
    (r"\\(?:left|right|[bB]igg?[lrm]?)\s?[.<>|/]|<[^<>=]*>", "|"),
    (r"(?<!\d)(?<!\d\s)\u00bc", "(1/4)"),
    (r"(?<!\d)(?<!\d\s)\u00bd", "(1/2)"),
    (r"(?<!\d)(?<!\d\s)\u00be", "(3/4)"),
    (r"(?<![\\A-Za-z])(?:SQRT|Sqrt)(?![A-Za-z])", "sqrt"),
    ("\u221a", r"\\sqrt "),
    ("\u03c0", "(pi)"),
    (r"\*\*", "^")))
# The arguments of a function, f(1, 2\pi) and \max\{3, 4\}: what stands between two commas there was
# put in, not shown.
_ARGUMENTS = re.compile(r"(?<=[\w'}])(?<!\\left)(?:\\!)?(?:\\left\s?)?(?:\([^()]*|\\\{(?:(?!\\[{}])[^()])*)")
_A_COMMA = re.compile(r",(?!(?<=\d,)\d{3}(?!\d))")
_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")
_RAISED = {ord(raised): plain for raised, plain in zip("\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079\u207b",
                                                       "0123456789-")}
_RAISED_RUN = re.compile("[%s]+" % "".join(map(chr, _RAISED)))

# White space, and LaTeX that is only layout.
_GAP = re.compile(r"(?:\s|~|\\[,;:! ]|\\(?:left|right|bigg?[lrm]?|Bigg?[lrm]?|displaystyle|textstyle)(?![A-Za-z]))*")
_NUMBER = re.compile(r"\d+(?:\.\d+)?|\.\d+")
_NAME = re.compile(r"[A-Za-z]+")
_COMMAND = re.compile(r"\\([A-Za-z]+)\s*")
_MARKS = re.compile(r"'*(?:_(?:\{[^{}]*\}|[A-Za-z]+\d*|\d+))?'*")     # f', x_{1}, x_1 and v_orb
_LETTER = re.compile("(?:" + _LETTERS + "|pi|" + _FUNCTIONS + r"|[A-Za-z](?![A-Za-z]))(?:_[A-Za-z]?\d*)?\Z")
_FUNCTION = re.compile("(?:" + _FUNCTIONS + ")(?![A-Za-z])")
_A_MIXED_NUMBER = re.compile(r"\\[dtc]?frac\s*(?:\{\s*\d+\s*\}|\d)\s*(?:\{\s*\d+\s*\}|\d)")     # 2\frac{3}{8}
_BRACKET = re.compile(r"\\[{}]|[()\[\]{}]")
_PAIRS = {"(": r"\)", "[": r"\]", "{": r"\}", "\\{": r"\\\}"}


def repeats(answer, prompt):
    """Whether `answer` is an expression still to be worked out that `prompt` shows, wherever the
    parentheses stand in either. A number, or a letter, is not one, with a minus sign or
    without ("-3"); with two it is ("-(-3)")."""
    shape = _whole(answer)
    if shape is None or (shape[2] if shape[:2] == ("minus", 1) else shape)[0] in ("number", "name"):
        return False
    return any(shape == shown for shown in _shown(prompt))


def same(one, other):
    """Whether two answers are one expression, wherever their parentheses stand."""
    shape = _whole(one)
    return shape is not None and shape == _whole(other)


def _whole(text):
    """The shape of an answer, or None when it is not one expression from end to end. "x =" and a
    plus sign before it, a period after it and any "$" are dropped."""
    text = _THOUSANDS.sub("", _spelled(_spaced(str(text or ""))).replace("$", ""))
    return _Reader(re.sub(r"\A\s*(?:x\s*=\s*)*\+?|\.\s*\Z", "", text), True).all()


def _shown(prompt):
    """The shape of every expression `prompt` shows as a whole."""
    text = _ONLY_A_POWER.sub(r"^\1", _spaced(str(prompt or "").replace(_A_FORMULA, " ")))
    text = _ARGUMENTS.sub(lambda taken: _A_COMMA.sub("|", taken.group()), text)
    formulas = (next(filter(None, found.groups())) for found in _FORMULA.finditer(text))
    words = _spelled(_LABEL.sub(";", _spaced(_EMPHASIS.sub(" ", _FORMULA.sub(_A_FORMULA, text)))))
    names = set(_IS_SET.findall(words))
    words = re.sub("[A-Za-z]{2,}", lambda word: "|" if word.group() in names else word.group(), words)
    for piece in _WORDS_CUT.split(words):
        inside = [next(formulas) for _ in range(piece.count(_A_FORMULA))]
        if inside and _ALONE.fullmatch(_unbracketed(piece)):
            yield from _pieces(_spelled(inside[0]), True)
    yield from _pieces(words, False)


def _pieces(text, formula):
    """The shapes of the pieces of one formula, or of the words, that can be read from end to
    end. "(3,125/1000)" is one number or two, so it is cut both ways."""
    joined = _THOUSANDS.sub("", text)
    for reading in (text,) if joined == text else (joined, text):
        for piece in (_FORMULA_CUT if formula else _WORDS_CUT).split(reading):
            shape = _Reader(_UNIT_LAST[formula].sub("", _unbracketed(piece)), formula).all()
            if shape is not None:
                yield shape


def _unbracketed(piece):
    """`piece` without a bracket at its start that is not closed in it, or one at its end that is
    not opened: the halves of a point, an interval or a list that was cut at its comma."""
    unclosed, unopened = [], []
    for bracket in _BRACKET.finditer(piece):
        if bracket.group()[-1] in "([{":
            unclosed.append(bracket)
        elif unclosed:
            unclosed.pop()
        else:
            unopened.append(bracket)
    start, end = 0, len(piece)
    for bracket in unclosed:
        if _GAP.match(piece, start).end() != bracket.start():
            break
        start = bracket.end()
    for bracket in reversed(unopened):
        if _GAP.match(piece, bracket.end(), end).end() != end:
            break
        end = bracket.start()
    return piece[start:end]


def _spaced(text):
    """`text` with one space, or one line break, for each run of white space. A pattern that begins
    with white space would otherwise take time that grows with the square of a run's length."""
    return re.sub(r"\s+", lambda run: "\n" if "\n" in run.group() else " ", text)


def _spelled(text):
    """`text` with one spelling for each sign."""
    text = _RAISED_RUN.sub(lambda run: "^{%s}" % run.group().translate(_RAISED), text)
    for written, sign in _SPELLINGS:
        text = written.sub(sign, text)
    return text


class _Reader:
    """Reads a text as one expression (`all`).

    sum     := product (('+' | '-') product)*
    product := signed (('*' | '/') signed | power)*     a power with no sign before it: 2(3+4), 2x
    signed  := '-' signed | power
    power   := atom ('^' signed)?
    atom    := number | name | '(' sum ')' | root | \\frac{sum}{sum}

    It is mathq's grammar, with names, LaTeX and products without a sign. A method returns a
    shape, or None when there is none here:

    ("number", digits)  ("name", letters)  ("root", degree, shape)  ("^", base, exponent)
    ("+", ((sign, term), ...))  ("*", (("*" or "/", factor), ...))  ("minus", how many, shape)
    ("group", shape)

    What groups is dropped by building the lists flat where that changes no value: a sum added
    to a sum, a product multiplied by a product. "2+(3+4)" and "(2+3)+4" are one shape;
    "5-(3-1)" and "5-3-1" are two. The minus signs of a product are counted, not placed
    ("(-3)/8" and "-(3/8)"), and never canceled: "3/8" is a step on from "(-3)/(-8)".

    A name before a parenthesis may be a function, so what stands in it is kept together, as a
    "group": ln(x/2) is not ln(x)/2, nor sin(-x) -sin(x)."""

    def __init__(self, text, formula):
        """`formula`: whether `text` is from one. A space between two factors is then nothing;
        among words it is not known to be ("2 pi freq", "3/8 m"), and they are not read."""
        self.text = text
        self.formula = formula
        self.at = 0
        self.depth = 0

    def all(self):
        """The shape of the text, or None when it is not one expression from end to end."""
        shape = self.sum()
        return shape if _GAP.match(self.text, self.at).end() == len(self.text) else None

    def take(self, pattern):
        """What `pattern` matches here, moving past it; else None, moving nowhere."""
        found = re.compile(pattern).match(self.text, _GAP.match(self.text, self.at).end())
        if found:
            self.at = found.end()
        return found

    def nested(self, read):
        """`read` one level deeper, or None past the depth mathq reads."""
        if self.depth >= mathq.DEPTH_MAX:
            return None
        self.depth += 1
        shape = read()
        self.depth -= 1
        return shape

    def sum(self):
        """A sum or difference, or its only term."""
        shape = self.product()
        if shape is None:
            return None
        terms = list(shape[1]) if shape[0] == "+" else [("+", shape)]
        while True:
            start = self.at
            sign = self.take(r"[+-]")
            shape = self.product() if sign else None
            if shape is None:
                self.at = start
                return terms[0][1] if len(terms) == 1 else ("+", tuple(terms))
            if sign.group() == "+" and shape[0] == "+":
                terms += shape[1]
            else:
                terms.append((sign.group(), shape))

    def product(self):
        """A product or quotient, or its only factor."""
        factors, minus, sign, shape = [], 0, "*", self.signed()
        if shape is None:
            return None
        while shape is not None:
            if shape[0] == "minus":
                minus, shape = minus + shape[1], shape[2]
            if sign == "*" and shape[0] == "*":
                factors += shape[1]
            else:
                factors.append((sign, shape))
            start = self.at
            written = self.take(r"[*/]")
            sign = written.group() if written else "*"
            shape = self.signed() if written else self.beside(factors[-1][1])
        self.at = start
        shape = factors[0][1] if len(factors) == 1 else ("*", tuple(factors))
        return ("minus", minus, shape) if minus else shape

    def beside(self, before):
        """A factor with no sign between it and the one `before`. A number is one only straight
        after a parenthesis or a name: "2 3/8" is not a product."""
        spaced = _GAP.match(self.text, self.at).end() != self.at
        if spaced and not self.formula:
            return None
        name = before[1] if before[0] == "^" else before
        if name[0] == "name" and name[1] not in ("pi", "e"):
            # As in `argument`: one way or the other.
            if self.take(r"(?=\\\{|[(\[{])"):
                shape = self.group()
                return None if shape is None else self.raised(("group", shape))
            if _FUNCTION.match(name[1]):
                if self.take(r"[\d.]+\s?[(A-Za-z\\]"):      # log2(8), and sin 2x: of 2, or of 2x?
                    return None
                shape = self.power()
                return None if shape is None else ("group", shape)
        if self.take(r"(?=[\d.])") and (spaced or self.text[self.at - 1].isdigit()):
            return None
        if before[0] == "number" and self.take(_A_MIXED_NUMBER):
            return None
        return self.power()

    def signed(self):
        """A power, or the negative of one."""
        if not self.take("-"):
            return self.power()
        shape = self.nested(self.signed)
        if shape is None:
            return None
        return ("minus", shape[1] + 1, shape[2]) if shape[0] == "minus" else ("minus", 1, shape)

    def power(self):
        """An atom, raised to what follows a "^"."""
        return self.raised(self.atom())

    def raised(self, base):
        """`base`, raised to what follows a "^" if one does."""
        start = self.at
        if base is None or not self.take(r"\^"):
            return base
        exponent = self.nested(self.signed)
        if exponent is None:
            self.at = start
            return base
        return ("^", base, exponent)

    def atom(self):
        """A number, a name, a group, a root or a LaTeX fraction."""
        number = self.take(_NUMBER)
        if number:
            return ("number", number.group())
        start = self.at
        command = self.take(_COMMAND)
        name = command or self.take(_NAME)
        if not name:
            return self.group()
        word = command.group(1) if command else name.group()
        shape = None
        if command and word in ("frac", "dfrac", "tfrac", "cfrac"):
            top = self.argument()
            bottom = self.argument() if top is not None else None
            shape = None if bottom is None else self.fraction(top, bottom)
        elif word == "sqrt":
            degree = self.take(r"\[[^\[\]]*\](?=\s*[{\w\\])") if command else None
            of = self.take(r"\d+(?:\.\d+)?|[A-Za-z]") if command else None
            shape = self.single(of) if of else self.group()
            shape = None if shape is None else ("root", degree.group() if degree else "", shape)
        else:
            marks = _MARKS.match(self.text, self.at)
            self.at = marks.end()
            word += marks.group()
            # In "ab^3" only the b is raised, and in "2^ab" only the a is an exponent: neither is
            # "(ab)^3" or "2^{ab}", so a run of letters beside a "^" keeps the sign in its name.
            if not (command or _LETTER.match(word)):
                raises = self.text.startswith("^", name.start() - 1)
                word = "^" * raises + word + "^" * self.text.startswith("^", self.at)
            shape = ("name", word)
        if shape is None:
            self.at = start
        return shape

    def argument(self):
        """What a LaTeX fraction takes: a group, or the one digit or letter that is next."""
        one = self.take(r"\d|[A-Za-z]")
        if one:
            return self.single(one)
        # One way or the other, never both: trying twice at each level doubles the work each time.
        return self.nested(self.atom) if self.take(r"(?=\\[A-Za-z])") else self.group()

    @staticmethod
    def single(found):
        """The shape of one number or letter."""
        return ("name" if found.group().isalpha() else "number", found.group())

    @staticmethod
    def fraction(top, bottom):
        """The shape of `top` over `bottom`: what "(top)/(bottom)" is read as."""
        minus = 0
        if top[0] == "minus":
            minus, top = top[1], top[2]
        if bottom[0] == "minus":
            minus, bottom = minus + bottom[1], bottom[2]
        shape = ("*", (top[1] if top[0] == "*" else (("*", top),)) + (("/", bottom),))
        return ("minus", minus, shape) if minus else shape

    def group(self):
        """What stands in a pair of parentheses, brackets or braces."""
        start = self.at
        opening = self.take(r"\\\{|[(\[{]")
        shape = self.nested(self.sum) if opening else None
        if shape is None or not self.take(_PAIRS[opening.group()]):
            self.at = start
            return None
        return shape
