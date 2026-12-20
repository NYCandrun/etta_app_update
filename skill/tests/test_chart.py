"""Tests for ettalib.chart - chart specs, the SVG renderer, value tables and make().

The cases marked "app" are carried over from src/lib/chartSpec.test.ts and
src/components/Chart.test.tsx.
"""

import json
import math
import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

SCRIPTS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "etta-tutor", "scripts")
sys.path.insert(0, os.path.normpath(SCRIPTS))

from ettalib import chart  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

SVG_NS = "{http://www.w3.org/2000/svg}"
TOP = chart.MARGIN_TOP
BOTTOM = chart.MARGIN_TOP + chart.PLOT_H


def render(raw):
    """Validate and render a raw spec; returns (svg text, parsed XML root)."""
    spec = chart.parse_spec(raw)
    assert spec is not None, "test spec failed to validate"
    svg = chart.render_svg(spec)
    return svg, ET.fromstring(svg)


def tags(root, name):
    return [el for el in root.iter() if el.tag == SVG_NS + name]


def texts(root):
    return [el.text for el in tags(root, "text")]


def path_steps(d):
    """[(command, x, y), ...] for a path made of M and L steps."""
    return [(c, float(x), float(y)) for c, x, y in re.findall(r"([ML])(-?[\d.]+) (-?[\d.]+)", d)]


def curve_paths(root):
    return [el for el in tags(root, "path") if el.get("fill") == "none" and el.get("stroke-linecap") == "round"]


# =============================================================================
# parse_spec
# =============================================================================

class ParseFunctionSpecTests(unittest.TestCase):
    """app: parseChartSpec - function plots"""

    def test_normalises_a_valid_spec_and_compiles_each_expr(self):
        spec = chart.parse_spec({
            "title": "Parabola", "xlabel": "x", "ylabel": "y", "domain": [-4, 4],
            "funcs": [{"expr": "x^2", "label": "parent"}, {"expr": "(x-2)^2+1", "label": "shift"}],
        })
        self.assertEqual(spec["type"], "function")
        self.assertEqual(spec["domain"], [-4, 4])
        self.assertEqual(len(spec["funcs"]), 2)
        self.assertEqual(spec["funcs"][0]["fn"](3), 9)
        self.assertEqual(spec["funcs"][1]["fn"](2), 1)
        self.assertEqual((spec["title"], spec["xlabel"], spec["ylabel"]), ("Parabola", "x", "y"))
        self.assertEqual(spec["funcs"][0]["label"], "parent")

    def test_domain_defaults_when_missing_or_invalid(self):
        self.assertEqual(chart.parse_spec({"funcs": [{"expr": "x"}]})["domain"], [-10, 10])
        for bad in ([5, 5], [3, 1], [0], [0, 1, 2], "0,1", [0, None], [0, "1"], [False, True], [0, math.inf]):
            with self.subTest(domain=bad):
                self.assertEqual(chart.parse_spec({"domain": bad, "funcs": [{"expr": "x"}]})["domain"], [-10, 10])

    def test_range_kept_only_when_valid(self):
        self.assertEqual(chart.parse_spec({"range": [0, 5], "funcs": [{"expr": "x"}]})["range"], [0, 5])
        self.assertNotIn("range", chart.parse_spec({"range": [5, 0], "funcs": [{"expr": "x"}]}))
        self.assertNotIn("range", chart.parse_spec({"funcs": [{"expr": "x"}]}))

    def test_drops_funcs_that_fail_to_compile_and_keeps_the_rest(self):
        spec = chart.parse_spec({"funcs": [{"expr": "xy"}, {"expr": "x^2"}, "x", {"label": "no expr"}, {"expr": 5}]})
        self.assertEqual(len(spec["funcs"]), 1)
        self.assertEqual(spec["funcs"][0]["fn"](2), 4)

    def test_none_when_all_funcs_fail(self):
        self.assertIsNone(chart.parse_spec({"funcs": [{"expr": "xy"}, {"expr": "foo(x)"}]}))

    def test_none_for_empty_or_non_list_funcs(self):
        for bad in ([], None, "x^2", {"expr": "x"}):
            self.assertIsNone(chart.parse_spec({"funcs": bad}))

    def test_non_text_labels_are_left_out(self):
        spec = chart.parse_spec({"title": 7, "xlabel": None, "funcs": [{"expr": "x", "label": 3}]})
        self.assertNotIn("title", spec)
        self.assertNotIn("xlabel", spec)
        self.assertNotIn("label", spec["funcs"][0])

    def test_funcs_wins_over_data(self):
        spec = chart.parse_spec({"funcs": [{"expr": "x"}], "kind": "bar", "data": [{"points": [[0, 1]]}]})
        self.assertEqual(spec["type"], "function")
        self.assertIsNone(chart.parse_spec({"funcs": None, "kind": "bar", "data": [{"points": [[0, 1]]}]}))


class ParseDataSpecTests(unittest.TestCase):
    """app: parseChartSpec - data charts"""

    def test_normalises_each_kind(self):
        for kind in ("line", "scatter", "bar"):
            spec = chart.parse_spec({"kind": kind, "data": [{"label": "s1", "points": [[0, 0], [1, 2], [2, 4]]}]})
            self.assertEqual(spec["type"], "data")
            self.assertEqual(spec["kind"], kind)
            self.assertEqual(spec["data"][0]["points"], [[0, 0], [1, 2], [2, 4]])
            self.assertEqual(spec["data"][0]["label"], "s1")

    def test_skips_malformed_and_non_finite_points(self):
        points = [[0, 0], [1, None], [2, "x"], [3, 9], ["a", 1], [4], [5, math.nan], [6, math.inf], [True, 1], 7]
        spec = chart.parse_spec({"kind": "scatter", "data": [{"points": points}]})
        self.assertEqual(spec["data"][0]["points"], [[0, 0], [3, 9]])

    def test_none_for_bad_or_missing_kind(self):
        self.assertIsNone(chart.parse_spec({"kind": "pie", "data": [{"points": [[0, 0]]}]}))
        self.assertIsNone(chart.parse_spec({"data": [{"points": [[0, 0]]}]}))
        self.assertIsNone(chart.parse_spec({"kind": ["bar"], "data": [{"points": [[0, 0]]}]}))

    def test_none_when_no_series_has_a_finite_point(self):
        self.assertIsNone(chart.parse_spec({"kind": "line", "data": [{"points": [[None, 1]]}, {"points": []}]}))
        self.assertIsNone(chart.parse_spec({"kind": "line", "data": []}))
        self.assertIsNone(chart.parse_spec({"kind": "line", "data": "points"}))

    def test_drops_empty_series_and_keeps_the_rest(self):
        spec = chart.parse_spec({"kind": "line", "data": [{"points": []}, "junk", {"points": [[1, 1]]}]})
        self.assertEqual(len(spec["data"]), 1)

    def test_keeps_text_categories(self):
        spec = chart.parse_spec({"kind": "bar", "categories": ["A", 2, "B"], "data": [{"points": [[0, 3], [1, 5]]}]})
        self.assertEqual(spec["categories"], ["A", "B"])
        spec = chart.parse_spec({"kind": "bar", "categories": [1, 2], "data": [{"points": [[0, 3]]}]})
        self.assertNotIn("categories", spec)


class ParseTotalityTests(unittest.TestCase):
    """app: parseChartSpec - totality and hostile input"""

    def test_truncated_json_text_is_none(self):
        full = '{"funcs":[{"expr":"x^2","label":"p"}]}'
        for cut in range(len(full)):
            self.assertIsNone(chart.parse_spec(full[:cut]))
        self.assertIsNotNone(chart.parse_spec(full))

    def test_body_over_the_byte_cap_is_none(self):
        self.assertEqual(chart.BODY_MAX_BYTES, 8192)
        pad = "a" * chart.BODY_MAX_BYTES
        self.assertIsNone(chart.parse_spec('{"funcs":[{"expr":"x"}],"pad":"%s"}' % pad))
        self.assertIsNone(chart.parse_spec({"funcs": [{"expr": "x"}], "pad": pad}))
        points = [[i, i] for i in range(3000)]
        self.assertIsNone(chart.parse_spec({"kind": "line", "data": [{"points": points}]}))

    def test_cap_counts_utf8_bytes_not_characters(self):
        cjk = "\u4e00" * (chart.BODY_MAX_BYTES - 200)   # 3 bytes each
        body = '{"funcs":[{"expr":"x"}],"pad":"%s"}' % cjk
        self.assertLess(len(body), chart.BODY_MAX_BYTES)
        self.assertIsNone(chart.parse_spec(body))

    def test_non_objects_and_missing_discriminator(self):
        for bad in ("{}", "[]", "42", '"hi"', "null", {}, [], 42, None, 1.5, True, {"title": "nothing to draw"}):
            with self.subTest(bad=bad):
                self.assertIsNone(chart.parse_spec(bad))

    def test_deeply_nested_and_unserialisable_input_is_none(self):
        self.assertIsNone(chart.parse_spec("[" * 5000))
        self.assertIsNone(chart.parse_spec({"funcs": [{"expr": "x"}], "extra": object()}))

    def test_unknown_keys_are_not_carried_over(self):
        spec = chart.parse_spec('{"funcs":[{"expr":"x"}],"__proto__":{"polluted":"yes"},"color":"red"}')
        self.assertEqual(sorted(spec), ["domain", "funcs", "type"])


# =============================================================================
# number helpers (expected values produced by running the app's own functions)
# =============================================================================

class NumberFormatTests(unittest.TestCase):
    def test_fmt_matches_the_app(self):
        cases = [(0, None, "0"), (-0.0, None, "0"), (0.125, None, "0.13"), (-0.125, None, "-0.13"),
                 (0.005, None, "0.01"), (2.5, None, "2.5"), (1.005, None, "1"), (12.345, None, "12.35"),
                 (99999.995, None, "99999.99"), (100000, None, "1.0e+5"), (125000, None, "1.3e+5"),
                 (-125000, None, "-1.3e+5"), (123456789, None, "1.2e+8"), (0.0001, None, "0"),
                 (0.00009995, None, "1.0e-4"), (1e-7, None, "1.0e-7"), (-0.004, None, "0"),
                 (0.005, 0.005, "0.005"), (0.015, 0.005, "0.015"), (0.025, 0.005, "0.025"),
                 (-0.001, 0.001, "-0.001"), (2.5, 1, "3"), (-2.5, 1, "-3"), (1.5, 0.5, "1.5"),
                 (0.0001, 1e-7, "0.0001"), (1250000, 50, "1.3e+6"), (math.inf, None, ""), (math.nan, None, "")]
        for value, step, expected in cases:
            with self.subTest(value=value, step=step):
                self.assertEqual(chart._fmt(value, step), expected)

    def test_ticks_are_round_numbers(self):
        self.assertEqual(chart._ticks(-10, 10), ([-10, -5, 0, 5, 10], 5))
        self.assertEqual(chart._ticks(-4, 4), ([-4, -2, 0, 2, 4], 2))
        values, step = chart._ticks(0, 2 * math.pi)
        self.assertEqual((values, step), ([0, 1, 2, 3, 4, 5, 6], 1))
        values, step = chart._ticks(0.002, 0.03)
        self.assertAlmostEqual(step, 0.005)
        self.assertEqual([chart._fmt(v, step) for v in values], ["0.005", "0.01", "0.015", "0.02", "0.025", "0.03"])

    def test_ticks_on_an_empty_or_absurd_axis_do_not_fail(self):
        self.assertEqual(chart._ticks(5, 5), ([5], 0.0))
        self.assertEqual(chart._ticks(1, 0), ([1], 0.0))
        self.assertEqual(len(chart._ticks(-1e308, 1e308)[0]), 1)

    def test_expand_gives_a_flat_axis_room(self):
        self.assertEqual(chart._expand(1, 3), (1, 3))
        self.assertEqual(chart._expand(0, 0), (-1, 1))
        self.assertEqual(chart._expand(5, 5), (0, 10))
        self.assertEqual(chart._expand(-3, -3), (-6, 0))


# =============================================================================
# render_svg
# =============================================================================

ALL_KINDS = {
    "function": {"title": "Two curves", "xlabel": "x", "ylabel": "y", "domain": [-4, 4],
                 "funcs": [{"expr": "x^2", "label": "parent"}, {"expr": "(x-2)^2+1", "label": "shift"}]},
    "line": {"kind": "line", "xlabel": "t (s)", "ylabel": "v (m/s)",
             "data": [{"label": "A", "points": [[0, 0], [1, 2], [2, 4]]}, {"label": "B", "points": [[0, 5], [2, 1]]}]},
    "scatter": {"kind": "scatter", "data": [{"label": "A", "points": [[0, 0], [1, 1]]},
                                            {"label": "B", "points": [[0, 1], [1, 0]]}]},
    "bar": {"kind": "bar", "categories": ["A", "B"], "data": [{"label": "s1", "points": [[0, 3], [1, 5]]},
                                                               {"label": "s2", "points": [[0, 2], [1, 4]]}]},
}


class SvgDocumentTests(unittest.TestCase):
    def test_is_valid_xml_with_the_app_canvas(self):
        for name, raw in ALL_KINDS.items():
            with self.subTest(kind=name):
                svg, root = render(raw)
                self.assertEqual(root.tag, SVG_NS + "svg")
                self.assertEqual(root.get("viewBox"), "0 0 640 400")
                self.assertEqual(root.get("role"), "img")
                self.assertNotIn("nan", svg)
                self.assertNotIn("inf", svg)

    def test_title_and_desc_come_first_and_are_wired_up(self):
        for name, raw in ALL_KINDS.items():
            with self.subTest(kind=name):
                _, root = render(raw)
                children = list(root)
                self.assertEqual([children[0].tag, children[1].tag], [SVG_NS + "title", SVG_NS + "desc"])
                self.assertTrue(children[0].text and children[1].text)
                self.assertEqual(root.get("aria-labelledby").split(), [children[0].get("id"), children[1].get("id")])

    def test_is_static_and_self_contained(self):
        allowed = {"svg", "title", "desc", "rect", "text", "line", "path", "g", "defs", "clipPath", "pattern",
                   "circle", "polygon"}
        for name, raw in ALL_KINDS.items():
            with self.subTest(kind=name):
                svg, root = render(raw)
                for el in root.iter():
                    self.assertIn(el.tag.replace(SVG_NS, ""), allowed)
                    for key, value in el.attrib.items():
                        self.assertFalse(key.lower().startswith("on"), key)
                        self.assertNotIn("href", key.lower())
                        self.assertNotIn("javascript:", value.lower())
                        if "url(" in value:   # only references to this file's own patterns / clip path
                            self.assertRegex(value, r"^url\(#[a-z0-9-]+\)$")
                lowered = svg.lower()
                for banned in ("<script", "<style", "@import", "<image", "<use", "<foreignobject", "<a ", "<!doctype",
                               "<!entity", "<?xml-stylesheet"):
                    self.assertNotIn(banned, lowered)
                # The only web address is the SVG namespace declaration itself.
                self.assertEqual(re.findall(r"https?://[^\"' ]+", svg), ["http://www.w3.org/2000/svg"])

    def test_every_local_reference_resolves(self):
        for name, raw in ALL_KINDS.items():
            _, root = render(raw)
            ids = {el.get("id") for el in root.iter() if el.get("id")}
            for el in root.iter():
                for value in el.attrib.values():
                    for ref in re.findall(r"url\(#([^)]+)\)", value):
                        self.assertIn(ref, ids, name)

    def test_draws_its_own_background_before_anything_else(self):
        for name, raw in ALL_KINDS.items():
            with self.subTest(kind=name):
                _, root = render(raw)
                first_drawn = list(root)[2]
                self.assertEqual(first_drawn.tag, SVG_NS + "rect")
                self.assertEqual((first_drawn.get("width"), first_drawn.get("height")), ("640", "400"))
                self.assertEqual(first_drawn.get("fill"), chart.SURFACE)
                self.assertIsNone(first_drawn.get("x"))

    def test_text_is_dark_on_the_light_background(self):
        _, root = render(ALL_KINDS["function"])
        self.assertEqual({el.get("fill") for el in tags(root, "text")}, {chart.INK, chart.INK_MUTED})

    def test_axis_labels_tick_labels_and_title_are_drawn(self):
        _, root = render(ALL_KINDS["function"])
        seen = texts(root)
        for expected in ("Two curves", "x", "y", "-4", "-2", "0", "2", "4"):
            self.assertIn(expected, seen)
        _, root = render(ALL_KINDS["line"])
        self.assertIn("t (s)", texts(root))
        self.assertIn("v (m/s)", texts(root))

    def test_default_headings(self):
        _, root = render({"funcs": [{"expr": "x"}]})
        self.assertEqual(tags(root, "title")[0].text, "Function graph")
        _, root = render({"kind": "bar", "data": [{"points": [[0, 1]]}]})
        self.assertEqual(tags(root, "title")[0].text, "Chart")


class EscapingTests(unittest.TestCase):
    NASTY = 'A <script>alert(1)</script> & "B" </svg> ]]> \'q\''

    def test_spec_text_cannot_add_markup(self):
        specs = [
            {"title": self.NASTY, "xlabel": self.NASTY, "ylabel": self.NASTY,
             "funcs": [{"expr": "x", "label": self.NASTY}, {"expr": "-x", "label": "<b>&amp;</b>"}]},
            {"kind": "bar", "title": self.NASTY, "categories": ["<i>", "&"],
             "data": [{"label": self.NASTY, "points": [[0, 1], [1, 2]]}, {"label": "&", "points": [[0, 2]]}]},
        ]
        for raw in specs:
            svg, root = render(raw)
            self.assertNotIn("<script", svg)
            self.assertEqual(tags(root, "script"), [])
            self.assertEqual(tags(root, "title")[0].text, self.NASTY)
            self.assertIn(self.NASTY, tags(root, "desc")[0].text)
            self.assertIn(self.NASTY, texts(root))          # shown literally, as the title
        self.assertIn("A &lt;script&gt;alert(1)&lt;/script&gt; &amp; ", svg)

    def test_characters_xml_cannot_hold_are_removed(self):
        title = "bad\x00\x08\x0b\x1f\ud800chars\ufffe"
        svg, root = render({"title": title, "funcs": [{"expr": "x", "label": "a\x01b"}]})
        self.assertEqual(tags(root, "title")[0].text, "badchars")
        svg.encode("utf-8")   # no lone surrogate left behind

    def test_long_text_is_cut_not_spilled(self):
        _, root = render({"title": "T" * 500, "xlabel": "X" * 500, "funcs": [{"expr": "x", "label": "L" * 500},
                                                                           {"expr": "2x", "label": "ok"}]})
        for text in texts(root):
            self.assertLess(len(text), 120)
        self.assertTrue(any(text.endswith("\u2026") for text in texts(root)))


class DescriptionTests(unittest.TestCase):
    def test_function_desc_is_derived_never_the_raw_expression(self):
        """app: labels the svg with a title/desc whose text is DERIVED"""
        _, root = render({"domain": [-4, 4], "xlabel": "x", "ylabel": "y",
                          "funcs": [{"expr": "x^2", "label": "parent"}, {"expr": "(x-2)^2+1", "label": "shift"}]})
        desc = tags(root, "desc")[0].text
        for expected in ("2 functions", "parent", "shift", "[-4, 4]", "Axes: x is x, y is y."):
            self.assertIn(expected, desc)
        self.assertNotIn("x^2", desc)
        self.assertNotIn("(x-2)^2+1", desc)

    def test_function_desc_for_one_unlabelled_curve(self):
        _, root = render({"domain": [0, 1], "range": [0, 2], "funcs": [{"expr": "x"}]})
        self.assertEqual(tags(root, "desc")[0].text,
                         "Graph of 1 function over x in [0, 1], y in [0, 2]. Curves: curve 1.")

    def test_data_desc_names_kind_axes_and_series(self):
        """app: data-chart desc summarizes kind and series count"""
        _, root = render({"kind": "scatter", "xlabel": "Temperature (K)", "ylabel": "Luminosity",
                          "data": [{"label": "main sequence", "points": [[0, 0], [1, 1]]}, {"points": [[2, 2]]}]})
        self.assertEqual(tags(root, "desc")[0].text,
                         "Scatter chart. X: Temperature (K), Y: Luminosity. "
                         "Series: main sequence (2 points), series 2 (1 points).")


class FunctionPlotTests(unittest.TestCase):
    def test_straight_line_lands_on_the_frame_corners(self):
        _, root = render({"domain": [0, 1], "range": [0, 1], "funcs": [{"expr": "x"}]})
        steps = path_steps(curve_paths(root)[0].get("d"))
        self.assertEqual(len(steps), chart.SAMPLES + 1)
        self.assertEqual(steps[0], ("M", 56.0, 356.0))
        self.assertEqual(steps[-1], ("L", 620.0, 28.0))
        self.assertEqual([c for c, _, _ in steps].count("M"), 1)

    def test_reciprocal_breaks_into_two_branches(self):
        """app: breaks 1/x into multiple subpaths (no false vertical asymptote)"""
        _, root = render({"domain": [-5, 5], "funcs": [{"expr": "1/x"}]})
        steps = path_steps(curve_paths(root)[0].get("d"))
        self.assertEqual([c for c, _, _ in steps].count("M"), 2)
        self.assert_no_stroke_across_the_window(steps)

    def assert_no_stroke_across_the_window(self, steps):
        for (_, _, y0), (command, x1, y1) in zip(steps, steps[1:]):
            if command == "L":
                self.assertFalse(min(y0, y1) <= TOP and max(y0, y1) >= BOTTOM,
                                 "a stroke runs from top to bottom of the plot near x=%s" % x1)

    def test_tan_poles_between_samples_are_breaks_not_vertical_strokes(self):
        # The app's renderer joins these (it only breaks at non-finite or far-off samples).
        for domain, branches in (([-10, 10], 7), ([-6.3, 6.3], 5), ([0, 2 * math.pi], 3)):
            with self.subTest(domain=domain):
                _, root = render({"domain": domain, "funcs": [{"expr": "tan(x)"}]})
                steps = path_steps(curve_paths(root)[0].get("d"))
                self.assertGreaterEqual([c for c, _, _ in steps].count("M"), branches)
                self.assert_no_stroke_across_the_window(steps)

    def test_branches_run_off_the_frame_at_a_pole(self):
        _, root = render({"domain": [-6.3, 6.3], "funcs": [{"expr": "tan(x)"}]})
        steps = path_steps(curve_paths(root)[0].get("d"))
        ends = [steps[i - 1] for i in range(1, len(steps)) if steps[i][0] == "M"]   # last point of each branch
        self.assertTrue(ends)
        for _, _, y in ends:
            self.assertTrue(y <= TOP or y >= BOTTOM, "a branch stops in mid-air at y=%s" % y)

    def test_other_poles_and_jumps(self):
        for expr in ("1/(x-1.01)", "1/(x^2-2)", "1/sin(x)", "ln(abs(x))", "1/(x-0.5)^2"):
            with self.subTest(expr=expr):
                _, root = render({"domain": [-4, 4], "funcs": [{"expr": expr}]})
                self.assert_no_stroke_across_the_window(path_steps(curve_paths(root)[0].get("d")))

    def test_steep_but_continuous_curve_is_not_broken(self):
        _, root = render({"domain": [-4, 4], "range": [-2, 2], "funcs": [{"expr": "x^3"}]})
        steps = path_steps(curve_paths(root)[0].get("d"))
        visible = [s for s in steps if TOP <= s[2] <= BOTTOM]
        self.assertTrue(all(command == "L" for command, _, _ in visible[1:]))

    def test_samples_outside_the_domain_are_skipped(self):
        for expr in ("sqrt(x)", "ln(x)", "x^0.5"):
            with self.subTest(expr=expr):
                svg, root = render({"domain": [-4, 4], "funcs": [{"expr": expr}]})
                steps = path_steps(curve_paths(root)[0].get("d"))
                zero_x = 56 + chart.PLOT_W / 2
                self.assertTrue(steps)
                self.assertTrue(all(x >= zero_x - 0.01 for _, x, _ in steps))
                self.assertLessEqual(len(steps), chart.SAMPLES / 2 + 12)
                self.assertNotIn("nan", svg)

    def test_gap_in_the_middle_of_a_domain(self):
        _, root = render({"domain": [-2, 2], "funcs": [{"expr": "sqrt(x^2-1)"}]})
        steps = path_steps(curve_paths(root)[0].get("d"))
        self.assertEqual([c for c, _, _ in steps].count("M"), 2)

    def test_function_defined_nowhere_still_renders(self):
        svg, root = render({"funcs": [{"expr": "sqrt(-1-x^2)"}]})
        self.assertIsNone(curve_paths(root)[0].get("d"))
        self.assertNotIn("nan", svg)

    def test_auto_range_ignores_the_extreme_tails(self):
        spec = chart.parse_spec({"domain": [-5, 5], "funcs": [{"expr": "1/x"}]})
        low, high = chart._auto_y_range(spec["funcs"], spec["domain"])
        self.assertLess(high, 20)
        self.assertGreater(low, -20)
        self.assertEqual(chart._auto_y_range(chart.parse_spec({"funcs": [{"expr": "ln(-1)"}]})["funcs"], [-1, 1]),
                         (-1, 1))
        low, high = chart._auto_y_range(chart.parse_spec({"funcs": [{"expr": "3"}]})["funcs"], [-1, 1])
        self.assertAlmostEqual(low, -0.3)
        self.assertAlmostEqual(high, 6.3)

    def test_curves_are_clipped_to_the_frame(self):
        _, root = render({"domain": [-4, 4], "range": [-2, 2], "funcs": [{"expr": "x^3"}]})
        group = [g for g in tags(root, "g") if g.get("clip-path")][0]
        self.assertEqual(group.get("clip-path"), "url(#plot-area)")
        clip_rect = tags(root, "clipPath")[0][0]
        self.assertEqual((clip_rect.get("x"), clip_rect.get("y"), clip_rect.get("width"), clip_rect.get("height")),
                         ("56", "28", "564", "328"))

    def test_absurd_domain_does_not_raise(self):
        svg, _ = render({"domain": [-1e308, 1e308], "funcs": [{"expr": "x"}, {"expr": "exp(x)"}]})
        self.assertIn("<svg", svg)


class LegendAndSeriesTests(unittest.TestCase):
    def test_one_legend_entry_per_series(self):
        """app: renders one legend entry per series"""
        _, root = render({"funcs": [{"expr": "x", "label": "a"}, {"expr": "x^2", "label": "b"}]})
        self.assertIn("a", texts(root))
        self.assertIn("b", texts(root))
        _, root = render({"funcs": [{"expr": "x"}, {"expr": "x^2", "label": "b"}]})
        self.assertIn("f1(x)", texts(root))

    def test_no_legend_for_a_single_unlabelled_series(self):
        _, root = render({"funcs": [{"expr": "x"}]})
        self.assertNotIn("f1(x)", texts(root))
        _, root = render({"kind": "line", "data": [{"points": [[0, 0], [1, 1]]}]})
        self.assertNotIn("series 1", texts(root))

    def test_a_single_labelled_series_still_shows_its_label(self):
        _, root = render({"funcs": [{"expr": "x", "label": "identity"}]})
        self.assertIn("identity", texts(root))

    def test_legend_sits_beside_the_plot_not_on_it(self):
        _, root = render(ALL_KINDS["function"])
        frame = [r for r in tags(root, "rect") if r.get("fill") == "none"][0]
        frame_right = float(frame.get("x")) + float(frame.get("width"))
        legend_text = [el for el in tags(root, "text") if el.text in ("parent", "shift")]
        self.assertEqual(len(legend_text), 2)
        for el in legend_text:
            self.assertGreater(float(el.get("x")), frame_right)
        self.assertLess(frame_right, 620)
        for _, x, _ in path_steps(curve_paths(root)[0].get("d")):
            self.assertLessEqual(x, frame_right + 0.01)

    def test_colour_and_dash_pairs_are_unique_across_20_series(self):
        """app: color+dash pairs are unique across 20 series (co-prime cycles)"""
        funcs = [{"expr": "x+%d" % i, "label": "s%d" % i} for i in range(20)]
        _, root = render({"domain": [-2, 2], "funcs": funcs})
        pairs = [(p.get("stroke"), p.get("stroke-dasharray")) for p in curve_paths(root)]
        self.assertEqual(len(pairs), 20)
        self.assertEqual(len(set(pairs)), 20)
        # Told apart without colour too: the first four differ by dash alone.
        self.assertEqual(len({dash for _, dash in pairs[:4]}), 4)
        # The legend samples repeat the same pairs, in order.
        samples = [(l.get("stroke"), l.get("stroke-dasharray")) for l in tags(root, "line") if l.get("stroke-linecap")]
        self.assertEqual(samples, pairs[:chart.LEGEND_MAX_ROWS])
        self.assertIn("+ 2 more", texts(root))

    def test_scatter_uses_a_marker_shape_per_series(self):
        """app: scatter uses per-series SHAPES, not color alone"""
        series = [{"label": "s%d" % i, "points": [[i, i], [i + 1, i]]} for i in range(5)]
        _, root = render({"kind": "scatter", "data": series})
        self.assertEqual(len(tags(root, "circle")), 2 + 1)                       # two marks + legend sample
        self.assertEqual(len([r for r in tags(root, "rect") if r.get("x") and r.get("fill") != "none"]), 3)
        self.assertEqual(len(tags(root, "polygon")), 3 + 3)                      # triangle and diamond
        self.assertEqual(len([p for p in tags(root, "path") if " H" in p.get("d")]), 3)   # cross

    def test_scatter_marks_are_big_enough_to_see(self):
        """app: scatter renders circle marks"""
        _, root = render({"kind": "scatter", "data": [{"points": [[0, 0], [1, 1], [2, 4]]}]})
        circles = tags(root, "circle")
        self.assertEqual(len(circles), 3)
        self.assertTrue(all(float(c.get("r")) >= 4 for c in circles))

    def test_line_chart_draws_one_path_per_series_with_dashes(self):
        _, root = render(ALL_KINDS["line"])
        paths = curve_paths(root)
        self.assertEqual(len(paths), 2)
        self.assertIsNone(paths[0].get("stroke-dasharray"))
        self.assertEqual(paths[1].get("stroke-dasharray"), "6 4")
        self.assertEqual(len(path_steps(paths[0].get("d"))), 3)


class BarChartTests(unittest.TestCase):
    def test_bars_carry_a_hatch_pattern_per_series(self):
        """app: bars carry a per-series hatch pattern (color-independent channel)"""
        _, root = render(ALL_KINDS["bar"])
        patterns = tags(root, "pattern")
        self.assertEqual([p.get("id") for p in patterns], ["hatch-0", "hatch-1"])
        self.assertEqual(len({p.get("patternTransform") for p in patterns}), 2)
        fills = [r.get("fill") for r in tags(root, "rect") if (r.get("fill") or "").startswith("url(#")]
        self.assertEqual(len(fills), 4 + 2)     # 2 series x 2 groups, plus two legend samples
        self.assertEqual(set(fills), {"url(#hatch-0)", "url(#hatch-1)"})

    def test_category_labels_replace_the_number_axis(self):
        """app: bar chart suppresses the decimal x-axis and keeps category labels"""
        _, root = render({"kind": "bar", "categories": ["A", "B", "C"],
                          "data": [{"points": [[0, 3], [1, 5], [2, 2]]}]})
        seen = texts(root)
        for bogus in ("0.2", "0.4", "0.6", "0.8"):
            self.assertNotIn(bogus, seen)
        for category in ("A", "B", "C"):
            self.assertIn(category, seen)

    def test_x_values_label_the_bars_when_there_are_no_categories(self):
        _, root = render({"kind": "bar", "data": [{"points": [[2019, 3], [2020, 5]]}]})
        self.assertIn("2019", texts(root))
        self.assertIn("2020", texts(root))

    def test_bar_geometry(self):
        _, root = render({"kind": "bar", "data": [{"points": [[0, 3], [1, 5], [2, 2]]}]})
        bars = [r for r in tags(root, "rect") if (r.get("fill") or "").startswith("url(#")]
        self.assertEqual(len(bars), 3)
        group_w = chart.PLOT_W / 3
        self.assertAlmostEqual(float(bars[0].get("width")), group_w * 0.7, places=1)
        self.assertAlmostEqual(float(bars[0].get("x")), 56 + group_w * 0.15, places=1)
        for bar in bars:   # all stand on the zero baseline, which is the bottom of the frame
            self.assertAlmostEqual(float(bar.get("y")) + float(bar.get("height")), BOTTOM, places=1)
        heights = [float(b.get("height")) for b in bars]
        self.assertAlmostEqual(heights[0] / heights[1], 3 / 5, places=2)

    def test_negative_bars_hang_from_the_zero_line(self):
        for points in ([[0, -3], [1, 5]], [[0, -3], [1, -5]]):
            with self.subTest(points=points):
                _, root = render({"kind": "bar", "data": [{"points": points}]})
                bars = [r for r in tags(root, "rect") if (r.get("fill") or "").startswith("url(#")]
                tops = [float(b.get("y")) for b in bars]
                bottoms = [float(b.get("y")) + float(b.get("height")) for b in bars]
                self.assertTrue(all(float(b.get("height")) > 0 for b in bars))
                self.assertTrue(all(TOP <= t and b <= BOTTOM for t, b in zip(tops, bottoms)), (tops, bottoms))
                self.assertAlmostEqual(tops[0], bottoms[1] if points[1][1] > 0 else tops[1], places=1)


class TickLabelTests(unittest.TestCase):
    def test_small_steps_show_their_true_value(self):
        """app: labels sub-0.01 ticks at their true value"""
        _, root = render({"kind": "line", "data": [{"points": [[0, 0.002], [1, 0.015], [2, 0.03]]}]})
        for expected in ("0.005", "0.015", "0.025"):
            self.assertIn(expected, texts(root))

    def test_never_minus_zero(self):
        """app: never emits the literal '-0' for small negative ticks"""
        _, root = render({"kind": "line", "data": [{"points": [[0, -0.002], [1, 0], [2, 0.002]]}]})
        seen = texts(root)
        self.assertNotIn("-0", seen)
        self.assertIn("-0.001", seen)
        self.assertIn("0.001", seen)

    def test_single_point_chart_gets_a_usable_axis(self):
        svg, root = render({"kind": "scatter", "data": [{"points": [[3, 7]]}]})
        self.assertNotIn("nan", svg)
        self.assertGreater(len(texts(root)), 4)


# =============================================================================
# value_table
# =============================================================================

class ValueTableTests(unittest.TestCase):
    def test_function_table_uses_round_x_values(self):
        spec = chart.parse_spec({"domain": [-4, 4], "funcs": [{"expr": "x^2", "label": "parent"}, {"expr": "sqrt(x)"}]})
        self.assertEqual(chart.value_table(spec).split("\n"), [
            "| x | parent | `sqrt(x)` |",
            "| --- | --- | --- |",
            "| -4 | 16 | undefined |",
            "| -2 | 4 | undefined |",
            "| 0 | 0 | 0 |",
            "| 2 | 4 | 1.414 |",
            "| 4 | 16 | 2 |",
        ])

    def test_function_table_respects_the_row_limit(self):
        spec = chart.parse_spec({"funcs": [{"expr": "sin(x)"}]})
        for rows in (1, 2, 3, 5, 7, 12):
            body = chart.value_table(spec, rows=rows).split("\n")[2:]
            self.assertTrue(1 <= len(body) <= rows, (rows, len(body)))

    def test_asymptote_shows_as_undefined(self):
        spec = chart.parse_spec({"domain": [-2, 2], "funcs": [{"expr": "1/x"}]})
        self.assertIn("| 0 | undefined |", chart.value_table(spec))

    def test_line_table_merges_series_on_x(self):
        spec = chart.parse_spec(ALL_KINDS["line"])
        self.assertEqual(chart.value_table(spec).split("\n"), [
            "| t (s) | A | B |",
            "| --- | --- | --- |",
            "| 0 | 0 | 5 |",
            "| 1 | 2 |  |",
            "| 2 | 4 | 1 |",
        ])

    def test_bar_table_uses_categories(self):
        spec = chart.parse_spec(ALL_KINDS["bar"])
        self.assertEqual(chart.value_table(spec).split("\n"), [
            "| category | s1 | s2 |",
            "| --- | --- | --- |",
            "| A | 3 | 2 |",
            "| B | 5 | 4 |",
        ])

    def test_long_data_is_sampled_and_says_so(self):
        points = [[i, i * i] for i in range(30)]
        table = chart.value_table(chart.parse_spec({"kind": "scatter", "data": [{"points": points}]}))
        lines = table.split("\n")
        self.assertEqual(lines[2], "| 0 | 0 |")
        self.assertEqual(lines[8], "| 29 | 841 |")
        self.assertEqual(lines[-1], "(7 of 30 rows shown)")

    def test_labels_cannot_break_the_table(self):
        spec = chart.parse_spec({"xlabel": "a|b", "funcs": [{"expr": "x", "label": "one\n| two"}]})
        header = chart.value_table(spec).split("\n")[0]
        self.assertEqual(header, "| a\\|b | one \\| two |")

    def test_cells_are_short(self):
        self.assertEqual(chart._cell(1 / 3), "0.3333")
        self.assertEqual(chart._cell(12345.678), "12346")
        self.assertEqual(chart._cell(-0.00001), "-1e-05")
        self.assertEqual(chart._cell(-0.0), "0")
        self.assertEqual(chart._cell(math.nan), "undefined")
        self.assertEqual(chart._cell(None), "")


# =============================================================================
# make
# =============================================================================

class StubStore:
    """Stands in for ettalib.store: records what make() asks it to write."""

    def __init__(self):
        self.written = {}

    def slug(self, text):
        return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")

    def write_text(self, home, relpath, text):
        self.written[(home, relpath)] = text
        return relpath


class MakeTests(unittest.TestCase):
    SPEC = {"title": "Parabola & friends", "domain": [-2, 2], "funcs": [{"expr": "x^2", "label": "parent"}]}

    def test_writes_the_svg_and_returns_path_table_dirty(self):
        store = StubStore()
        result = chart.make("/home/etta", self.SPEC, store=store)
        self.assertEqual(result, {"path": "charts/parabola-friends.svg",
                                  "table": chart.value_table(chart.parse_spec(self.SPEC)),
                                  "dirty": ["charts/parabola-friends.svg"]})
        svg = store.written[("/home/etta", "charts/parabola-friends.svg")]
        self.assertEqual(ET.fromstring(svg).tag, SVG_NS + "svg")

    def test_name_overrides_the_title(self):
        store = StubStore()
        self.assertEqual(chart.make("h", self.SPEC, name="Alg 029 - 1.svg", store=store)["path"],
                         "charts/alg-029-1.svg")
        self.assertEqual(chart.make("h", self.SPEC, name="  ", store=store)["path"], "charts/parabola-friends.svg")

    def test_default_name(self):
        store = StubStore()
        self.assertEqual(chart.make("h", {"funcs": [{"expr": "x"}]}, store=store)["path"], "charts/chart.svg")
        self.assertEqual(chart.make("h", {"funcs": [{"expr": "x"}]}, name="???", store=store)["path"],
                         "charts/chart.svg")

    def test_accepts_json_text(self):
        store = StubStore()
        result = chart.make("h", json.dumps(self.SPEC), store=store)
        self.assertEqual(result["path"], "charts/parabola-friends.svg")

    def test_invalid_spec_raises_bad_chart_with_reason_and_fix(self):
        cases = [
            ({"funcs": [{"expr": "sec(x)"}, {"expr": "xy"}]}, "unknown function: sec"),
            ({"kind": "pie", "data": [{"points": [[0, 1]]}]}, '"kind" must be'),
            ({"kind": "line", "data": [{"points": [[None, 1]]}]}, "series 1 dropped"),
            ({"title": "nothing"}, '"funcs"'),
            ("{not json", "not valid JSON"),
            ([1, 2], "one JSON object"),
            ({"funcs": [{"expr": "x"}], "pad": "a" * 9000}, "larger than 8192 bytes"),
        ]
        for raw, reason in cases:
            with self.subTest(reason=reason):
                store = StubStore()
                with self.assertRaises(EttaError) as caught:
                    chart.make("h", raw, store=store)
                self.assertEqual(caught.exception.code, "E_BAD_CHART")
                self.assertIn(reason, caught.exception.message)
                self.assertIn('"funcs"', caught.exception.fix)
                self.assertEqual(store.written, {})

    def test_warnings_say_what_was_dropped_or_defaulted(self):
        store = StubStore()
        result = chart.make("h", {"domain": [3, 1], "range": "auto", "title": "$x^2$",
                                  "funcs": [{"expr": "x^2"}, {"expr": "2x + y"}]}, store=store)
        warnings = " | ".join(result["warnings"])
        self.assertIn("function 2 dropped: unknown name: y", warnings)
        self.assertIn('"domain" ignored', warnings)
        self.assertIn('"range" ignored', warnings)
        self.assertIn("LaTeX", warnings)
        result = chart.make("h", {"kind": "bar", "categories": ["A", 1],
                                  "data": [{"points": [[0, 1], [1, "x"]]}, {"points": []}]}, store=store)
        warnings = " | ".join(result["warnings"])
        self.assertIn("series 1: 1 point(s) skipped", warnings)
        self.assertIn("series 2 dropped", warnings)
        self.assertIn("categories", warnings)

    def test_no_warnings_key_for_a_clean_spec(self):
        self.assertNotIn("warnings", chart.make("h", self.SPEC, store=StubStore()))

    def test_with_the_real_store_module(self):
        try:
            from ettalib import store
        except ImportError:
            self.skipTest("store.py is not written yet")
        with tempfile.TemporaryDirectory() as home:
            result = chart.make(home, self.SPEC, name="demo")
            self.assertEqual(result["path"], "charts/demo.svg")
            self.assertEqual(result["dirty"], ["charts/demo.svg"])
            with open(os.path.join(home, "charts", "demo.svg"), encoding="utf-8") as handle:
                self.assertEqual(ET.fromstring(handle.read()).tag, SVG_NS + "svg")
            self.assertTrue(store.slug("Demo"))


if __name__ == "__main__":
    unittest.main()
