# Charts

Use a chart in a lesson or explanation when seeing the shape does work that words cannot: a function's behavior, a transformation, a relationship in data. A chart should earn its place; most lessons need none. (Graphs inside quiz questions use the same spec in the question's `"chart"` field; see "Figures" in `quizzes.md`.)

## Making one

Write a spec file (JSON, one object) with the file-writing tool, then:

```
ETTA chart --file <spec.json> --name <short-name>
```

The engine draws a self-contained SVG into the learner's folder and returns `path` (`charts/<short-name>.svg`), a small `table` of sample values, and `warnings` when something was dropped, defaulted or simplified, or when the picture does not show what the spec asks for. Read the warnings: you never see the picture, and a dropped function or an empty plot means it is not what you meant. Tell the learner where the file is, or, if the host can display files, send `charts/<short-name>.svg` from their folder as it is (never read it back or copy it), and include the table in your message, since images do not display everywhere. The same name overwrites, so give each chart its own `--name`. Without one, the title names the file, or `chart-<8 hex>.svg` when there is no usable title. `E_BAD_CHART` (with a fix) only when nothing can be drawn.

## What it can draw, and what it cannot

The command draws functions of `x` and sets of points, joined or not, on two axes. That covers more than graphs of functions:

- **A path or an outline:** a `line` series is joined in the order its points are given, so a series that returns to its first point draws a closed shape (`[[0, 0], [4, 0], [4, 3], [0, 0]]` is a triangle), and one that does not draws a trajectory.
- **A curve that is not a function of x** (a circle, a parametric or polar curve, a level curve, a path in phase space): work out a few dozen points yourself and give them as a `line` series.
- **A diagram of measured or tabulated values** (pressure against volume, an H-R diagram, a Hubble diagram): `scatter` or `line` data. Both axes are linear and grow to the right and up, so plot the log10 of values that span several powers of ten and name it on the axis, and give an H-R diagram the color index (B − V) as its x: hot stars then stand on the left, as in books.
- **A number line:** a `scatter` chart with one labeled series for each point at y = 0 (`{"label": "-1/2", "points": [[-0.5, 0]]}`); say each position in words as well ("-1/2 is halfway between -1 and 0").

The two axes are scaled separately, so lengths and angles in a drawn shape are not true: a circle comes out as an oval and a right angle may not look like one. Say so when you show an outline, and never ask the learner to judge an angle or a length by eye.

It draws no arrows, no label on a point or a line (a series has its name in the legend, no more), no angle marks and nothing in three dimensions. So a force diagram, a field of arrows, a slope field, a circuit, a ray diagram, a tree diagram and a labeled triangle or angle are given **in words only**: a short list of the parts (each force with its direction and what exerts it; each ray, where it starts and where it goes; each side and angle with its label), which the learner draws on paper and describes or photographs back. Never a hand-aligned text picture, and never a drawing file you write yourself: one character or line out of place shows the wrong figure, and nothing checks it. How such a figure is quizzed: "Figures" in `quizzes.md`.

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

- Function plot: `funcs` is a list of `{"expr", "label"}`. `domain` is `[xmin, xmax]` (default -10 to 10). `range` is `[ymin, ymax]`; leave it out to fit automatically, set it when an asymptote or a steep wall would flatten the interesting part (a potential well).
- Data chart: `kind` is `line`, `scatter` or `bar`. `data` is a list of series, each `{"label", "points": [[x, y], ...]}`. A bar chart may add `"categories"` for the x labels; text or numbers (`[2019, 2020, 2021]`) both work. Bars are placed in the order given, not by x: give every series one point per bar in the same order (a series may leave out bars only at the end). Without `categories`, a series whose x differs from the bar's label is reported in a warning (in a quiz figure, an error), because its value would stand under the wrong label; fix the spec and draw again.
- Optional everywhere: `title`, `xlabel`, `ylabel`. Do not specify colors or styles; series are told apart by color and by dash or marker.
- Keep it small: a few series, a clear title, labeled axes with units for physics.
- Keep each curve inside its plot, and to a handful of waves across it. A function with nothing inside the chosen `domain` and `range` leaves the plot empty, and a line chart draws nothing for a series with a single point (use `scatter`): each is named in a warning (in a quiz figure, an error). A curve is drawn from 241 points, so with more than about fifty waves across the plot (a 440 Hz tone over a whole second) the picture shows a different, slower wave; a warning says so (in a quiz figure too). Narrow `domain` until a few waves fill the plot.
- Keep names short. A bar's name has only the width of its bars (about 14 characters with six bars) and a legend label about 25; longer ones are cut, and a title or axis label that does not fit is cut too. A warning names what was cut. When two bar names are cut to the same text, or no name fits at all (dozens of bars), the bars cannot be told apart: that warning is an error in a quiz figure. The legend lists the first 18 series only.
- Choose the unit so that the values along an axis differ early in their digits. A tick label shows at most four significant digits below 0.0001 and from 100,000 up (whole-number ticks under ten million are written in full), and at most six decimal places in between. So give wavelengths in nanometers, not as 6.5628e-7 m, and where the unit cannot do it (readings from 100000.2 to 100000.9), plot the difference from a base value and name that value in the axis label. An axis whose neighboring ticks would share a label is named in a warning (in a quiz figure too): change the spec and draw it again.
- Use only the keys above. An unknown key (a misspelled `xlabel`, a `color`) is named in a warning with the keys that are known, because it was ignored and the picture may not be what you meant; in a quiz figure it is an error.

## Labels are plain text

Titles, axis labels and series labels are drawn as plain text, not typeset, so write them that way: θ, x², m/s², v₀, "Cost ($)". If LaTeX slips in, the engine simplifies it (`$\theta$ (rad)` becomes θ (rad), `\frac{dv}{dt}` becomes dv/dt) and adds a warning; a plain `x^2` or `m s^-1` is shown as x² or m s⁻¹ without one. Expressions in `expr` are not labels: they use the grammar below.

## Expression grammar

- The only variable is `x`.
- Operators `+ - * / ^`. `^` is a power and groups to the right; `-x^2` means `-(x^2)`.
- Functions: `sin cos tan asin acos atan sinh cosh tanh exp ln log10 log2 sqrt abs floor ceil round`.
- Constants: `pi`, `e`.
- Write natural log as `ln`. A bare `log` means base 10 here, so prefer `log10` or `log2` to be explicit.
- Write multiplication explicitly: `2*x`, `2*sin(x)`.
- Brackets may nest deeply (up to 32 levels); expressions up to 256 characters.

Where a function is undefined (square root of a negative, a vertical asymptote) or jumps (`floor(x)`, `abs(x)/x`) the curve simply breaks there; no line joins the two sides. A hole, one missing point, gets an open circle when its x is a whole or half number; say in words where any other is. An interference or diffraction pattern is 0/0 at its brightest fringes: write `(x+1e-6)`, brackets included, for every `x` in it, and they keep their value (1e-12 in the table is then 0). The picture does not mark which end of a jump holds the value, so say that in words when it matters. A jump smaller than about a fiftieth of the plot's height is too small to show and stays joined.
