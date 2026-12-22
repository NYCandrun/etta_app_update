"""Charts for lessons and quiz figures: a small JSON chart spec in, a static SVG picture and a value table out.

Port of the desktop app's chart code:
  parse_spec   <- src/lib/chartSpec.ts   (what a valid spec is, what gets dropped)
  render_svg   <- src/components/Chart.tsx (sampling, ranges, ticks, marks)

Two kinds of spec:
  function plot  {"funcs": [{"expr": "x^2", "label": "parabola"}], "domain": [-4, 4], "range": [0, 10]}
  data chart     {"kind": "line" | "scatter" | "bar", "data": [{"label": "...", "points": [[x, y], ...]}],
                  "categories": ["A", "B"]}
Both accept "title", "xlabel", "ylabel". Labels are drawn as plain text: LaTeX
in them is simplified ("$\\theta$" -> "θ"), with a warning; a plain power such
as x^2 or m s^-1 is shown as x² or m s⁻¹.

Public entry points:
  parse_spec, check    validate a spec, lesson or quiz question alike (bounded
                       size; parse_spec(..., strict=True) raises E_BAD_CHART)
  drawn_faults         what only the drawing shows: a curve with nothing inside the
                       frame, names cut until they read the same, a wave too fast to draw
  render_svg           the picture; value_table: the same values as text
  make                 a lesson chart: charts/<name>.svg in the learner's folder
  figure               a quiz question's figure: charts/<quiz_id>-<qid>.svg
  plain_text           the label clean-up; spec_hash: names charts with no usable title

The SVG is one self-contained file: no script, no links, no web fonts, fixed
colors on its own white background so it reads the same in light and dark
viewers. Series are told apart by color AND by dash pattern (lines), marker
shape (scatter) or hatch angle (bars).

The constants below belong to the chart renderer only, so they live here rather
than in constants.py.

What this module must never do: run anything a spec holds (an expression goes through
plotexpr's own parser, and nothing else in a spec is code), put text from a spec into
the SVG unescaped, raise anything but EttaError for a spec it is given, or write anywhere
but charts/ in the learner's folder.

Invariants a reviewer should hold it to:
  - the size of a spec is measured before anything else reads it (check, _json_size);
  - every part of a spec that is dropped, skipped or replaced by a default is named in
    `problems`, and a quiz figure is refused when there is any (parse_spec, strict=True);
  - the same holds for what the drawing leaves out although the spec's form is sound
    (drawn_faults): nobody looks at the picture before the learner does;
  - every attribute and every text of the SVG is written by _attrs, _el or _wrap, which
    escape;
  - the picture and its value table are made from the same parsed spec.

Reading order: the sections are numbered in the order to read them. 1 validates a spec
(check, then _parse_function and _parse_data); 1b turns LaTeX in labels into plain text;
2 to 4 are the numbers, the sampling of a curve and the SVG building blocks that 5 (the
three chart bodies) and 6 (render_svg) draw with; 6b says what a drawing left out; 7 is the
value table; 8 writes a chart into the learner's folder (make, figure).
"""

import hashlib
import json
import math
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal

from . import plotexpr
from .errors import EttaError


# XML escaping, as xml.sax.saxutils does it. That module is not imported: it loads
# urllib.request and with it the socket and ssl modules, and the engine loads nothing
# that can talk to a network.
def escape(data):
    """Escape &, < and > in text content."""
    return data.replace("&", "&amp;").replace(">", "&gt;").replace("<", "&lt;")


def quoteattr(data):
    """An attribute value, escaped and quoted (saxutils.quoteattr's rules)."""
    data = escape(data).replace("\n", "&#10;").replace("\r", "&#13;").replace("\t", "&#9;")
    if '"' in data:
        if "'" in data:
            return '"%s"' % data.replace('"', "&quot;")
        return "'%s'" % data
    return '"%s"' % data

# --- spec limits and defaults (chartSpec.ts) -----------------------------------
BODY_MAX_BYTES = 8 * 1024
DEFAULT_DOMAIN = (-10.0, 10.0)
CHART_KINDS = ("line", "scatter", "bar")
STEM_MAX_CHARS = 120        # a quiz figure's file name, without .svg

# --- canvas and sampling (Chart.tsx) ---------------------------------------------
W = 640
H = 400
MARGIN_TOP, MARGIN_RIGHT, MARGIN_BOTTOM, MARGIN_LEFT = 28, 20, 44, 56
MARGIN_LEFT_MAX = 120       # the left margin grows with the y tick labels (_left_margin), up to this
YLABEL_BAND = 23            # of the left margin: the room the y-axis name takes, when there is one
PLOT_W = W - MARGIN_LEFT - MARGIN_RIGHT
PLOT_H = H - MARGIN_TOP - MARGIN_BOTTOM
SAMPLES = 240               # points sampled per function
Y_CLAMP_FACTOR = 4          # a sample more than 4 window-heights outside the window is a gap
TRIM_LOW, TRIM_HIGH = 0.02, 0.98   # auto y-range ignores the extreme 2% at each end
AUTO_PAD = 0.05             # function plots: 5% air above and below
NOISE_WINDOW = 1e-6         # see _rounding_noise (not in the app): a window this thin, against the numbers
NOISE_NUDGE = 1e-9          # plotted, is tested for noise, by moving x this share of the domain's width
NOISE_SAMPLES = 0.01        # and it is noise when more than this share of the samples jump at such a move
DATA_PAD = 0.08             # data charts: 8%
TICK_COUNT = 5
EXPONENT_DECIMALS_MAX = 3   # most decimals of a tick label in exponent form (1.005e-5), to keep the margin small
PLAIN_TICK_BELOW = 1e7      # a large tick that needs more than one decimal there is written in full below this
BAR_GROUP_FILL = 0.7        # bars take 70% of their group's width
BREAK_BISECTIONS = 8        # see _find_break (not in the app)
BREAK_MIN_STEP = 0.02       # of the window's height: a smaller step between two samples is never a break
BREAK_STEP_KEPT = 0.95      # a step that keeps this share of its height over two halvings is a break
BETWEEN = (0.31, 0.5, 0.73)   # see _too_fast (not in the app): where a stretch between two samples is read again
OFF_LINE_MAX = 0.10         # of the window's height: further than this from the drawn line, a stretch is wrong
WRONG_STRETCHES_MAX = 0.15  # a curve with a larger share of wrong stretches is too fast for its samples

# --- look ------------------------------------------------------------------------
SURFACE = "#ffffff"
INK = "#191919"
INK_MUTED = "#666666"
GRID = "#e7e7e7"
FRAME = "#c2c2c2"
# Five colors and four dash patterns: the pair repeats only after 20 series.
# This order keeps neighboring colors apart for color-blind readers.
SERIES_COLORS = ("#257de0", "#f47230", "#00b894", "#6a4ce2", "#ec4647")
DASHES = ("", "6 4", "2 4", "8 3 2 3")
SHAPES = ("circle", "square", "triangle", "diamond", "cross")
HATCH_ANGLES = (0, 45, 90, 135, 22)
FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
LEGEND_GAP = 12             # between the plot frame and the legend beside it
LEGEND_MAX_WIDTH = 190
LEGEND_MAX_ROWS = 18
CELL_MAX_CHARS = 40         # value-table cells
CELL_DIGITS = 4             # significant figures of a sampled value in the table, when that tells its rows apart
CELL_DIGITS_MAX = 10        # and at most, when it does not; a data chart's own numbers are shown to this many
TABLE_ROWS = 7              # rows of a lesson chart's value table
FIGURE_ROWS = 40            # rows of a quiz figure's table when the figure is a data chart

FIX = ('Send one JSON object. Function plot: {"funcs":[{"expr":"x^2","label":"parabola"}],"domain":[-4,4]}. '
       'Data chart: {"kind":"line"|"scatter"|"bar","data":[{"label":"...","points":[[x,y],...]}]}. '
       'Expressions use the variable x with + - * / ^, brackets, pi, e and functions such as sin(x), sqrt(x), ln(x).')


# =============================================================================
# 1. Spec validation
# =============================================================================
#
# A spec may come from a lesson (`etta chart`) or from a quiz question the
# tutor wrote, so it is treated as untrusted: its size is measured before
# anything else looks at it, nothing in it is ever run, and every way it can
# be wrong ends in None (or, when asked for, one EttaError) - never a crash.

def parse_spec(obj, strict=False):
    """Normalize a chart spec (a dict, or its JSON text).

    Returns the spec to draw, or None when nothing can be drawn. With
    strict=True it raises EttaError E_BAD_CHART instead of returning None, and
    also when any part of the spec would be dropped or replaced by a default
    (a quiz figure must show exactly what its question talks about), or when
    the drawing would leave a part out (the problems of drawn_faults). Never
    raises anything else, whatever `obj` holds.
    """
    spec, problems, _ = check(obj)
    if strict and spec is not None and not problems:
        problems = drawn_faults(spec)[0]
    if strict and (spec is None or problems):
        raise _bad_chart(problems)
    return spec


def check(obj):
    """(spec or None, problems, warnings), each list in plain words.

    problems: parts of the spec that cannot be drawn as written (dropped,
    skipped or replaced by a default, or a bar that would stand under another
    series' x value); with spec None they say why nothing can be drawn.
    warnings: parts drawn differently from how they were written (LaTeX
    simplified to plain text).
    """
    problems, simplified = [], []
    if isinstance(obj, str):
        # Characters first: every character is at least one byte, and a huge
        # string is never encoded just to be measured.
        if len(obj) > BODY_MAX_BYTES or len(obj.encode("utf-8", "replace")) > BODY_MAX_BYTES:
            return None, [_TOO_BIG], []
        try:
            obj = json.loads(obj)
        except (ValueError, RecursionError):
            return None, ["the spec is not valid JSON"], []
    else:
        size = _json_size(obj)
        if size is None:
            return None, ["the spec holds something that is not JSON data"], []
        if size > BODY_MAX_BYTES:
            return None, [_TOO_BIG], []
    if not isinstance(obj, dict):
        return None, ["the spec must be one JSON object"], []

    # "funcs" wins when both are present, as in the app.
    if "funcs" in obj:
        parse = _parse_function
    elif "data" in obj:
        parse = _parse_data
    else:
        return None, ['the spec needs "funcs" (a function plot) or "data" (a data chart)'], []
    _unknown_keys(obj, SPEC_KEYS, "the spec", problems)
    headings = {}
    for key in ("title", "xlabel", "ylabel"):
        if isinstance(obj.get(key), str):
            headings[key] = _text(obj[key], simplified)
    spec = parse(obj, problems, simplified)
    if spec is None:
        return None, problems, []
    spec.update(headings)
    warnings = []
    if simplified:
        before, after = simplified[0]
        warnings.append('labels are drawn as plain text, so LaTeX was simplified ("%s" is shown as "%s"%s); '
                        "write labels as plain text, e.g. θ, x², m/s²"
                        % (_clip(before, 40), _clip(after, 40),
                           " and %d more" % (len(simplified) - 1) if len(simplified) > 1 else ""))
    return spec, problems, warnings


_TOO_BIG = "the spec is larger than %d bytes" % BODY_MAX_BYTES

# Every key a spec may use; anything else is reported, so a misspelled "domian" is not
# silently drawn with the default range.
SPEC_KEYS = ("funcs", "domain", "range", "kind", "data", "categories", "title", "xlabel", "ylabel")
FUNC_KEYS = ("expr", "label")
SERIES_KEYS = ("label", "points")


def _unknown_keys(obj, known, where, problems):
    """Add a problem that names the keys of `obj` not in `known` (sorted, the first five spelled out)."""
    unknown = sorted(str(key) for key in obj if key not in known)
    if unknown:
        problems.append("%s: unknown key%s %s ignored (known keys: %s)"
                        % (where, "s" if len(unknown) > 1 else "",
                           ", ".join('"%s"' % _clip(key, 40) for key in unknown[:5])
                           + (" and %d more" % (len(unknown) - 5) if len(unknown) > 5 else ""),
                           ", ".join(known)))


def _bad_chart(problems):
    """The E_BAD_CHART error for a spec that cannot be drawn as written, listing `problems`."""
    reason = "; ".join(problems) if problems else "it is not a chart spec"
    return EttaError("E_BAD_CHART", "The chart spec cannot be drawn as written: " + reason + ".", FIX)


def _json_size(obj, limit=BODY_MAX_BYTES):
    """Bytes `obj` takes as compact JSON (UTF-8), counting no further than
    limit + 1; None when it holds something that is not JSON data.

    Walks the data with a list instead of recursion and stops as soon as the
    count passes the limit, so deeply nested, enormous or circular input costs
    no more than a small spec does.
    """
    total = 0
    pending = [obj]
    while pending:
        if total > limit:
            return limit + 1
        item = pending.pop()
        if isinstance(item, str):
            if len(item) > limit:
                return limit + 1
            total += len(json.dumps(item, ensure_ascii=False).encode("utf-8", "replace"))
        elif item is None or isinstance(item, bool):
            total += 5 if item is False else 4                   # null, true, false
        elif isinstance(item, int):
            total += _int_width(item)
        elif isinstance(item, float):
            total += len(json.dumps(item))
        elif isinstance(item, dict):
            total += 2 + 2 * len(item) - (1 if item else 0)      # braces; a colon per entry, commas between
            if total <= limit:
                for key, value in item.items():
                    if not isinstance(key, (str, int, float, bool)) and key is not None:
                        return None
                    if not isinstance(key, str):
                        total += 2      # JSON quotes a number, true or null used as a key
                    pending.append(key)
                    pending.append(value)
        elif isinstance(item, (list, tuple)):
            total += 1 + max(1, len(item))                       # brackets and commas
            if total <= limit:
                pending.extend(item)
        else:
            return None
    return total if total <= limit else limit + 1


def _int_width(value):
    """Digits in an integer, without turning a huge one into text (Python
    refuses to print integers of more than a few thousand digits)."""
    if -10 ** 18 < value < 10 ** 18:
        return len(str(value))
    return int(value.bit_length() * 0.30103) + 2


def _number(value):
    """A finite JSON number as a float, else None. (True/False are not numbers.)"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        value = float(value)
    except OverflowError:
        return None
    return value if math.isfinite(value) else None


def _finite_pair(value):
    """[low, high] with finite low < high, else None."""
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    low, high = _number(value[0]), _number(value[1])
    if low is None or high is None or not low < high:
        return None
    return [low, high]


def _text(value, simplified):
    """A label as it will be drawn: the light LaTeX clean-up, noting each change."""
    shown, was_latex = plain_text(value)
    if was_latex and shown != value:
        simplified.append((value, shown))
    return shown


def _parse_function(obj, problems, simplified):
    """The function-plot part of a spec, or None when no function in it can be drawn.

    Returns {"type": "function", "domain", "funcs"} and "range" when a usable one was given.
    A function that cannot be compiled is dropped; a domain that cannot be used is replaced by
    DEFAULT_DOMAIN and a range that cannot be used by the automatic fit. Each adds a problem.
    """
    raw = obj["funcs"]
    if not isinstance(raw, list) or not raw:
        problems.append('"funcs" must be a non-empty list of {"expr": "..."}')
        return None
    funcs = []
    for number, item in enumerate(raw, 1):
        expr = item.get("expr") if isinstance(item, dict) else None
        if not isinstance(expr, str):
            problems.append('function %d dropped: it needs an "expr" string' % number)
            continue
        try:
            fn = plotexpr.compile(expr)
        except ValueError as err:
            problems.append("function %d dropped: %s" % (number, err))
            continue
        _unknown_keys(item, FUNC_KEYS, "function %d" % number, problems)
        func = {"expr": expr, "fn": fn}
        if isinstance(item.get("label"), str):
            func["label"] = _text(item["label"], simplified)
        funcs.append(func)
    if not funcs:
        return None

    spec = {"type": "function", "domain": _finite_pair(obj.get("domain")), "funcs": funcs}
    if spec["domain"] is None:
        spec["domain"] = list(DEFAULT_DOMAIN)
        if "domain" in obj:
            problems.append('"domain" ignored (it must be [low, high] with low < high); using -10 to 10')
    y_range = _finite_pair(obj.get("range"))
    if y_range is not None:
        spec["range"] = y_range
    elif "range" in obj:
        problems.append('"range" ignored (it must be [low, high] with low < high); the y-axis was fitted automatically')
    return spec


def _parse_points(raw):
    """([[x, y], ...] keeping only pairs of finite numbers, how many entries were skipped)."""
    if not isinstance(raw, list):
        return [], 0
    points = []
    for point in raw:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            continue
        x, y = _number(point[0]), _number(point[1])
        if x is None or y is None:
            continue
        points.append([x, y])
    return points, len(raw) - len(points)


def _parse_data(obj, problems, simplified):
    """The data-chart part of a spec, or None when its kind is unknown or no series has a point.

    Returns {"type": "data", "kind", "data"} and "categories" when at least one is named. A
    series without a usable point is dropped and a point that cannot be used is skipped, each
    with a problem. A bar chart without categories is also checked by _check_bar_order.
    """
    kind = obj.get("kind")
    if not isinstance(kind, str) or kind not in CHART_KINDS:
        problems.append('"kind" must be "line", "scatter" or "bar"')
        return None
    raw = obj["data"]
    if not isinstance(raw, list) or not raw:
        problems.append('"data" must be a non-empty list of {"points": [[x, y], ...]}')
        return None
    data = []
    for number, item in enumerate(raw, 1):
        points, skipped = _parse_points(item.get("points") if isinstance(item, dict) else None)
        if not points:
            problems.append("series %d dropped: it has no [x, y] points with finite numbers" % number)
            continue
        if skipped:
            problems.append("series %d: %d point(s) skipped (each must be [x, y] with finite numbers)"
                            % (number, skipped))
        _unknown_keys(item, SERIES_KEYS, "series %d" % number, problems)
        series = {"points": points}
        if isinstance(item.get("label"), str):
            series["label"] = _text(item["label"], simplified)
        data.append(series)
    if not data:
        return None

    spec = {"type": "data", "kind": kind, "data": data}
    if isinstance(obj.get("categories"), list):
        categories = _parse_categories(obj["categories"], problems, simplified)
        if any(category.strip() for category in categories):
            spec["categories"] = categories
    if kind == "bar" and "categories" not in spec:
        _check_bar_order(data, problems)
    return spec


def _check_bar_order(data, problems):
    """Report a bar that would stand under another series' x value.

    Without "categories", bars are placed in the order given (see _bar_body) and each group
    is named with the x of the first series that has a bar there (_bar_group_label), so a
    later series with another x in that place would be drawn, and listed in the value
    table, under the wrong name. One problem per series: its first bar out of place.
    """
    named = {}   # place -> (x of the group's name, number of the series that gave it)
    for number, series in enumerate(data, 1):
        reported = False
        for place, (x, _) in enumerate(series["points"]):
            shown, by = named.setdefault(place, (x, number))
            if shown != x and not reported:
                problems.append('series %d: bar %d has x = %s where series %d has x = %s (bars are placed in '
                                'the order given, not by x: give every series the same x values in the same '
                                'order, leaving bars out only at the end, or name the bars with "categories")'
                                % (number, place + 1, _fmt(x), by, _fmt(shown)))
                reported = True


def _parse_categories(raw, problems, simplified):
    """Category names, one per bar group, in order. Numbers become text (2019
    -> "2019"); anything else is left blank in its place, so the names after
    it still sit under the right bars."""
    categories, blank = [], []
    for number, value in enumerate(raw, 1):
        if isinstance(value, str):
            categories.append(_text(value, simplified))
            continue
        amount = _number(value)
        if amount is None:
            categories.append("")
            blank.append(str(number))
        elif amount == math.floor(amount) and abs(amount) < 1e15:
            categories.append(str(int(amount)))      # 2019, not 2019.0
        else:
            categories.append(repr(amount))          # 2.5, 1e+20
    if blank:
        listed = ", ".join(blank[:5]) + (", ..." if len(blank) > 5 else "")
        problems.append("categor%s %s left blank (each must be text or a number)"
                        % ("y" if len(blank) == 1 else "ies", listed))
    return categories


# =============================================================================
# 1b. Labels are plain text: a light LaTeX clean-up
# =============================================================================
#
# SVG text is drawn literally, so "$\theta$ (rad)" would show its dollar signs
# and backslash. Labels that carry LaTeX markup are converted to the plain
# text a reader expects ("θ (rad)"); plain labels keep their text, except that
# a power written x^2 or m s^-1 is shown with superscripts (x², m s⁻¹).

_SUPERSCRIPT = dict(zip("0123456789+-−=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁻⁼⁽⁾ⁿⁱ"))
_SUBSCRIPT = dict(zip("0123456789+-−=()", "₀₁₂₃₄₅₆₇₈₉₊₋₋₌₍₎"))

# Symbols that sit next to what follows them in math: "$\Delta t$" is Δt.
_ORDINARY = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "θ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "omicron": "ο", "pi": "π", "varpi": "π",
    "rho": "ρ", "varrho": "ρ", "sigma": "σ", "varsigma": "ς", "tau": "τ", "upsilon": "υ",
    "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ",
    "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "hbar": "ħ", "ell": "ℓ", "partial": "∂", "nabla": "∇", "infty": "∞", "degree": "°",
    "odot": "⊙", "oplus": "⊕", "angle": "∠", "prime": "′", "AA": "Å",
}
# Operators, relations and the rest: spacing is kept as written.
_OPERATORS = {
    "cdot": "·", "times": "×", "div": "÷", "pm": "±", "mp": "∓", "circ": "∘",
    "approx": "≈", "sim": "~", "simeq": "≃", "propto": "∝", "equiv": "≡",
    "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "ne": "≠", "neq": "≠", "ll": "≪", "gg": "≫",
    "to": "→", "rightarrow": "→", "leftarrow": "←", "Rightarrow": "⇒", "leftrightarrow": "↔",
    "perp": "⊥", "parallel": "∥", "int": "∫", "sum": "Σ", "prod": "Π",
    "dots": "…", "ldots": "…", "cdots": "…", "langle": "⟨", "rangle": "⟩",
}
_SPACES = (",", ";", ":", " ", "quad", "qquad", "enspace", "thinspace", "\\")
_INVISIBLE = ("!", "left", "right", "big", "Big", "bigl", "bigr", "Bigl", "Bigr",
              "displaystyle", "textstyle", "limits")
_TEXT_WRAPPERS = ("text", "textrm", "textit", "textbf", "textsf", "texttt", "mbox", "emph")
_MATH_WRAPPERS = ("mathrm", "mathit", "mathbf", "mathsf", "mathtt", "mathcal", "mathbb", "mathfrak",
                  "operatorname", "boldsymbol", "bm", "unit")
_ACCENTS = {"vec": "\u20d7", "hat": "\u0302", "bar": "\u0304", "overline": "\u0305", "dot": "\u0307",
            "ddot": "\u0308", "tilde": "\u0303"}
_FRACTIONS = ("frac", "dfrac", "tfrac")
_OPERATOR_NAMES = ("sin", "cos", "tan", "sec", "csc", "cot", "arcsin", "arccos", "arctan", "sinh", "cosh",
                   "tanh", "log", "ln", "lg", "exp", "lim", "max", "min", "det", "arg")
LATEX_DEPTH_MAX = 8         # braces inside braces this deep are flattened, not read further

# $...$ the way Markdown math reads it: no space just inside either dollar,
# and no digit straight after the closing one, so "$5 and $10" is money.
_MATH_SPAN = re.compile(r"\$\$(.+?)\$\$|\$(?=\S)([^$]*?\S)\$(?!\d)", re.DOTALL)
_PLAIN_POWER = re.compile(r"\^([+-]?\d+)(?![.\d])")
_SCRIPT_NUMBER = re.compile(r"[+-]?\d+(\.\d+)?")
# Private markers while reading (removed from the text first, so they cannot clash).
_DOLLAR, _MATH_ON, _MATH_OFF = "\x00", "\x01", "\x02"


def plain_text(text):
    """(text as it will be drawn, True when it carried LaTeX markup)."""
    has_markup = "\\" in text or "^{" in text or "_{" in text or _MATH_SPAN.search(text)
    if not has_markup:
        return _PLAIN_POWER.sub(lambda m: _script(m.group(1), True), text), False
    work = re.sub("[\x00-\x02]", "", text)
    # A real dollar sign: escaped (\$) or a unit in parentheses, "Cost ($)".
    work = work.replace("\\$", _DOLLAR).replace("($)", "(%s)" % _DOLLAR)
    work = _MATH_SPAN.sub(lambda m: _MATH_ON + (m.group(1) if m.group(1) is not None else m.group(2)) + _MATH_OFF,
                          work)
    shown = re.sub("[\x01\x02]", "", _Latex(work).read()).replace(_DOLLAR, "$")
    return " ".join(shown.split()), True


class _Latex:
    """Reads LaTeX source left to right and writes the plain text it stands for."""

    def __init__(self, src, depth=0, in_math=False):
        self.src = src
        self.i = 0
        self.depth = depth
        self.in_math = in_math
        self.out = []

    def read(self):
        """The plain text of the whole source."""
        while self.i < len(self.src):
            c = self.src[self.i]
            self.i += 1
            if c == "\\":
                self.command(self.command_name())
            elif c in "^_":
                self.out.append(self.script(c == "^"))
            elif c in (_MATH_ON, _MATH_OFF):
                self.in_math = c == _MATH_ON
            elif c not in "{}":    # grouping braces are not drawn
                self.out.append(c)
        return "".join(self.out)

    def peek(self):
        """The next character without taking it ("" at the end)."""
        return self.src[self.i] if self.i < len(self.src) else ""

    def command_name(self):
        """The name after a backslash: a run of ASCII letters, or one other character."""
        start = self.i
        while self.i < len(self.src) and self.src[self.i].isalpha() and self.src[self.i].isascii():
            self.i += 1
        if self.i == start and self.i < len(self.src):
            self.i += 1
        return self.src[start:self.i]

    def command(self, name):
        """Write what the command called `name` stands for, reading any arguments it takes.

        The branches are tried in the order written, which is the order of precedence between the
        tables above. An unknown command that wraps a {group} keeps the group; any other unknown
        command is written as its name.
        """
        out = self.out
        if name in _ORDINARY:
            out.append(_ORDINARY[name])
            if self.in_math:
                self._close_up()
        elif name in _OPERATORS:
            out.append(_OPERATORS[name])
        elif name in _SPACES:
            out.append(" ")
        elif name in ("(", "["):
            self.in_math = True
        elif name in (")", "]"):
            self.in_math = False
        elif name in _INVISIBLE:
            if name in ("left", "right") and self.peek() == ".":
                self.i += 1    # \left. is an invisible bracket
        elif name and name in "$%&#_{}":
            out.append(_DOLLAR if name == "$" else name)   # an escaped character stands for itself
        elif name in _FRACTIONS:
            top, bottom = self.argument(), self.argument()
            out.append("%s/%s" % (_grouped(top), _grouped(bottom)))
        elif name == "sqrt":
            out.append(self._root())
        elif name in _TEXT_WRAPPERS:
            out.append(self.argument(in_math=False))
        elif name in _MATH_WRAPPERS:
            out.append(self.argument())
        elif name in _ACCENTS:
            inside = self.argument()
            out.append(inside + _ACCENTS[name] if len(inside) == 1 else inside)
        elif name in _OPERATOR_NAMES:
            # \sin\theta is "sin θ"; \sin(x) stays "sin(x)".
            follows = self.peek()
            out.append(name + (" " if follows == "\\" or follows.isalpha() else ""))
        elif self.peek() == "{":
            out.append(self.argument())   # an unknown wrapper: keep what it wraps
        else:
            out.append(name)   # any other command is read as its name

    def _close_up(self):
        """After a symbol in math, skip the spaces before an ASCII letter or digit, so that
        "\\Delta t" is Δt. Spaces before anything else are kept as written."""
        j = self.i
        while j < len(self.src) and self.src[j] == " ":
            j += 1
        if j > self.i and j < len(self.src) and self.src[j].isascii() and self.src[j].isalnum():
            self.i = j

    def _root(self):
        """What \\sqrt stands for: a root sign and what is under it. \\sqrt[3] and \\sqrt[4] are
        the cube and fourth root; any other [n] is drawn as a plain square root."""
        root = ""
        if self.peek() == "[" and "]" in self.src[self.i:]:
            close = self.src.index("]", self.i)
            root, self.i = self.src[self.i + 1:close].strip(), close + 1
        inside = self.argument()
        return {"3": "∛", "4": "∜"}.get(root, "√") + (inside if len(inside) <= 1 else _grouped(inside))

    def argument(self, in_math=None):
        """Plain text of one argument: a {group}, a command, or one character."""
        while self.peek() == " ":
            self.i += 1
        c = self.peek()
        if not c or c in (_MATH_ON, _MATH_OFF):
            return ""
        in_math = self.in_math if in_math is None else in_math
        if c == "{":
            close = _matching_brace(self.src, self.i)
            inner = self.src[self.i + 1:close]
            self.i = close + 1
            if self.depth >= LATEX_DEPTH_MAX:
                return re.sub("[{}\\\\\x01\x02]", "", inner)
            return " ".join(_Latex(inner, self.depth + 1, in_math).read().split())
        self.i += 1
        if c == "\\":
            name = self.command_name()
            return _Latex("\\" + name, self.depth + 1, in_math).read()   # the command alone
        return c

    def script(self, superscript):
        """What a ^ or _ applies to, as superscript or subscript. A bare number
        counts whole (x^10, m s^-1), as a reader would take it."""
        number = _SCRIPT_NUMBER.match(self.src, self.i)
        if number:
            self.i = number.end()
            if number.group(1):   # x^0.5: a decimal power has no superscript form
                return ("^" if superscript else "_") + number.group(0)
            return _script(number.group(0), superscript)
        return _script(self.argument(), superscript)


def _matching_brace(src, i):
    """Index of the } closing the { at i (the end of the text when it is never closed)."""
    level = 0
    for j in range(i, len(src)):
        if src[j] == "{":
            level += 1
        elif src[j] == "}":
            level -= 1
            if level == 0:
                return j
    return len(src)


def _script(text, superscript):
    """Superscript or subscript characters when every character has one;
    otherwise a readable ^(...) or _..."""
    if not text:
        return ""
    if superscript and text in ("∘", "°"):
        return "°"        # 30^\circ is thirty degrees
    if superscript and text == "′":
        return text
    table = _SUPERSCRIPT if superscript else _SUBSCRIPT
    if all(ch in table for ch in text):
        return "".join(table[ch] for ch in text)
    if superscript:
        return "^" + (text if len(text) == 1 else "(%s)" % text)
    return "_" + (text if " " not in text else "(%s)" % text)


def _grouped(text):
    """`text`, in parentheses when it has more than one term (a fraction's top or bottom)."""
    return "(%s)" % text if any(ch in text for ch in " +-−*/·×") else text


# =============================================================================
# 2. Numbers: labels, ticks, scales
# =============================================================================

def _to_fixed(value, decimals):
    """JavaScript's Number.toFixed (ties round away from zero)."""
    quantum = Decimal(1).scaleb(-decimals)
    return format(Decimal(value).quantize(quantum, rounding=ROUND_HALF_UP), "f")


def _to_exponential(value, decimals=1):
    """JavaScript's Number.toExponential(1): 150000 -> "1.5e+5".

    With more `decimals` (not in the app), zeros at the end of the mantissa are dropped down
    to one decimal: 255000 with 2 decimals -> "2.55e+5", 250000 -> "2.5e+5".
    """
    exact = Decimal(value)
    exponent = exact.adjusted()
    quantum = Decimal(1).scaleb(-decimals)
    mantissa = exact.scaleb(-exponent).quantize(quantum, rounding=ROUND_HALF_UP)
    if abs(mantissa) >= 10:   # 9.96 rounded up to 10.0
        mantissa = (mantissa / 10).quantize(quantum, rounding=ROUND_HALF_UP)
        exponent += 1
    text = format(mantissa, "f")
    while decimals > 1 and text.endswith("0"):
        text, decimals = text[:-1], decimals - 1
    return "%se%s%d" % (text, "+" if exponent >= 0 else "-", abs(exponent))


def _fmt(value, step=None):
    """Short label for a number. With a tick `step`, shows as many decimals as the step needs
    (in exponent form too, up to EXPONENT_DECIMALS_MAX), so that neighboring ticks differ."""
    if not math.isfinite(value):
        return ""
    if value == 0:
        return "0"
    if abs(value) >= 1e5 or abs(value) < 1e-4:
        decimals = 1
        if step and step > 0 and math.isfinite(step):
            # Not in the app, which always shows one decimal here: a tick step finer than
            # that decimal would give neighboring ticks the same label (1.0e+5 seven times).
            decimals = math.floor(math.log10(abs(value))) - math.floor(math.log10(step))
            if decimals > 1 and step >= 1 and abs(value) < PLAIN_TICK_BELOW:
                return _to_fixed(value, 0)   # 255000: exact, and shorter than 2.55e+5
        return _to_exponential(value, max(1, min(EXPONENT_DECIMALS_MAX, decimals)))
    decimals = 2
    if step and step > 0 and math.isfinite(step):
        decimals = max(0, min(6, -math.floor(math.log10(step))))
    text = _to_fixed(value, decimals)
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if float(text) == 0 else text   # never "-0"


def _ticks(low, high, count=TICK_COUNT):
    """(about `count` round tick values across [low, high], the step between them)."""
    span = high - low
    if not 1e-300 < span < 1e300:   # empty or reversed axis; also spans float math cannot split
        return [low], 0.0
    raw_step = span / count
    magnitude = math.pow(10, math.floor(math.log10(raw_step)))
    norm = raw_step / magnitude
    nice = 1 if norm < 1.5 else 2 if norm < 3 else 5 if norm < 7 else 10
    step = nice * magnitude
    values = []
    tick = math.ceil(low / step) * step
    while tick <= high + step * 1e-9 and len(values) < 50:
        values.append(0.0 if abs(tick) < step * 1e-9 else tick)   # tidy float dust around zero
        tick += step
    return values, step


def _expand(low, high):
    """Give an axis with no extent (low == high) some room."""
    if high > low:
        return (low, high)
    if low == 0:
        return (-1.0, 1.0)
    pad = abs(low)
    return (low - pad, high + pad)


class _Scale:
    """Maps data values to pixel positions inside the plot frame."""

    def __init__(self, xdom, ydom, width=PLOT_W, left=MARGIN_LEFT):
        self.xdom = _expand(xdom[0], xdom[1])
        self.ydom = _expand(ydom[0], ydom[1])
        self.width = width   # narrower than PLOT_W when a legend sits beside the plot
        self.left = left     # more than MARGIN_LEFT when the y tick labels are long (_left_margin)

    def x(self, value):
        """The pixel x of a data value."""
        x0, x1 = self.xdom
        return self.left + (value - x0) / (x1 - x0) * self.width

    def y(self, value):
        """The pixel y of a data value."""
        # SVG y grows downward, so flip.
        y0, y1 = self.ydom
        return MARGIN_TOP + (1 - (value - y0) / (y1 - y0)) * PLOT_H


# =============================================================================
# 3. Function sampling
# =============================================================================

def _sample_xs(domain):
    """The SAMPLES + 1 evenly spaced x values across the domain, both ends included."""
    x0, x1 = domain
    return [x0 + (x1 - x0) * i / SAMPLES for i in range(SAMPLES + 1)]


def _auto_y_range(funcs, domain):
    """Fit the y-axis to the curves, ignoring the extreme tails so one
    near-asymptote sample does not flatten everything else."""
    ys = []
    for func in funcs:
        for x in _sample_xs(domain):
            y = func["fn"](x)
            if math.isfinite(y):
                ys.append(y)
    if not ys:
        return (-1.0, 1.0)
    ys.sort()
    low = ys[int(math.floor(len(ys) * TRIM_LOW))]
    high = ys[int(math.floor(len(ys) * TRIM_HIGH))]
    if high > low and _rounding_noise(funcs, domain, low, high):
        # The curve is one value: draw it as the level line it is, as a constant is drawn.
        middle = ys[len(ys) // 2]
        low = high = middle if abs(middle) > high - low else 0.0
    low, high = _expand(low, high)
    pad = (high - low) * AUTO_PAD
    return (low - pad, high + pad)


def _rounding_noise(funcs, domain, low, high):
    """True when the spread of the curves from `low` to `high` is rounding noise: what is
    left of a constant such as sin(x)^2 + cos(x)^2, which a computer gives as 1 to within a
    few parts in 10^16. A window fitted to that would show the noise as if it were the curve.

    Two things must both hold. The spread is at most NOISE_WINDOW of the numbers plotted
    (the larger of the x and the y values); most curves end here, at no cost. And the curve
    is rough at the smallest scale: for more than NOISE_SAMPLES of its samples, moving x by
    NOISE_NUDGE of the domain's width to either side moves y by more than a tenth of the
    spread. A real curve, however small its numbers (1.6e-19 * x), does not move visibly at
    such a step, and a jump (floor x) moves it to one side only.
    """
    spread = high - low
    if spread > NOISE_WINDOW * max(abs(low), abs(high), abs(domain[0]), abs(domain[1])):
        return False
    nudge = (domain[1] - domain[0]) * NOISE_NUDGE
    samples = rough = 0
    for func in funcs:
        fn = func["fn"]
        for x in _sample_xs(domain):
            y = fn(x)
            if not math.isfinite(y):
                continue
            samples += 1
            before, after = fn(x - nudge), fn(x + nudge)
            if min(abs(before - y), abs(after - y)) > spread * 0.1:   # false when either has no value
                rough += 1
    return rough > samples * NOISE_SAMPLES


def _find_break(fn, left, right, limit):
    """None when the curve really runs from sample `left` to sample `right`;
    otherwise the two points nearest the break, one on each side of it.

    The app only lifts the pen at samples that are non-finite or far outside
    the window, so a pole that falls BETWEEN two ordinary samples (tan x) is
    still joined by a near-vertical stroke, and so are the two sides of a jump
    (floor x). Here a step taller than `limit` is halved a few times, keeping
    the half with the bigger step: on a continuous curve the step shrinks
    away; across a pole or a jump it does not.

    A step still taller than `limit` after the last halving is a break only
    if the last two halvings left it nearly as tall as it was
    (BREAK_STEP_KEPT). Across a jump it stays the same and across a pole it
    grows, while a steep continuous curve (tanh(1000x)) loses most of it. The
    test is not "has it halved": a root curve leaving the axis loses only a
    quarter of its step in two halvings (x^0.2 at 0) or less (x^0.05, 7%),
    and is one curve.
    """
    (x0, y0), (x1, y1) = left, right
    heights = []   # the step before each halving
    for _ in range(BREAK_BISECTIONS):
        if abs(y1 - y0) <= limit:
            return None
        heights.append(abs(y1 - y0))
        xm = (x0 + x1) / 2
        ym = fn(xm)
        if not math.isfinite(ym):   # landed exactly on the pole
            return (x0, y0), (x1, y1)
        left_step, right_step = abs(ym - y0), abs(y1 - ym)
        if left_step == right_step and not min(y0, y1) <= ym <= max(y0, y1):
            # Beside a pole on one side only (exp(-1/x) at 0), ym dwarfs both ends and the two
            # steps round to the same number. The bigger one leads to the end further from ym.
            keep_left = (y0 < y1) == (ym > y0)
        else:
            keep_left = left_step >= right_step
        if keep_left:   # keep the half with the bigger step
            x1, y1 = xm, ym
        else:
            x0, y0 = xm, ym
    if abs(y1 - y0) <= limit or abs(y1 - y0) < BREAK_STEP_KEPT * heights[-2]:
        return None
    return (x0, y0), (x1, y1)


def _curve_steps(fn, domain, scale, window):
    """The steps of the SVG path for one function, each ("M" or "L", pixel x, pixel y). A new
    sub-path ("M") starts after every gap,
    so undefined stretches, asymptotes and jumps are breaks in the line, never strokes.

    Gaps: a sample with no finite value; a run of samples more than
    Y_CLAMP_FACTOR window-heights outside the window; a break (a pole or a
    jump) found between two samples.
    """
    y_low, y_high = window
    span = y_high - y_low
    lowest = y_low - span * Y_CLAMP_FACTOR
    highest = y_high + span * Y_CLAMP_FACTOR

    def far_outside(sample):
        """True for a sample more than Y_CLAMP_FACTOR window-heights above or below the window."""
        return not lowest <= sample[1] <= highest

    def step(command, sample):
        """One step of the path, "M" (move) or "L" (line), to a sample."""
        # Far-outside values are pinned to the edge of the allowed band, which
        # is well off screen; this keeps the numbers in the file small.
        x, y = sample
        return (command, scale.x(x), scale.y(min(max(y, lowest), highest)))

    parts = []
    previous = None   # the last sample, when the curve was defined there
    for x in _sample_xs(domain):
        current = (x, fn(x))
        if not math.isfinite(current[1]):
            previous = None
            continue
        if previous is None or (far_outside(previous) and far_outside(current)):
            parts.append(step("M", current))
        else:
            gap = _find_break(fn, previous, current, span * BREAK_MIN_STEP)
            if gap:   # draw each branch right up to the break, but do not join them
                parts.append(step("L", gap[0]))
                parts.append(step("M", gap[1]))
            parts.append(step("L", current))
        previous = current
    return parts


def _strokes_inside(steps):
    """True when some stroke of a curve's path (_curve_steps) touches the plot frame's
    height. A curve of which none does (it lies outside the window, or has no value where
    it is sampled) leaves the frame empty. A lone "M" draws nothing."""
    top, bottom = MARGIN_TOP, MARGIN_TOP + PLOT_H
    for (_, _, y0), (command, _, y1) in zip(steps, steps[1:]):
        if command == "L" and max(y0, y1) >= top and min(y0, y1) <= bottom:
            return True
    return False


def _too_fast(fn, domain, window):
    """True when the SAMPLES + 1 points a curve is drawn from are too few to show it: the
    picture is then a different curve (a 440 Hz sine over one second comes out as 40 smooth
    waves), which nothing else would report.

    Each stretch between two neighboring samples is drawn as a straight line. The function
    is read again at three points of the stretch (BETWEEN), and the stretch is wrong when
    one of them lies further from that line than OFF_LINE_MAX of the window's height. Only
    stretches with both ends inside the window count, and not one drawn as a break (a pole
    or a jump: no line is drawn there). The curve is too fast when more than
    WRONG_STRETCHES_MAX of them are wrong; corners and the neighborhood of a pole stay well
    under that. Being measured against the window, a fast wave less than a tenth as tall as
    the window (a ripple on a much larger curve) is not found.

    The three points are unevenly spaced on purpose. The samples and the midpoints between
    them form a regular grid again, and a wave much faster than that grid looks the same
    slow wave on both.
    """
    low, high = window
    limit = (high - low) * OFF_LINE_MAX
    xs = _sample_xs(domain)
    ys = [fn(x) for x in xs]
    counted = wrong = 0
    for (x0, y0), (x1, y1) in zip(zip(xs, ys), zip(xs[1:], ys[1:])):
        if not (low <= y0 <= high and low <= y1 <= high):   # also false for a sample with no value
            continue
        between = [fn(x0 + (x1 - x0) * share) for share in BETWEEN]
        if not all(math.isfinite(y) for y in between):
            continue
        off = any(abs(y - (y0 + (y1 - y0) * share)) > limit for y, share in zip(between, BETWEEN))
        if off and _find_break(fn, (x0, y0), (x1, y1), (high - low) * BREAK_MIN_STEP):
            continue
        counted += 1
        wrong += 1 if off else 0
    return wrong > counted * WRONG_STRETCHES_MAX


# =============================================================================
# 4. SVG building blocks
# =============================================================================

# Characters XML 1.0 cannot carry at all (control codes, lone surrogates).
_NOT_XML = re.compile("[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")


def _clean(text):
    """`text` as a string, without the characters XML cannot carry."""
    return _NOT_XML.sub("", str(text))


def _clip(text, limit):
    """`text` on one line, at most `limit` characters."""
    text = " ".join(_clean(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _text_width(text, size):
    """Rough pixel width (an SVG file cannot measure its own text). CJK counts double."""
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in text) * size * 0.56


def _fit(text, width, size=11, cut=None):
    """`text` on one line, cut with an ellipsis if it would be wider than `width` pixels.
    `cut`, a list when given, gains the text as shown when it was cut."""
    text = " ".join(_clean(text).split())
    if _text_width(text, size) <= width:
        return text
    while text and _text_width(text + "…", size) > width:
        text = text[:-1]
    if cut is not None:
        cut.append(text.rstrip() + "…")
    return text.rstrip() + "…"


class _Drawn:
    """What a drawing left out or cut short, noted while it is drawn (render_svg) and put
    into words by drawn_faults."""

    def __init__(self):
        self.window = None     # a function plot's y window
        self.unseen = []       # numbers of the functions with no stroke inside the frame
        self.one_point = []    # numbers of the series of a line chart that have a single point
        self.cut = []          # the title, axis names and legend labels that were cut, as shown
        self.unlisted = 0      # series the legend has no row for
        self.bar_names = []    # per group of bars: (its name in full, the text drawn under it)
        self.bar_room = 0.0    # pixels a bar name may take


# Every attribute value and every piece of text goes through the three helpers
# below and is escaped there, so nothing that came from a spec can add markup.

def _attrs(attrs):
    """An element's attributes as text. None and "" are left out; a float is written with at
    most two decimals."""
    rendered = []
    for key, value in attrs.items():
        if value is None or value == "":
            continue
        if isinstance(value, float):
            value = ("%.2f" % value).rstrip("0").rstrip(".")
        rendered.append(" %s=%s" % (key, quoteattr(_clean(value))))
    return "".join(rendered)


def _el(name, attrs, text=None):
    """One SVG element, optionally holding text."""
    if text is None:
        return "<%s%s/>" % (name, _attrs(attrs))
    return "<%s%s>%s</%s>" % (name, _attrs(attrs), escape(_clean(text)), name)


def _wrap(name, attrs, children, joiner=""):
    """One SVG element holding other, already built, elements."""
    return "<%s%s>%s</%s>" % (name, _attrs(attrs), joiner.join(children), name)


def _color(i):
    return SERIES_COLORS[i % len(SERIES_COLORS)]


def _dash(i):
    return DASHES[i % len(DASHES)]


def _shape(i):
    return SHAPES[i % len(SHAPES)]


def _hatch_id(i):
    """The id of the striped fill of bar series number `i`."""
    return "hatch-%d" % i


def _label(x, y, text, size=11, anchor="middle", fill=INK_MUTED, **extra):
    """One SVG text element at (x, y): small, muted and centered unless told otherwise."""
    attrs = {"x": float(x), "y": float(y), "fill": fill, "font-size": size, "text-anchor": anchor}
    attrs.update(extra)
    return _el("text", attrs, text)


def _axes(scale, xlabel, ylabel, x_ticks=True, repeated=None, cut=None):
    """Gridlines, tick labels, zero lines, frame and axis titles. An axis on which two
    neighboring ticks got the same label is noted in `repeated` (a list, when given) as
    ("x" or "y", that label): such an axis cannot be read, and the caller says so. An axis
    title too long to fit is noted in `cut` (see _fit)."""
    out = []
    left, right = scale.left, scale.left + scale.width
    top, bottom = MARGIN_TOP, MARGIN_TOP + PLOT_H
    if x_ticks:
        values, step = _ticks(scale.xdom[0], scale.xdom[1])
        labels = [_fmt(tick, step) for tick in values]
        _note_repeated("x", labels, repeated)
        for tick, text in zip(values, labels):
            px = scale.x(tick)
            out.append(_el("line", {"x1": px, "y1": float(top), "x2": px, "y2": float(bottom), "stroke": GRID}))
            out.append(_label(px, bottom + 16, text))
    values, step = _ticks(scale.ydom[0], scale.ydom[1])
    labels = [_fmt(tick, step) for tick in values]
    _note_repeated("y", labels, repeated)
    for tick, text in zip(values, labels):
        py = scale.y(tick)
        out.append(_el("line", {"x1": float(left), "y1": py, "x2": float(right), "y2": py, "stroke": GRID}))
        out.append(_label(left - 8, py + 4, text, anchor="end"))
    # The x- and y-axis themselves, when zero is inside the window (not in the
    # app; a math plot is hard to read without them).
    if x_ticks and scale.xdom[0] < 0 < scale.xdom[1]:
        px = scale.x(0.0)
        out.append(_el("line", {"x1": px, "y1": float(top), "x2": px, "y2": float(bottom), "stroke": INK_MUTED}))
    if scale.ydom[0] < 0 < scale.ydom[1]:
        py = scale.y(0.0)
        out.append(_el("line", {"x1": float(left), "y1": py, "x2": float(right), "y2": py, "stroke": INK_MUTED}))
    out.append(_el("rect", {"x": left, "y": top, "width": scale.width, "height": PLOT_H,
                            "fill": "none", "stroke": FRAME}))
    if xlabel:
        out.append(_label(left + scale.width / 2, H - 6, _fit(xlabel, scale.width, 12, cut), size=12))
    if ylabel:
        middle = top + PLOT_H / 2
        out.append(_label(14, middle, _fit(ylabel, PLOT_H, 12, cut), size=12,
                          transform="rotate(-90 14 %g)" % middle))
    return out


def _note_repeated(axis, labels, repeated):
    """Add (axis, label) to `repeated`, when it is a list, for the first label that two
    neighboring ticks share."""
    if repeated is not None:
        same = [text for text, following in zip(labels, labels[1:]) if text == following]
        if same:
            repeated.append((axis, same[0]))


def repeated_tick_labels(spec):
    """Warnings, in plain words, for each axis of a parsed spec on which neighboring ticks
    would be drawn with the same label, or []. A label holds at most four significant digits
    below 0.0001 and from 100,000 up (whole-number ticks under PLAIN_TICK_BELOW are written
    in full) and at most six decimals in between (_fmt), so raw values that differ only
    beyond that cannot be told apart on the axis. Found by drawing: exact, whatever _fmt does."""
    repeated = []
    render_svg(spec, repeated)
    return ['the %s axis shows the same tick label more than once ("%s"), because its values differ only '
            "beyond the digits a label holds: choose another unit, or plot the difference from a base value "
            "(and name that value in the axis label), then draw it again" % (axis, text)
            for axis, text in repeated]


def _marker(shape, cx, cy, r, color):
    """One scatter mark. The shape, not only the color, says which series it is."""
    if shape == "square":
        return _el("rect", {"x": cx - r, "y": cy - r, "width": r * 2.0, "height": r * 2.0, "fill": color})
    if shape == "triangle":
        points = "%.2f,%.2f %.2f,%.2f %.2f,%.2f" % (cx, cy - r, cx + r, cy + r, cx - r, cy + r)
        return _el("polygon", {"points": points, "fill": color})
    if shape == "diamond":
        points = "%.2f,%.2f %.2f,%.2f %.2f,%.2f %.2f,%.2f" % (cx, cy - r, cx + r, cy, cx, cy + r, cx - r, cy)
        return _el("polygon", {"points": points, "fill": color})
    if shape == "cross":
        d = "M%.2f %.2f H%.2f M%.2f %.2f V%.2f" % (cx - r, cy, cx + r, cx, cy - r, cy + r)
        return _el("path", {"d": d, "stroke": color, "stroke-width": 2, "fill": "none"})
    return _el("circle", {"cx": float(cx), "cy": float(cy), "r": float(r), "fill": color})


def _line_style(i):
    """The stroke attributes of series number `i`: its color and its dash pattern."""
    return {"fill": "none", "stroke": _color(i), "stroke-width": 2, "stroke-dasharray": _dash(i),
            "stroke-linejoin": "round", "stroke-linecap": "round"}


def _hatch_defs(count):
    """One striped fill per bar series; the stripe angle differs per series."""
    patterns = []
    for i in range(count):
        angle = HATCH_ANGLES[i % len(HATCH_ANGLES)]
        tile = {"id": _hatch_id(i), "patternUnits": "userSpaceOnUse", "width": 6, "height": 6,
                "patternTransform": "rotate(%d)" % angle}
        patterns.append(_wrap("pattern", tile, [
            _el("rect", {"width": 6, "height": 6, "fill": _color(i), "opacity": 0.18}),
            _el("line", {"x1": 0, "y1": 0, "x2": 0, "y2": 6, "stroke": _color(i), "stroke-width": 2}),
        ]))
    return _wrap("defs", {}, patterns)


def _legend_labels(series, fallback, drawn):
    """Legend text for each series; an empty list when no legend is needed.

    A legend is drawn for two or more series, and for a lone series that was
    given a label (otherwise that label would appear nowhere in the picture).
    Labels cut to fit, and series past LEGEND_MAX_ROWS, are noted in `drawn`.
    """
    if len(series) < 2 and "label" not in series[0]:
        return []
    labels = [_fit(s.get("label") or fallback % (i + 1), LEGEND_MAX_WIDTH - 30, cut=drawn.cut)
              for i, s in enumerate(series)]
    if len(labels) > LEGEND_MAX_ROWS:
        drawn.unlisted = len(labels) - LEGEND_MAX_ROWS
        labels = labels[:LEGEND_MAX_ROWS] + ["+ %d more" % (len(labels) - LEGEND_MAX_ROWS)]
    return labels


def _left_margin(window, ylabel):
    """Where the plot frame starts: MARGIN_LEFT, or further right (not in the app, where the
    margin is fixed) when the y tick labels of `window` need more room than that leaves, so
    that a long label (1.47e+11, -0.002) is not printed over the y-axis name or cut off by the
    left side of the picture. The labels depend on the window only, never on the plot's width."""
    low, high = _expand(window[0], window[1])
    values, step = _ticks(low, high)
    widest = max((_text_width(_fmt(tick, step), 11) for tick in values), default=0)
    needed = math.ceil(8 + widest + (YLABEL_BAND if ylabel else 4))
    return min(MARGIN_LEFT_MAX, max(MARGIN_LEFT, needed))


def _plot_width(legend_labels, left=MARGIN_LEFT):
    """The legend sits beside the plot, so it can never cover a curve (the app
    draws it over the plot's top-right corner). The plot gives up that width, and what a
    left margin wider than MARGIN_LEFT takes."""
    width = W - left - MARGIN_RIGHT
    if not legend_labels:
        return width
    return width - LEGEND_GAP - (30 + max(_text_width(label, 11) for label in legend_labels))


def _legend(labels, kind, scale):
    """One row per series: a sample of its mark, then its label."""
    out = []
    x = scale.left + scale.width + LEGEND_GAP
    for i, label in enumerate(labels):
        y = MARGIN_TOP + 8.0 + i * 16
        out.append(_label(x + 28, y + 4, label, anchor="start", fill=INK))
        if i == LEGEND_MAX_ROWS:   # the "+ N more" row has no mark
            continue
        if kind == "scatter":
            out.append(_marker(_shape(i), x + 11, y, 4, _color(i)))
        elif kind == "bar":
            out.append(_el("rect", {"x": x, "y": y - 5, "width": 22, "height": 10,
                                    "fill": "url(#%s)" % _hatch_id(i), "stroke": _color(i)}))
        else:
            attrs = {"x1": x, "y1": y, "x2": x + 22, "y2": y}
            attrs.update(_line_style(i))
            out.append(_el("line", attrs))
    return out


# =============================================================================
# 5. The three chart bodies
# =============================================================================

def _function_body(spec, window, drawn, repeated=None):
    """The plot of a function spec: the axes, the curves clipped to the frame, and the legend.
    A curve that puts nothing inside the frame is noted in `drawn`."""
    legend = _legend_labels(spec["funcs"], "f%d(x)", drawn)
    left = _left_margin(window, spec.get("ylabel"))
    scale = _Scale(spec["domain"], window, _plot_width(legend, left), left)
    out = _axes(scale, spec.get("xlabel"), spec.get("ylabel"), repeated=repeated, cut=drawn.cut)
    # Curves may run past the top or bottom of the window; clip them to the
    # frame so they do not draw over the title and tick labels.
    frame = _el("rect", {"x": scale.left, "y": MARGIN_TOP, "width": scale.width, "height": PLOT_H})
    out.append(_wrap("defs", {}, [_wrap("clipPath", {"id": "plot-area"}, [frame])]))
    curves = []
    for i, func in enumerate(spec["funcs"]):
        steps = _curve_steps(func["fn"], spec["domain"], scale, window)
        if not _strokes_inside(steps):
            drawn.unseen.append(i + 1)
        attrs = {"d": " ".join("%s%.2f %.2f" % step for step in steps)}
        attrs.update(_line_style(i))
        curves.append(_el("path", attrs))
    out.append(_wrap("g", {"clip-path": "url(#plot-area)"}, curves))
    return out + _legend(legend, "line", scale)


def _line_or_scatter_body(spec, drawn, repeated=None):
    """The plot of a line or scatter chart: axes fitted to the data with DATA_PAD of air above
    and below, each series as a path or as marks, and the legend. A series of a line chart
    with a single point, for which no line is drawn, is noted in `drawn`."""
    legend = _legend_labels(spec["data"], "series %d", drawn)
    xs = [x for series in spec["data"] for x, _ in series["points"]]
    ys = [y for series in spec["data"] for _, y in series["points"]]
    y_low, y_high = _expand(min(ys), max(ys))
    pad = (y_high - y_low) * DATA_PAD
    window = (y_low - pad, y_high + pad)
    left = _left_margin(window, spec.get("ylabel"))
    scale = _Scale((min(xs), max(xs)), window, _plot_width(legend, left), left)
    out = _axes(scale, spec.get("xlabel"), spec.get("ylabel"), repeated=repeated, cut=drawn.cut)
    for i, series in enumerate(spec["data"]):
        if spec["kind"] == "line" and len(series["points"]) == 1:
            drawn.one_point.append(i + 1)
        if spec["kind"] == "scatter":
            marks = [_marker(_shape(i), scale.x(x), scale.y(y), 4, _color(i)) for x, y in series["points"]]
            out.append(_wrap("g", {}, marks))
        else:
            steps = ["%s%.2f %.2f" % ("L" if j else "M", scale.x(x), scale.y(y))
                     for j, (x, y) in enumerate(series["points"])]
            attrs = {"d": " ".join(steps)}
            attrs.update(_line_style(i))
            out.append(_el("path", attrs))
    return out + _legend(legend, spec["kind"], scale)


def _bar_group_count(spec):
    """How many groups of bars the chart has: the longest series, or the categories when there are more."""
    return max([len(series["points"]) for series in spec["data"]] + [len(spec.get("categories", []))])


def _bar_group_label(spec, group):
    """Name under a group of bars: its category, else the x value the spec gave it."""
    categories = spec.get("categories", [])
    if group < len(categories):
        return categories[group]
    if categories:
        return ""
    for series in spec["data"]:
        if group < len(series["points"]):
            return _fmt(series["points"][group][0])
    return ""


def _bar_body(spec, drawn, repeated=None):
    """The plot of a bar chart: a y-axis that always includes zero, striped bars side by side in
    groups, a name under each group, and the legend. Each group's name and the text that
    fitted under it are noted in `drawn`."""
    # Bars are placed by position (first point, second point, ...), not by x value.
    legend = _legend_labels(spec["data"], "series %d", drawn)
    ys = [y for series in spec["data"] for _, y in series["points"]]
    # Bars grow from zero, so zero is always on the axis. (The app starts the
    # top of the axis at the largest value, which loses the baseline when every
    # value is negative.)
    y_low, y_high = min(0.0, min(ys)), max(0.0, max(ys))
    if not y_high > y_low:
        y_high = y_low + 1
    pad = (y_high - y_low) * DATA_PAD
    window = (y_low - pad if y_low < 0 else y_low, y_high + pad if y_high > 0 else y_high)
    left = _left_margin(window, spec.get("ylabel"))
    scale = _Scale((0.0, 1.0), window, _plot_width(legend, left), left)
    baseline = scale.y(0.0)

    groups = _bar_group_count(spec)
    group_w = scale.width / max(1, groups)
    bar_w = group_w * BAR_GROUP_FILL / len(spec["data"])

    out = _axes(scale, spec.get("xlabel"), spec.get("ylabel"), x_ticks=False, repeated=repeated, cut=drawn.cut)
    out.append(_hatch_defs(len(spec["data"])))
    for si, series in enumerate(spec["data"]):
        for gi, (_, y) in enumerate(series["points"]):
            x = scale.left + gi * group_w + group_w * (1 - BAR_GROUP_FILL) / 2 + si * bar_w
            y_top = scale.y(y)
            out.append(_el("rect", {"x": x, "y": min(y_top, baseline), "width": bar_w,
                                    "height": abs(y_top - baseline),
                                    "fill": "url(#%s)" % _hatch_id(si), "stroke": _color(si)}))
    drawn.bar_room = group_w - 4
    for gi in range(groups):
        name = " ".join(_clean(_bar_group_label(spec, gi)).split())
        text = _fit(name, drawn.bar_room)
        if text == "…":   # not even one character fits
            text = ""
        if text:
            out.append(_label(scale.left + gi * group_w + group_w / 2, MARGIN_TOP + PLOT_H + 16, text))
        drawn.bar_names.append((name, text))
    return out + _legend(legend, "bar", scale)


# =============================================================================
# 6. Description for screen readers, and the finished SVG
# =============================================================================

def _range_text(low, high):
    """A range as the description words it: "[low, high]"."""
    return "[%s, %s]" % (_fmt(low), _fmt(high))


def _function_alt(spec, window):
    """Built from labels and ranges only - never the raw expression text."""
    count = len(spec["funcs"])
    labels = ", ".join(f.get("label") or "curve %d" % (i + 1) for i, f in enumerate(spec["funcs"]))
    axes = ""
    if spec.get("xlabel") or spec.get("ylabel"):
        axes = " Axes: x is %s, y is %s." % (spec.get("xlabel") or "x", spec.get("ylabel") or "y")
    return "Graph of %s over x in %s, y in %s. Curves: %s.%s" % (
        "1 function" if count == 1 else "%d functions" % count,
        _range_text(spec["domain"][0], spec["domain"][1]), _range_text(window[0], window[1]), labels, axes)


def _data_alt(spec):
    """The description of a data chart for screen readers: its kind, the axis names, and each
    series with its number of points."""
    kind_word = {"bar": "Bar", "scatter": "Scatter", "line": "Line"}[spec["kind"]]
    series = ", ".join("%s (%d points)" % (s.get("label") or "series %d" % (i + 1), len(s["points"]))
                       for i, s in enumerate(spec["data"]))
    return "%s chart. X: %s, Y: %s. Series: %s." % (
        kind_word, spec.get("xlabel") or "x", spec.get("ylabel") or "y", series)


def render_svg(spec, repeated=None, drawn=None):
    """The chart as SVG text. `spec` must come from parse_spec. `repeated`, a list when given,
    gains an entry for each axis whose neighboring ticks share a label (see _axes). `drawn`,
    a _Drawn when given, gains what the drawing left out or cut short (see drawn_faults)."""
    if drawn is None:
        drawn = _Drawn()
    if spec["type"] == "function":
        window = spec.get("range") or _auto_y_range(spec["funcs"], spec["domain"])
        drawn.window = window
        heading = spec.get("title") or "Function graph"
        description = _function_alt(spec, window)
        body = _function_body(spec, window, drawn, repeated)
    else:
        heading = spec.get("title") or "Chart"
        description = _data_alt(spec)
        body = (_bar_body if spec["kind"] == "bar" else _line_or_scatter_body)(spec, drawn, repeated)

    parts = [
        _el("title", {"id": "chart-title"}, heading),
        _el("desc", {"id": "chart-desc"}, description),
        # Own background, so the dark text stays readable in a dark viewer.
        _el("rect", {"width": W, "height": H, "fill": SURFACE}),
    ]
    if spec.get("title"):
        parts.append(_label(W / 2, 17, _fit(spec["title"], W - 40, 13, drawn.cut), size=13, fill=INK,
                            **{"font-weight": 600}))
    root = {"xmlns": "http://www.w3.org/2000/svg", "viewBox": "0 0 %d %d" % (W, H), "width": W, "height": H,
            "role": "img", "aria-labelledby": "chart-title chart-desc", "font-family": FONT}
    return _wrap("svg", root, [""] + parts + body + [""], joiner="\n") + "\n"


# =============================================================================
# 6b. What the drawing left out
# =============================================================================
#
# check() looks at the form of a spec. A spec of sound form can still give a picture
# that does not show what it asks for: a curve outside the chosen window, bar names cut
# until two read the same, a wave too fast for the points it is drawn from. The tutor
# never looks at the picture, so these are found here, by drawing it.

def drawn_faults(spec, figure=False):
    """(problems, warnings), each in plain words, that only drawing a parsed spec shows.

    problems: something the spec asks for is missing from the picture, or cannot be told
    from another part of it: a function with no stroke inside the frame, a series of a
    line chart with a single point, a bar whose name does not fit at all, two bars whose
    different names were cut to the same text. A quiz figure with any is refused
    (parse_spec with strict=True); a lesson chart is drawn and they become warnings (make).
    warnings: drawn, but not as written: a curve that changes too fast for its samples
    (_too_fast), a title, axis name or legend label cut short, series the legend does not
    list, bar names cut but still different. With figure=True (a quiz figure), also a data
    chart with more rows than its table lists.
    """
    drawn = _Drawn()
    render_svg(spec, drawn=drawn)
    problems, warnings = [], []
    if spec["type"] == "function":
        for number in drawn.unseen:
            problems.append('function %d does not show: nothing of its curve is drawn inside the plot (x in %s, '
                            'y in %s); change "domain" or "range" so that it is, then draw it again'
                            % (number, _range_text(spec["domain"][0], spec["domain"][1]),
                               _range_text(drawn.window[0], drawn.window[1])))
        for number, func in enumerate(spec["funcs"], 1):
            if number not in drawn.unseen and _too_fast(func["fn"], spec["domain"], drawn.window):
                warnings.append('function %d changes too fast to be drawn on this range, so the picture shows '
                                'a different, slower curve: narrow "domain" so that only a few of its waves '
                                "cross the plot, then draw it again" % number)
    else:
        for number in drawn.one_point:
            problems.append('series %d has a single point, and a line chart draws nothing for one point: '
                            'give it a second point, or use "kind": "scatter"' % number)
        _bar_name_faults(drawn, problems, warnings)
        if figure and _table_rows(spec) > FIGURE_ROWS:
            warnings.append("the table that stands in for the picture lists %d of this chart's %d rows, so a "
                            "learner who cannot see the picture cannot read the others: use at most %d points"
                            % (FIGURE_ROWS, _table_rows(spec), FIGURE_ROWS))
    if drawn.cut:
        warnings.append('%s too long to fit and cut short (shown as "%s"%s): shorten %s'
                        % ("a title or label is" if len(drawn.cut) == 1 else "%d titles or labels are"
                           % len(drawn.cut), _clip(drawn.cut[0], 40),
                           " and %d more" % (len(drawn.cut) - 1) if len(drawn.cut) > 1 else "",
                           "it" if len(drawn.cut) == 1 else "them"))
    if drawn.unlisted:
        warnings.append("the legend lists the first %d series only, so the other %d cannot be told apart "
                        "by name: use fewer series" % (LEGEND_MAX_ROWS, drawn.unlisted))
    return problems, warnings


def _bar_name_faults(drawn, problems, warnings):
    """Add what became of the names under the bars: a problem for names left out because not
    one character fits, a problem for different names cut to the same text, a warning for
    names cut but still different."""
    fits = int(drawn.bar_room / _text_width("x", 11))
    room = "%s under each of the %d bars" % (
        "about %d characters fit" % fits if fits > 1 else "there is no room for a name", len(drawn.bar_names))
    advice = "shorten the names so that they differ early, or use fewer bars"
    left_out = [name for name, text in drawn.bar_names if name and not text]
    if left_out:
        problems.append('%d of the bar names are not drawn ("%s"%s): %s; %s'
                        % (len(left_out), _clip(left_out[0], 40),
                           " and %d more" % (len(left_out) - 1) if len(left_out) > 1 else "", room, advice))
    shown = {}   # the text drawn -> the different names cut to it
    for name, text in drawn.bar_names:
        if text and text != name and name not in shown.setdefault(text, []):
            shown[text].append(name)
    same = sorted(text for text, names in shown.items() if len(names) > 1)
    if same:
        problems.append('%d different bar names are all drawn as "%s"%s: %s; %s'
                        % (len(shown[same[0]]), same[0],
                           ", and other names share a text in the same way" if len(same) > 1 else "",
                           room, advice))
    cut = sorted(text for text, names in shown.items() if len(names) == 1)
    if cut:
        warnings.append('%d of the bar names are cut short to fit (one is shown as "%s"): %s'
                        % (len(cut), cut[0], room))


# =============================================================================
# 7. Value table (for chat, and for surfaces that cannot show the file)
# =============================================================================

def _cell(value, digits=CELL_DIGITS):
    """A number to about `digits` significant figures; "undefined" where a function has no value."""
    if value is None:
        return ""
    if not math.isfinite(value):
        return "undefined"
    if value == 0:
        return "0"
    if not 1e-4 <= abs(value) < 1e7:
        return "%.*g" % (digits - 1, value)
    decimals = max(0, digits - 1 - int(math.floor(math.log10(abs(value)))))
    text = "%.*f" % (decimals, value)
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if float(text) == 0 else text


def _cells(values):
    """One column of sampled values as cells: to CELL_DIGITS significant figures, or to as many
    more (up to CELL_DIGITS_MAX) as it takes for values that differ to read differently
    (1.0001 and 1.0003 are not both "1"). Values that differ only in rounding noise, beyond
    CELL_DIGITS_MAX, still read the same, and add no digits."""
    best, most = None, 0
    for digits in range(CELL_DIGITS, CELL_DIGITS_MAX + 1):
        cells = [_cell(value, digits) for value in values]
        if len(set(cells)) > most:
            best, most = cells, len(set(cells))
    return best or []


def _exact_cell(value):
    """A number of a data chart as the spec gave it (up to CELL_DIGITS_MAX significant
    figures): these are the tutor's own numbers, and a question may turn on any digit."""
    if value is None:
        return ""
    return "0" if value == 0 else "%.*g" % (CELL_DIGITS_MAX, value)


def _md(text):
    """Text safe inside one markdown table cell."""
    return _clip(text, CELL_MAX_CHARS).replace("|", "\\|")


def _pick(count, rows):
    """Indexes of at most `rows` items spread evenly over `count`, always with the first and last."""
    if count <= rows:
        return list(range(count))
    if rows < 2:
        return [0]
    return sorted(set(int(math.floor(i * (count - 1) / (rows - 1) + 0.5)) for i in range(rows)))


def _markdown_table(header, lines, total=None):
    """A markdown table. When `total` is larger than the number of rows given, a last line says
    how many of them are shown."""
    out = ["| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
    out += ["| " + " | ".join(line) + " |" for line in lines]
    if total is not None and total > len(lines):
        out.append("")
        out.append("(%d of %d rows shown)" % (len(lines), total))
    return "\n".join(out)


def _function_table(spec, rows, hide_expressions):
    """The value table of a function plot: at most `rows` round x values, and each function's value there."""
    low, high = spec["domain"]
    # Round x values (-4, -2, 0, 2, 4) read better than evenly cut ones (-3.33).
    xs = []
    for count in range(max(1, rows - 1), 0, -1):
        xs = _ticks(low, high, count)[0]
        if len(xs) <= rows:
            break
    header = [_md(spec.get("xlabel") or "x")]
    for number, func in enumerate(spec["funcs"], 1):
        if func.get("label"):
            header.append(_md(func["label"]))
        elif hide_expressions:   # the name the legend uses
            header.append("f(x)" if len(spec["funcs"]) == 1 else "f%d(x)" % number)
        else:
            header.append("`%s`" % _md(func["expr"]))
    xs = xs[:max(1, rows)]
    columns = [_cells(xs)] + [_cells([f["fn"](x) for x in xs]) for f in spec["funcs"]]
    return _markdown_table(header, [list(line) for line in zip(*columns)])


def _table_rows(spec):
    """How many rows the value table of a data chart has when none is left out."""
    if spec["kind"] == "bar":
        return _bar_group_count(spec)
    return len(set(x for series in spec["data"] for x, _ in series["points"]))


def _data_table(spec, rows):
    """The value table of a data chart: a row per group of bars, or per distinct x of a line or
    scatter chart; at most `rows` of them, spread evenly from the first to the last."""
    series_names = [_md(s.get("label") or "series %d" % (i + 1)) for i, s in enumerate(spec["data"])]
    if spec["kind"] == "bar":
        groups = _bar_group_count(spec)
        header = [_md(spec.get("xlabel") or "category")] + series_names
        lines = []
        for gi in _pick(groups, rows):
            ys = [s["points"][gi][1] if gi < len(s["points"]) else None for s in spec["data"]]
            # A group with no name is shown by its position, marked so it cannot pass for a value.
            lines.append([_md(_bar_group_label(spec, gi) or "#%d" % (gi + 1))] + [_exact_cell(y) for y in ys])
        return _markdown_table(header, lines, groups)

    xs = sorted(set(x for s in spec["data"] for x, _ in s["points"]))
    header = [_md(spec.get("xlabel") or "x")] + series_names
    lines = []
    for index in _pick(len(xs), rows):
        x = xs[index]
        cells = [", ".join(_exact_cell(py) for px, py in s["points"] if px == x) for s in spec["data"]]
        lines.append([_exact_cell(x)] + cells)
    return _markdown_table(header, lines, len(xs))


def value_table(spec, rows=TABLE_ROWS, hide_expressions=False):
    """A small markdown table of the chart's values. `spec` must come from parse_spec.

    A function plot is sampled at round x values, at most `rows` of them. A data chart's
    own numbers are listed in full, at most `rows` rows of them (a last line says so when
    some are left out).

    An unlabeled function's column is headed by its expression, which helps in
    a lesson; hide_expressions=True heads it f(x) instead (a quiz figure must
    not print the formula a question may ask the learner to recognize).
    """
    if spec["type"] == "function":
        return _function_table(spec, rows, hide_expressions)
    return _data_table(spec, rows)


# =============================================================================
# 8. Writing a chart into the learner's folder
# =============================================================================

def make(home, spec_obj, name=None, store=None):
    """A lesson chart: validate `spec_obj` (a dict or JSON text), write
    charts/<file name>.svg in the learner home and return {"path", "table",
    "dirty"}, plus "warnings" when parts of the spec were dropped, defaulted or
    simplified, an axis shows one tick label twice, or the drawing left something out
    (drawn_faults). Whatever can be drawn is drawn; E_BAD_CHART when nothing can.

    The file name comes from `name`, else the title; when neither has a letter
    or digit to make a file name from (a title such as "θ", or none at all) it
    is chart-<first 8 hex digits of the spec's hash>.svg, so charts without a
    usable name never overwrite one another. `store` is only passed by tests.
    """
    spec, problems, warnings = check(spec_obj)
    if spec is None:
        raise _bad_chart(problems)
    if store is None:
        from . import store   # imported late: charts can be rendered without a learner folder
    relpath = "charts/%s.svg" % _file_stem(spec, name, store)
    written = store.write_text(home, relpath, render_svg(spec))
    result = {"path": written, "table": value_table(spec), "dirty": [written]}
    faults, noticed = drawn_faults(spec)
    warnings = warnings + repeated_tick_labels(spec) + noticed
    if problems or faults or warnings:
        result["warnings"] = problems + faults + warnings
    return result


def figure(home, spec, stem, store=None):
    """A quiz question's figure: draw `spec` into charts/<stem>.svg in the
    learner home and return {"path", "table"} (the same value table a lesson
    chart gets, except that an unlabeled curve is headed f(x), never by its
    formula, and that a data chart lists up to FIGURE_ROWS rows instead of
    TABLE_ROWS: where the picture cannot be shown, the table is all the learner
    has to answer from). The path is the only file written; the caller adds it to "dirty".

    `spec` is the question's raw chart (a dict or JSON text), or what
    parse_spec returned for it. A raw spec goes through the same checks as a
    lesson chart, strictly: E_BAD_CHART when any part of it cannot be drawn as
    written, because a question about a curve that is not drawn cannot be
    answered. `stem` is used as given (no slug), e.g. "<quiz_id>-q3"; letters,
    digits, "-", "_" and "." only, else E_BAD_PATH. `store` is only passed by tests.
    """
    stem = _checked_stem(stem)
    parsed = spec if _is_parsed(spec) else parse_spec(spec, strict=True)
    if store is None:
        from . import store
    written = store.write_text(home, "charts/%s.svg" % stem, render_svg(parsed))
    rows = FIGURE_ROWS if parsed["type"] == "data" else TABLE_ROWS
    return {"path": written, "table": value_table(parsed, rows, hide_expressions=True)}


_STEM = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


def _checked_stem(stem):
    """`stem` without a trailing .svg. E_BAD_PATH unless it starts with a letter or digit, holds
    only letters, digits, "-", "_" and ".", has no "..", and is at most STEM_MAX_CHARS long."""
    if isinstance(stem, str) and stem.lower().endswith(".svg"):
        stem = stem[:-4]
    if not isinstance(stem, str) or not _STEM.match(stem) or ".." in stem or len(stem) > STEM_MAX_CHARS:
        raise EttaError("E_BAD_PATH", "%r is not a usable chart file name." % (str(stem)[:80],),
                        "Use up to %d letters, digits, '-', '_' or '.', e.g. q-20261220-153000-alg_026-q3."
                        % STEM_MAX_CHARS)
    return stem


def _file_stem(spec, name, store):
    """The lesson chart's file name, without .svg (see make)."""
    for wanted in (name, spec.get("title")):
        if not isinstance(wanted, str):
            continue
        if wanted.lower().endswith(".svg"):
            wanted = wanted[:-4]
        if _nameable(wanted):
            return store.slug(wanted)
    return "chart-" + spec_hash(spec)[:8]


def _nameable(text):
    """True when `text` has a letter or digit that survives as a file name
    (store.slug keeps ASCII letters and digits after folding accents)."""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return re.search(r"[A-Za-z0-9]", folded) is not None


def spec_hash(spec):
    """sha256 hex of a parsed spec as drawn (expressions, points, labels, ranges),
    independent of key order and spacing in the file it came from."""
    canonical = {key: spec[key] for key in ("type", "kind", "domain", "range", "title", "xlabel", "ylabel",
                                            "categories") if key in spec}
    if spec["type"] == "function":
        canonical["funcs"] = [{key: f[key] for key in ("expr", "label") if key in f} for f in spec["funcs"]]
    else:
        canonical["data"] = spec["data"]
    text = json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _is_parsed(obj):
    """True for a spec parse_spec produced, which can be drawn as it is.

    A function plot holds compiled functions, which JSON cannot carry, so it
    cannot be forged by question data. A data chart is plain data; it is taken
    as parsed only when every value already has its parsed form (float points,
    text labels and categories) and it is within twice the spec size limit
    (parsing can lengthen a spec a little: 2 -> 2.0, "^-1" -> "⁻¹").
    """
    if not isinstance(obj, dict) or obj.get("type") not in ("function", "data"):
        return False
    texts = [obj.get(key) for key in ("title", "xlabel", "ylabel") if key in obj]
    if obj["type"] == "function":
        funcs = obj.get("funcs")
        return (isinstance(funcs, list) and bool(funcs) and _finite_pair(obj.get("domain")) is not None
                and ("range" not in obj or _finite_pair(obj["range"]) is not None)
                and all(isinstance(f, dict) and callable(f.get("fn")) and isinstance(f.get("expr"), str)
                        and isinstance(f.get("label", ""), str) for f in funcs)
                and all(isinstance(text, str) for text in texts))
    data = obj.get("data")
    if obj.get("kind") not in CHART_KINDS or not isinstance(data, list) or not data:
        return False
    size = _json_size(obj, 2 * BODY_MAX_BYTES)
    if size is None or size > 2 * BODY_MAX_BYTES:
        return False
    if "categories" in obj:
        categories = obj["categories"]
        texts += categories if isinstance(categories, list) else [None]
    for series in data:
        if not isinstance(series, dict) or not isinstance(series.get("points"), list) or not series["points"]:
            return False
        texts.append(series.get("label", ""))
        for point in series["points"]:
            if not (isinstance(point, list) and len(point) == 2
                    and all(isinstance(v, float) and math.isfinite(v) for v in point)):
                return False
    return all(isinstance(text, str) for text in texts)
