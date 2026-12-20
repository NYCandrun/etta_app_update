"""Charts for lessons: a small JSON chart spec in, a static SVG picture and a value table out.

Port of the desktop app's chart code:
  parse_spec   <- src/lib/chartSpec.ts   (what a valid spec is, what gets dropped)
  render_svg   <- src/components/Chart.tsx (sampling, ranges, ticks, marks)

Two kinds of spec:
  function plot  {"funcs": [{"expr": "x^2", "label": "parabola"}], "domain": [-4, 4], "range": [0, 10]}
  data chart     {"kind": "line" | "scatter" | "bar", "data": [{"label": "...", "points": [[x, y], ...]}],
                  "categories": ["A", "B"]}
Both accept "title", "xlabel", "ylabel".

The SVG is one self-contained file: no script, no links, no web fonts, fixed
colours on its own white background so it reads the same in light and dark
viewers. Series are told apart by colour AND by dash pattern (lines), marker
shape (scatter) or hatch angle (bars).

The constants below belong to the chart renderer only, so they live here rather
than in constants.py.
"""

import json
import math
import re
from decimal import ROUND_HALF_UP, Decimal
from xml.sax.saxutils import escape, quoteattr

from . import plotexpr
from .errors import EttaError

# --- spec limits and defaults (chartSpec.ts) -----------------------------------
BODY_MAX_BYTES = 8 * 1024
DEFAULT_DOMAIN = (-10.0, 10.0)
CHART_KINDS = ("line", "scatter", "bar")

# --- canvas and sampling (Chart.tsx) ---------------------------------------------
W = 640
H = 400
MARGIN_TOP, MARGIN_RIGHT, MARGIN_BOTTOM, MARGIN_LEFT = 28, 20, 44, 56
PLOT_W = W - MARGIN_LEFT - MARGIN_RIGHT
PLOT_H = H - MARGIN_TOP - MARGIN_BOTTOM
SAMPLES = 240               # points sampled per function
Y_CLAMP_FACTOR = 4          # a sample more than 4 window-heights outside the window is a gap
TRIM_LOW, TRIM_HIGH = 0.02, 0.98   # auto y-range ignores the extreme 2% at each end
AUTO_PAD = 0.05             # function plots: 5% air above and below
DATA_PAD = 0.08             # data charts: 8%
TICK_COUNT = 5
BAR_GROUP_FILL = 0.7        # bars take 70% of their group's width
BREAK_BISECTIONS = 8        # see _find_break (not in the app)

# --- look ------------------------------------------------------------------------
SURFACE = "#ffffff"
INK = "#191919"
INK_MUTED = "#666666"
GRID = "#e7e7e7"
FRAME = "#c2c2c2"
# Five colours and four dash patterns: the pair repeats only after 20 series.
# This order keeps neighbouring colours apart for colour-blind readers.
SERIES_COLORS = ("#257de0", "#f47230", "#00b894", "#6a4ce2", "#ec4647")
DASHES = ("", "6 4", "2 4", "8 3 2 3")
SHAPES = ("circle", "square", "triangle", "diamond", "cross")
HATCH_ANGLES = (0, 45, 90, 135, 22)
FONT = "system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif"
LEGEND_GAP = 12             # between the plot frame and the legend beside it
LEGEND_MAX_WIDTH = 190
LEGEND_MAX_ROWS = 18
CELL_MAX_CHARS = 40         # value-table cells

FIX = ('Send one JSON object. Function plot: {"funcs":[{"expr":"x^2","label":"parabola"}],"domain":[-4,4]}. '
       'Data chart: {"kind":"line"|"scatter"|"bar","data":[{"label":"...","points":[[x,y],...]}]}. '
       'Expressions use the variable x with + - * / ^, brackets, pi, e and functions such as sin(x), sqrt(x), ln(x).')


# =============================================================================
# 1. Spec validation
# =============================================================================

def parse_spec(obj):
    """Normalise a chart spec (a dict, or its JSON text). Returns None when nothing can be drawn."""
    return _parse(obj)[0]


def _parse(obj):
    """(spec or None, notes). The notes say in plain words what was wrong, dropped or defaulted."""
    notes = []
    too_big = "the spec is larger than %d bytes" % BODY_MAX_BYTES
    if isinstance(obj, str):
        if len(obj.encode("utf-8", "replace")) > BODY_MAX_BYTES:
            return None, [too_big]
        try:
            obj = json.loads(obj)
        except (ValueError, RecursionError):
            return None, ["the spec is not valid JSON"]
    elif _json_size(obj) > BODY_MAX_BYTES:
        return None, [too_big]
    if not isinstance(obj, dict):
        return None, ["the spec must be one JSON object"]

    # "funcs" wins when both are present, as in the app.
    if "funcs" in obj:
        spec = _parse_function(obj, notes)
    elif "data" in obj:
        spec = _parse_data(obj, notes)
    else:
        return None, ['the spec needs "funcs" (a function plot) or "data" (a data chart)']
    if spec is not None and any("$" in text or "\\" in text for text in _visible_texts(spec)):
        notes.append("labels are drawn as plain text, so LaTeX will not render in the picture; "
                     "write x^2 or x² instead of $x^2$")
    return spec, notes


def _json_size(obj):
    try:
        return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace"))
    except (TypeError, ValueError, RecursionError):
        return BODY_MAX_BYTES + 1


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


def _copy_text_fields(obj, spec):
    for key in ("title", "xlabel", "ylabel"):
        if isinstance(obj.get(key), str):
            spec[key] = obj[key]


def _parse_function(obj, notes):
    raw = obj["funcs"]
    if not isinstance(raw, list) or not raw:
        notes.append('"funcs" must be a non-empty list of {"expr": "..."}')
        return None
    funcs = []
    for number, item in enumerate(raw, 1):
        expr = item.get("expr") if isinstance(item, dict) else None
        if not isinstance(expr, str):
            notes.append('function %d dropped: it needs an "expr" string' % number)
            continue
        try:
            fn = plotexpr.compile(expr)
        except ValueError as err:
            notes.append("function %d dropped: %s" % (number, err))
            continue
        func = {"expr": expr, "fn": fn}
        if isinstance(item.get("label"), str):
            func["label"] = item["label"]
        funcs.append(func)
    if not funcs:
        return None

    spec = {"type": "function", "domain": _finite_pair(obj.get("domain")), "funcs": funcs}
    if spec["domain"] is None:
        spec["domain"] = list(DEFAULT_DOMAIN)
        if "domain" in obj:
            notes.append('"domain" ignored (it must be [low, high] with low < high); using -10 to 10')
    _copy_text_fields(obj, spec)
    y_range = _finite_pair(obj.get("range"))
    if y_range is not None:
        spec["range"] = y_range
    elif "range" in obj:
        notes.append('"range" ignored (it must be [low, high] with low < high); the y-axis was fitted automatically')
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


def _parse_data(obj, notes):
    kind = obj.get("kind")
    if not isinstance(kind, str) or kind not in CHART_KINDS:
        notes.append('"kind" must be "line", "scatter" or "bar"')
        return None
    raw = obj["data"]
    if not isinstance(raw, list) or not raw:
        notes.append('"data" must be a non-empty list of {"points": [[x, y], ...]}')
        return None
    data = []
    for number, item in enumerate(raw, 1):
        points, skipped = _parse_points(item.get("points") if isinstance(item, dict) else None)
        if not points:
            notes.append("series %d dropped: it has no [x, y] points with finite numbers" % number)
            continue
        if skipped:
            notes.append("series %d: %d point(s) skipped (each must be [x, y] with finite numbers)" % (number, skipped))
        series = {"points": points}
        if isinstance(item.get("label"), str):
            series["label"] = item["label"]
        data.append(series)
    if not data:
        return None

    spec = {"type": "data", "kind": kind, "data": data}
    _copy_text_fields(obj, spec)
    if isinstance(obj.get("categories"), list):
        categories = [c for c in obj["categories"] if isinstance(c, str)]
        if len(categories) < len(obj["categories"]):
            notes.append("categories that are not text were ignored (write numbers in quotes)")
        if categories:
            spec["categories"] = categories
    return spec


def _visible_texts(spec):
    texts = [spec.get(key, "") for key in ("title", "xlabel", "ylabel")]
    texts += [series.get("label", "") for series in spec.get("funcs", []) + spec.get("data", [])]
    return texts + spec.get("categories", [])


# =============================================================================
# 2. Numbers: labels, ticks, scales
# =============================================================================

def _to_fixed(value, decimals):
    """JavaScript's Number.toFixed (ties round away from zero)."""
    quantum = Decimal(1).scaleb(-decimals)
    return format(Decimal(value).quantize(quantum, rounding=ROUND_HALF_UP), "f")


def _to_exponential(value):
    """JavaScript's Number.toExponential(1): 150000 -> "1.5e+5"."""
    exact = Decimal(value)
    exponent = exact.adjusted()
    mantissa = exact.scaleb(-exponent).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    if abs(mantissa) >= 10:   # 9.96 rounded up to 10.0
        mantissa = (mantissa / 10).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        exponent += 1
    return "%se%s%d" % (mantissa, "+" if exponent >= 0 else "-", abs(exponent))


def _fmt(value, step=None):
    """Short label for a number. With a tick `step`, shows as many decimals as the step needs."""
    if not math.isfinite(value):
        return ""
    if value == 0:
        return "0"
    if abs(value) >= 1e5 or abs(value) < 1e-4:
        return _to_exponential(value)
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
    if not 1e-300 < span < 1e300:   # empty or reversed axis; also spans float maths cannot split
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

    def __init__(self, xdom, ydom, width=PLOT_W):
        self.xdom = _expand(xdom[0], xdom[1])
        self.ydom = _expand(ydom[0], ydom[1])
        self.width = width   # narrower than PLOT_W when a legend sits beside the plot

    def x(self, value):
        x0, x1 = self.xdom
        return MARGIN_LEFT + (value - x0) / (x1 - x0) * self.width

    def y(self, value):
        # SVG y grows downward, so flip.
        y0, y1 = self.ydom
        return MARGIN_TOP + (1 - (value - y0) / (y1 - y0)) * PLOT_H


# =============================================================================
# 3. Function sampling
# =============================================================================

def _sample_xs(domain):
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
    low, high = _expand(low, high)
    pad = (high - low) * AUTO_PAD
    return (low - pad, high + pad)


def _find_break(fn, left, right, limit):
    """None when the curve really runs from sample `left` to sample `right`;
    otherwise the two points nearest the break, one on each side of it.

    The app only lifts the pen at samples that are non-finite or far outside
    the window, so a pole that falls BETWEEN two ordinary samples (tan x) is
    still joined by a near-vertical stroke. Here a step taller than the whole
    window is halved a few times: on a continuous curve the step shrinks away;
    across a pole or a jump it does not.
    """
    (x0, y0), (x1, y1) = left, right
    for _ in range(BREAK_BISECTIONS):
        if abs(y1 - y0) <= limit:
            return None
        xm = (x0 + x1) / 2
        ym = fn(xm)
        if not math.isfinite(ym):   # landed exactly on the pole
            break
        if abs(ym - y0) >= abs(y1 - ym):   # keep the half with the bigger step
            x1, y1 = xm, ym
        else:
            x0, y0 = xm, ym
    if abs(y1 - y0) <= limit:
        return None
    return (x0, y0), (x1, y1)


def _curve_path(fn, domain, scale, window):
    """SVG path for one function. A new sub-path ("M") starts after every gap,
    so undefined stretches and asymptotes are breaks in the line, never strokes.

    Gaps: a sample with no finite value; a run of samples more than
    Y_CLAMP_FACTOR window-heights outside the window; a break found between
    two samples.
    """
    y_low, y_high = window
    span = y_high - y_low
    lowest = y_low - span * Y_CLAMP_FACTOR
    highest = y_high + span * Y_CLAMP_FACTOR

    def far_outside(sample):
        return not lowest <= sample[1] <= highest

    def step(command, sample):
        # Far-outside values are pinned to the edge of the allowed band, which
        # is well off screen; this keeps the numbers in the file small.
        x, y = sample
        return "%s%.2f %.2f" % (command, scale.x(x), scale.y(min(max(y, lowest), highest)))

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
            gap = _find_break(fn, previous, current, span)
            if gap:   # draw each branch right up to the break, but do not join them
                parts.append(step("L", gap[0]))
                parts.append(step("M", gap[1]))
            parts.append(step("L", current))
        previous = current
    return " ".join(parts)


# =============================================================================
# 4. SVG building blocks
# =============================================================================

# Characters XML 1.0 cannot carry at all (control codes, lone surrogates).
_NOT_XML = re.compile("[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")


def _clean(text):
    return _NOT_XML.sub("", str(text))


def _clip(text, limit):
    """`text` on one line, at most `limit` characters."""
    text = " ".join(_clean(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _text_width(text, size):
    """Rough pixel width (an SVG file cannot measure its own text). CJK counts double."""
    return sum(2 if ord(ch) > 0x2E7F else 1 for ch in text) * size * 0.56


def _fit(text, width, size=11):
    """`text` on one line, cut with an ellipsis if it would be wider than `width` pixels."""
    text = " ".join(_clean(text).split())
    if _text_width(text, size) <= width:
        return text
    while text and _text_width(text + "…", size) > width:
        text = text[:-1]
    return text.rstrip() + "…"


# Every attribute value and every piece of text goes through the three helpers
# below and is escaped there, so nothing that came from a spec can add markup.

def _attrs(attrs):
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
    return "hatch-%d" % i


def _label(x, y, text, size=11, anchor="middle", fill=INK_MUTED, **extra):
    attrs = {"x": float(x), "y": float(y), "fill": fill, "font-size": size, "text-anchor": anchor}
    attrs.update(extra)
    return _el("text", attrs, text)


def _axes(scale, xlabel, ylabel, x_ticks=True):
    """Gridlines, tick labels, zero lines, frame and axis titles."""
    out = []
    left, right = MARGIN_LEFT, MARGIN_LEFT + scale.width
    top, bottom = MARGIN_TOP, MARGIN_TOP + PLOT_H
    if x_ticks:
        values, step = _ticks(scale.xdom[0], scale.xdom[1])
        for tick in values:
            px = scale.x(tick)
            out.append(_el("line", {"x1": px, "y1": float(top), "x2": px, "y2": float(bottom), "stroke": GRID}))
            out.append(_label(px, bottom + 16, _fmt(tick, step)))
    values, step = _ticks(scale.ydom[0], scale.ydom[1])
    for tick in values:
        py = scale.y(tick)
        out.append(_el("line", {"x1": float(left), "y1": py, "x2": float(right), "y2": py, "stroke": GRID}))
        out.append(_label(left - 8, py + 4, _fmt(tick, step), anchor="end"))
    # The x- and y-axis themselves, when zero is inside the window (not in the
    # app; a maths plot is hard to read without them).
    if x_ticks and scale.xdom[0] < 0 < scale.xdom[1]:
        px = scale.x(0.0)
        out.append(_el("line", {"x1": px, "y1": float(top), "x2": px, "y2": float(bottom), "stroke": INK_MUTED}))
    if scale.ydom[0] < 0 < scale.ydom[1]:
        py = scale.y(0.0)
        out.append(_el("line", {"x1": float(left), "y1": py, "x2": float(right), "y2": py, "stroke": INK_MUTED}))
    out.append(_el("rect", {"x": left, "y": top, "width": scale.width, "height": PLOT_H,
                            "fill": "none", "stroke": FRAME}))
    if xlabel:
        out.append(_label(left + scale.width / 2, H - 6, _fit(xlabel, scale.width, 12), size=12))
    if ylabel:
        middle = top + PLOT_H / 2
        out.append(_label(14, middle, _fit(ylabel, PLOT_H, 12), size=12, transform="rotate(-90 14 %g)" % middle))
    return out


def _marker(shape, cx, cy, r, color):
    """One scatter mark. The shape, not only the colour, says which series it is."""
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


def _legend_labels(series, fallback):
    """Legend text for each series; an empty list when no legend is needed.

    A legend is drawn for two or more series, and for a lone series that was
    given a label (otherwise that label would appear nowhere in the picture).
    """
    if len(series) < 2 and "label" not in series[0]:
        return []
    labels = [_fit(s.get("label") or fallback % (i + 1), LEGEND_MAX_WIDTH - 30) for i, s in enumerate(series)]
    if len(labels) > LEGEND_MAX_ROWS:
        labels = labels[:LEGEND_MAX_ROWS] + ["+ %d more" % (len(labels) - LEGEND_MAX_ROWS)]
    return labels


def _plot_width(legend_labels):
    """The legend sits beside the plot, so it can never cover a curve (the app
    draws it over the plot's top-right corner). The plot gives up that width."""
    if not legend_labels:
        return PLOT_W
    return PLOT_W - LEGEND_GAP - (30 + max(_text_width(label, 11) for label in legend_labels))


def _legend(labels, kind, scale):
    """One row per series: a sample of its mark, then its label."""
    out = []
    x = MARGIN_LEFT + scale.width + LEGEND_GAP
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

def _function_body(spec, window):
    legend = _legend_labels(spec["funcs"], "f%d(x)")
    scale = _Scale(spec["domain"], window, _plot_width(legend))
    out = _axes(scale, spec.get("xlabel"), spec.get("ylabel"))
    # Curves may run past the top or bottom of the window; clip them to the
    # frame so they do not draw over the title and tick labels.
    frame = _el("rect", {"x": MARGIN_LEFT, "y": MARGIN_TOP, "width": scale.width, "height": PLOT_H})
    out.append(_wrap("defs", {}, [_wrap("clipPath", {"id": "plot-area"}, [frame])]))
    curves = []
    for i, func in enumerate(spec["funcs"]):
        attrs = {"d": _curve_path(func["fn"], spec["domain"], scale, window)}
        attrs.update(_line_style(i))
        curves.append(_el("path", attrs))
    out.append(_wrap("g", {"clip-path": "url(#plot-area)"}, curves))
    return out + _legend(legend, "line", scale)


def _line_or_scatter_body(spec):
    legend = _legend_labels(spec["data"], "series %d")
    xs = [x for series in spec["data"] for x, _ in series["points"]]
    ys = [y for series in spec["data"] for _, y in series["points"]]
    y_low, y_high = _expand(min(ys), max(ys))
    pad = (y_high - y_low) * DATA_PAD
    scale = _Scale((min(xs), max(xs)), (y_low - pad, y_high + pad), _plot_width(legend))
    out = _axes(scale, spec.get("xlabel"), spec.get("ylabel"))
    for i, series in enumerate(spec["data"]):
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


def _bar_body(spec):
    # Bars are placed by position (first point, second point, ...), not by x value.
    legend = _legend_labels(spec["data"], "series %d")
    ys = [y for series in spec["data"] for _, y in series["points"]]
    # Bars grow from zero, so zero is always on the axis. (The app starts the
    # top of the axis at the largest value, which loses the baseline when every
    # value is negative.)
    y_low, y_high = min(0.0, min(ys)), max(0.0, max(ys))
    if not y_high > y_low:
        y_high = y_low + 1
    pad = (y_high - y_low) * DATA_PAD
    window = (y_low - pad if y_low < 0 else y_low, y_high + pad if y_high > 0 else y_high)
    scale = _Scale((0.0, 1.0), window, _plot_width(legend))
    baseline = scale.y(0.0)

    groups = _bar_group_count(spec)
    group_w = scale.width / max(1, groups)
    bar_w = group_w * BAR_GROUP_FILL / len(spec["data"])

    out = _axes(scale, spec.get("xlabel"), spec.get("ylabel"), x_ticks=False)
    out.append(_hatch_defs(len(spec["data"])))
    for si, series in enumerate(spec["data"]):
        for gi, (_, y) in enumerate(series["points"]):
            x = MARGIN_LEFT + gi * group_w + group_w * (1 - BAR_GROUP_FILL) / 2 + si * bar_w
            y_top = scale.y(y)
            out.append(_el("rect", {"x": x, "y": min(y_top, baseline), "width": bar_w,
                                    "height": abs(y_top - baseline),
                                    "fill": "url(#%s)" % _hatch_id(si), "stroke": _color(si)}))
    for gi in range(groups):
        text = _fit(_bar_group_label(spec, gi), group_w - 4)
        if text and text != "…":
            out.append(_label(MARGIN_LEFT + gi * group_w + group_w / 2, MARGIN_TOP + PLOT_H + 16, text))
    return out + _legend(legend, "bar", scale)


# =============================================================================
# 6. Description for screen readers, and the finished SVG
# =============================================================================

def _range_text(low, high):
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
    kind_word = {"bar": "Bar", "scatter": "Scatter", "line": "Line"}[spec["kind"]]
    series = ", ".join("%s (%d points)" % (s.get("label") or "series %d" % (i + 1), len(s["points"]))
                       for i, s in enumerate(spec["data"]))
    return "%s chart. X: %s, Y: %s. Series: %s." % (
        kind_word, spec.get("xlabel") or "x", spec.get("ylabel") or "y", series)


def render_svg(spec):
    """The chart as SVG text. `spec` must come from parse_spec."""
    if spec["type"] == "function":
        window = spec.get("range") or _auto_y_range(spec["funcs"], spec["domain"])
        heading = spec.get("title") or "Function graph"
        description = _function_alt(spec, window)
        body = _function_body(spec, window)
    else:
        heading = spec.get("title") or "Chart"
        description = _data_alt(spec)
        body = _bar_body(spec) if spec["kind"] == "bar" else _line_or_scatter_body(spec)

    parts = [
        _el("title", {"id": "chart-title"}, heading),
        _el("desc", {"id": "chart-desc"}, description),
        # Own background, so the dark text stays readable in a dark viewer.
        _el("rect", {"width": W, "height": H, "fill": SURFACE}),
    ]
    if spec.get("title"):
        parts.append(_label(W / 2, 17, _fit(spec["title"], W - 40, 13), size=13, fill=INK,
                            **{"font-weight": 600}))
    root = {"xmlns": "http://www.w3.org/2000/svg", "viewBox": "0 0 %d %d" % (W, H), "width": W, "height": H,
            "role": "img", "aria-labelledby": "chart-title chart-desc", "font-family": FONT}
    return _wrap("svg", root, [""] + parts + body + [""], joiner="\n") + "\n"


# =============================================================================
# 7. Value table (for chat, and for surfaces that cannot show the file)
# =============================================================================

def _cell(value):
    """A number to about four significant figures; "undefined" where a function has no value."""
    if value is None:
        return ""
    if not math.isfinite(value):
        return "undefined"
    if value == 0:
        return "0"
    if not 1e-4 <= abs(value) < 1e7:
        return "%.3g" % value
    decimals = max(0, 3 - int(math.floor(math.log10(abs(value)))))
    text = "%.*f" % (decimals, value)
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if float(text) == 0 else text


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
    out = ["| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
    out += ["| " + " | ".join(line) + " |" for line in lines]
    if total is not None and total > len(lines):
        out.append("")
        out.append("(%d of %d rows shown)" % (len(lines), total))
    return "\n".join(out)


def _function_table(spec, rows):
    low, high = spec["domain"]
    # Round x values (-4, -2, 0, 2, 4) read better than evenly cut ones (-3.33).
    xs = []
    for count in range(max(1, rows - 1), 0, -1):
        xs = _ticks(low, high, count)[0]
        if len(xs) <= rows:
            break
    header = [_md(spec.get("xlabel") or "x")]
    header += [_md(f["label"]) if f.get("label") else "`%s`" % _md(f["expr"]) for f in spec["funcs"]]
    lines = [[_cell(x)] + [_cell(f["fn"](x)) for f in spec["funcs"]] for x in xs[:max(1, rows)]]
    return _markdown_table(header, lines)


def _data_table(spec, rows):
    series_names = [_md(s.get("label") or "series %d" % (i + 1)) for i, s in enumerate(spec["data"])]
    if spec["kind"] == "bar":
        groups = _bar_group_count(spec)
        header = [_md(spec.get("xlabel") or "category")] + series_names
        lines = []
        for gi in _pick(groups, rows):
            ys = [s["points"][gi][1] if gi < len(s["points"]) else None for s in spec["data"]]
            lines.append([_md(_bar_group_label(spec, gi) or str(gi + 1))] + [_cell(y) for y in ys])
        return _markdown_table(header, lines, groups)

    xs = sorted(set(x for s in spec["data"] for x, _ in s["points"]))
    header = [_md(spec.get("xlabel") or "x")] + series_names
    lines = []
    for index in _pick(len(xs), rows):
        x = xs[index]
        cells = [", ".join(_cell(py) for px, py in s["points"] if px == x) for s in spec["data"]]
        lines.append([_cell(x)] + cells)
    return _markdown_table(header, lines, len(xs))


def value_table(spec, rows=7):
    """A small markdown table of the chart's values. `spec` must come from parse_spec."""
    if spec["type"] == "function":
        return _function_table(spec, rows)
    return _data_table(spec, rows)


# =============================================================================
# 8. Writing a chart into the learner's folder
# =============================================================================

def make(home, spec_obj, name=None, store=None):
    """Validate `spec_obj`, write charts/<slug>.svg in the learner home, and
    return {"path", "table", "dirty"} (plus "warnings" when parts of the spec
    were dropped or defaulted). `store` is only passed by tests."""
    spec, notes = _parse(spec_obj)
    if spec is None:
        raise EttaError("E_BAD_CHART", "The chart spec cannot be drawn: " + "; ".join(notes) + ".", FIX)
    if store is None:
        from . import store   # imported late: charts can be rendered without a learner folder
    wanted = name if isinstance(name, str) and name.strip() else spec.get("title", "")
    if wanted.lower().endswith(".svg"):
        wanted = wanted[:-4]
    slug = store.slug(wanted) if wanted.strip() else ""
    relpath = "charts/%s.svg" % (slug or "chart")
    written = store.write_text(home, relpath, render_svg(spec))
    result = {"path": written, "table": value_table(spec), "dirty": [written]}
    if notes:
        result["warnings"] = notes
    return result
