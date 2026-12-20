# Charts

Use a chart in a lesson or explanation when seeing the shape does work that words cannot: a function's behaviour, a transformation, a relationship in data. Not in quizzes. A chart should earn its place; most lessons need none.

## Making one

Write a spec file (JSON, one object), then:

```
ETTA chart --file <spec.json> --name <short-name>
```

The engine draws a self-contained SVG into the learner's `charts/` folder and returns its `path` and a small `table` of sample values. Tell the learner where the file is (or show it, if the host displays files), and include the table in your message, since images do not display everywhere. If the spec is invalid the error says what to fix.

## Two forms

**Function plot** (has `funcs`): the shape or transformation of one or more functions of `x`.

```json
{"title": "Shifting a parabola", "xlabel": "x", "ylabel": "y", "domain": [-6, 6],
 "funcs": [{"expr": "x^2", "label": "parent"}, {"expr": "(x-2)^2+1", "label": "shifted"}]}
```

**Data chart** (has `kind` and `data`): measured or discrete points.

```json
{"title": "Height against time", "xlabel": "t (s)", "ylabel": "h (m)", "kind": "line",
 "data": [{"label": "h(t)", "points": [[0, 0], [1, 4.9], [2, 9.8], [3, 14.7]]}]}
```

Rules:

- Function plot: `funcs` is a list of `{"expr", "label"}`. `domain` is `[xmin, xmax]` (default -10 to 10). `range` is `[ymin, ymax]`; leave it out to fit automatically, set it when an asymptote would otherwise flatten the interesting part.
- Data chart: `kind` is `line`, `scatter` or `bar`. `data` is a list of series, each `{"label", "points": [[x, y], ...]}`. A bar chart may add `"categories": ["Mon", "Tue", ...]` for the x labels.
- Optional everywhere: `title`, `xlabel`, `ylabel`. Do not specify colours or styles; series are distinguished automatically by colour and by dash or marker.
- Keep it small: a few series, a clear title, labelled axes with units for physics.

## Expression grammar

- The only variable is `x`.
- Operators `+ - * / ^`. `^` is a power and groups to the right; `-x^2` means `-(x^2)`.
- Functions: `sin cos tan asin acos atan sinh cosh tanh exp ln log10 log2 sqrt abs floor ceil round`.
- Constants: `pi`, `e`.
- Write natural log as `ln`. A bare `log` means base 10 here, so prefer `log10` or `log2` to be explicit.
- Write multiplication explicitly: `2*x`, `2*sin(x)`.

Where a function is undefined (square root of a negative, a vertical asymptote) the curve simply breaks there.
