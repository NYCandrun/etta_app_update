"""Tests for ettalib.chart - chart specs, the SVG renderer, value tables and make().

The cases marked "app" are carried over from src/lib/chartSpec.test.ts and
src/components/Chart.test.tsx.
"""

import json
import math
import os
import random
import re
import sys
import tempfile
import unicodedata
import unittest
import xml.etree.ElementTree as ET

import _paths

sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import chart  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402
from test_surfaces_support import contrast  # noqa: E402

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


def branches_drawn(steps):
    """How many separate strokes a path draws. An "M" with no "L" to another place after it draws none."""
    return sum(1 for a, b in zip(steps, steps[1:]) if a[0] == "M" and b[0] == "L" and a[1:] != b[1:])


def curve_paths(root):
    return [el for el in tags(root, "path") if el.get("fill") == "none" and el.get("stroke-linecap") == "round"]


# =============================================================================
# parse_spec
# =============================================================================

class ParseFunctionSpecTests(unittest.TestCase):
    """app: parseChartSpec - function plots"""

    def test_normalizes_a_valid_spec_and_compiles_each_expr(self):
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

    def test_normalizes_each_kind(self):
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
        spec = chart.parse_spec({"kind": "bar", "categories": ["A", "B"], "data": [{"points": [[0, 3], [1, 5]]}]})
        self.assertEqual(spec["categories"], ["A", "B"])

    def test_numeric_categories_become_text_instead_of_vanishing(self):
        spec, problems, _ = chart.check({"kind": "bar", "categories": [2019, 2020.0, 2.5, -3, 1e20, "Q1"],
                                         "data": [{"points": [[0, 3]]}]})
        self.assertEqual(spec["categories"], ["2019", "2020", "2.5", "-3", "1e+20", "Q1"])
        self.assertEqual(problems, [])

    def test_other_categories_are_left_blank_in_place(self):
        # Blank, not removed: the names after it must still sit under the right bars.
        spec, problems, _ = chart.check({"kind": "bar", "categories": ["A", None, True, {"x": 1}, "E", 10 ** 400],
                                         "data": [{"points": [[0, 3]]}]})
        self.assertEqual(spec["categories"], ["A", "", "", "", "E", ""])
        self.assertEqual(problems, ["categories 2, 3, 4, 6 left blank (each must be text or a number)"])
        spec, problems, _ = chart.check({"kind": "bar", "categories": [None, " "], "data": [{"points": [[0, 3]]}]})
        self.assertNotIn("categories", spec)   # nothing to show: the x values label the bars instead
        self.assertEqual(problems, ["category 1 left blank (each must be text or a number)"])

    def test_numeric_categories_label_the_bars(self):
        _, root = render({"kind": "bar", "categories": [2019, 2020], "data": [{"points": [[0, 3], [1, 5]]}]})
        self.assertIn("2019", texts(root))
        self.assertIn("2020", texts(root))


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

    def test_deeply_nested_and_unserializable_input_is_none(self):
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
        # Except the last number case: with a tick step finer than the one decimal the app
        # shows in exponent form, the engine writes the tick out (the app gave "1.3e+6" for
        # 1250000 and for its neighbors 1250050 and 1249950 alike).
        cases = [(0, None, "0"), (-0.0, None, "0"), (0.125, None, "0.13"), (-0.125, None, "-0.13"),
                 (0.005, None, "0.01"), (2.5, None, "2.5"), (1.005, None, "1"), (12.345, None, "12.35"),
                 (99999.995, None, "99999.99"), (100000, None, "1.0e+5"), (125000, None, "1.3e+5"),
                 (-125000, None, "-1.3e+5"), (123456789, None, "1.2e+8"), (0.0001, None, "0"),
                 (0.00009995, None, "1.0e-4"), (1e-7, None, "1.0e-7"), (-0.004, None, "0"),
                 (0.005, 0.005, "0.005"), (0.015, 0.005, "0.015"), (0.025, 0.005, "0.025"),
                 (-0.001, 0.001, "-0.001"), (2.5, 1, "3"), (-2.5, 1, "-3"), (1.5, 0.5, "1.5"),
                 (0.0001, 1e-7, "0.0001"), (1250000, 50, "1250000"), (math.inf, None, ""), (math.nan, None, "")]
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

    def test_function_desc_for_one_unlabeled_curve(self):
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
        self.assertEqual(branches_drawn(steps), 2)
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

    def test_a_curve_is_drawn_up_to_the_edge_of_a_gap(self):
        # A pole on a sample, and the end of a root curve between two samples: the last sample before
        # the gap was the end of the stroke, in mid-air.
        for expr, domain in (("tan(pi*x/2)", [-10, 10]), ("1/sin(pi*x)", [-3, 3]), ("1/(x-1)", [-4, 4])):
            with self.subTest(expr=expr):
                _, root = render({"domain": domain, "funcs": [{"expr": expr}]})
                steps = path_steps(curve_paths(root)[0].get("d"))
                for before, after in zip(steps, steps[1:]):
                    if after[0] == "M":
                        self.assertFalse(TOP < before[2] < BOTTOM or TOP < after[2] < BOTTOM, (before, after))
        for expr, domain, ends in (("sqrt(5-x^2)", [-3, 3], (0, -1)), ("sqrt(x-2)", [0, 7], (0,)),
                                   ("sqrt(400-19.6*x)", [0, 25], (-1,)), ("-sqrt(5-x^2)", [-3.1, 3], (0, -1))):
            with self.subTest(expr=expr):
                raw = {"domain": domain, "funcs": [{"expr": expr}]}
                axis = chart._Scale(domain, chart._auto_y_range(chart.parse_spec(raw)["funcs"], domain)).y(0)
                self.assertTrue(TOP < axis < BOTTOM)
                steps = path_steps(curve_paths(render(raw)[1])[0].get("d"))
                for end in ends:
                    self.assertAlmostEqual(steps[end][2], axis, delta=6)

    def test_a_hole_is_marked_with_an_open_circle(self):
        # Three topics teach holes, and the learner saw an unbroken line.
        for expr, domain, at in (("(x^2-1)/(x-1)", [-2, 4], (1, 2)), ("(x^2-4)/(x-2)", [-2, 5], (2, 4)),
                                 ("(x^2-0.25)/(x-0.5)", [-1, 6], (0.5, 1)), ("sin(x)/x", [-7, 6], (0, 1))):
            with self.subTest(expr=expr, domain=domain):
                raw = {"domain": domain, "range": [-1, 7], "funcs": [{"expr": expr}]}
                circles = tags(render(raw)[1], "circle")
                self.assertEqual(len(circles), 1)
                scale = chart._Scale(domain, (-1, 7))
                self.assertAlmostEqual(float(circles[0].get("cx")), scale.x(at[0]), delta=0.5)
                self.assertAlmostEqual(float(circles[0].get("cy")), scale.y(at[1]), delta=0.5)
                self.assertEqual(circles[0].get("fill"), chart.SURFACE)
        # Not at a pole, a jump, an end of the curve, or where it swings without settling.
        for expr in ("1/x", "1/x^2", "abs(x)/x", "floor(x)", "tan(x)", "ln(abs(x))", "sqrt(x)", "x^x", "sin(1/x)",
                     "exp(1/x)", "1/(x-2)", "x^2"):
            with self.subTest(expr=expr):
                self.assertEqual(tags(render({"domain": [-5, 5], "funcs": [{"expr": expr}]})[1], "circle"), [])
        # A hole outside the plot is not drawn on its edge.
        self.assertEqual(tags(render({"domain": [-3, 3], "range": [-1, 1],
                                      "funcs": [{"expr": "(x^2-1)/(x-1)"}]})[1], "circle"), [])

    def test_a_curve_with_a_value_only_at_the_samples_still_renders(self):
        _, root = render({"domain": [0, 240], "funcs": [{"expr": "(-1)^x"}]})
        self.assertTrue(curve_paths(root)[0].get("d"))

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

    # --- C335: a jump inside the window is a break too, not a riser ---

    def jump_plot(self, expr, domain):
        """The steps of one curve, after checking that no stroke rises or falls."""
        _, root = render({"domain": domain, "funcs": [{"expr": expr}]})
        steps = path_steps(curve_paths(root)[0].get("d"))
        for (_, _, y0), (command, x1, y1) in zip(steps, steps[1:]):
            if command == "L":
                self.assertEqual(y0, y1, "a stroke joins the two sides of a jump near x=%s" % x1)
        return steps

    def test_step_function_is_drawn_as_separate_steps(self):
        # floor(x) on [0, 4]: the steps at 0, 1, 2 and 3, and the single point (4, 4).
        steps = self.jump_plot("floor(x)", [0, 4])
        self.assertEqual([c for c, _, _ in steps].count("M"), 5)
        heights = sorted({y for _, _, y in steps}, reverse=True)
        self.assertEqual(len(heights), 5)

    def test_each_step_is_drawn_right_up_to_the_jump(self):
        steps = self.jump_plot("floor(x)", [0, 4])
        sample_width = chart.PLOT_W / chart.SAMPLES
        for before, after in zip(steps, steps[1:]):
            if after[0] == "M":   # the end of one step and the start of the next
                self.assertLess(abs(after[1] - before[1]), sample_width / 50)

    def test_sign_function_breaks_where_no_sample_lands_on_the_jump(self):
        # abs(x)/x has no value at 0; on [-3, 4] no sample falls there, so only
        # the search between two samples can find the jump.
        self.assertFalse(any(x == 0 for x in chart._sample_xs((-3.0, 4.0))))
        steps = self.jump_plot("abs(x)/x", [-3, 4])
        self.assertEqual([c for c, _, _ in steps].count("M"), 2)
        self.assertEqual(len({y for _, _, y in steps}), 2)

    def test_other_jumps_inside_the_window(self):
        for expr, domain, pieces in (("round(x)", [0, 3], 4), ("ceil(x/2)", [-3, 3], 4),
                                     ("floor(x)", [-10, 10], 21), ("2*floor(x/2)", [-3, 4], 5)):
            with self.subTest(expr=expr):
                steps = self.jump_plot(expr, domain)
                self.assertEqual([c for c, _, _ in steps].count("M"), pieces)

    def test_jump_on_a_sloping_curve_is_a_break(self):
        _, root = render({"domain": [0, 4], "funcs": [{"expr": "x+3*floor(x)"}]})
        steps = path_steps(curve_paths(root)[0].get("d"))
        self.assertEqual([c for c, _, _ in steps].count("M"), 5)
        tallest = max(abs(y1 - y0) for (_, _, y0), (command, _, y1) in zip(steps, steps[1:]) if command == "L")
        self.assertLess(tallest, 1)   # pixels: one sample of the slope, never the jump of 3

    def test_jump_too_small_to_show_stays_joined(self):
        # C335: charts.md tells the tutor where the limit is, so the engine and
        # the sentence must agree. floor(x) on [-30, 30] has risers of about
        # 5 pixels (1.5% of the plot's height) and stays one line through every
        # sample; on [-20, 20] they are 2.3% and each of the 41 steps is its own piece.
        with open(os.path.join(_paths.SKILL_DIR, "references", "charts.md"), encoding="utf-8") as handle:
            self.assertIn("A jump smaller than about a fiftieth of the plot's height", handle.read())
        self.assertEqual(chart.BREAK_MIN_STEP, 1 / 50)
        _, root = render({"domain": [-30, 30], "funcs": [{"expr": "floor(x)"}]})
        steps = path_steps(curve_paths(root)[0].get("d"))
        self.assertEqual([c for c, _, _ in steps], ["M"] + ["L"] * chart.SAMPLES)
        steps = self.jump_plot("floor(x)", [-20, 20])
        self.assertEqual([c for c, _, _ in steps].count("M"), 41)

    def test_continuous_curves_keep_their_shape(self):
        # Steep stretches, and root curves that leave the axis vertically, are
        # still one unbroken line through every sample and nothing else, but for a top or a corner
        # that falls between two samples.
        for expr, domain in (("x^(1/3)", [0, 10]), ("x^0.2", [0, 10]), ("x^0.1", [0, 10]), ("x^0.05", [0, 10]),
                             ("sqrt(x)", [0, 10]), ("abs(x)^0.5", [-3, 4]), ("abs(x)^0.1", [-3, 4]),
                             ("1/ln(x)", [0, 0.01]), ("asin(x)", [-1, 1]), ("exp(x)", [-10, 10]), ("x^3", [-4, 4]),
                             ("tanh(50*x)", [-3, 4]), ("tanh(1000*x)", [-3, 4]), ("tanh(1000*x)", [-10, 10]),
                             ("atan(200*x)", [-3, 4]), ("sin(10*x)", [-10, 10]), ("abs(x)", [-3, 4])):
            with self.subTest(expr=expr, domain=domain):
                _, root = render({"domain": domain, "funcs": [{"expr": expr}]})
                steps = path_steps(curve_paths(root)[0].get("d"))
                self.assertEqual([c for c, _, _ in steps], ["M"] + ["L"] * (len(steps) - 1))
                self.assertEqual(len(steps) > chart.SAMPLES + 1, expr[:3] in ("sin", "abs"))

    def test_a_narrow_peak_is_drawn_to_its_full_height(self):
        # Read off the samples alone, the line at 434.05 came out at 0.02 of its 0.18, the one at 500.6
        # not at all, and the resonance at 2.9 of 3.65.
        lines = "exp(-((x-656.28)/0.2)^2)+0.35*exp(-((x-486.13)/0.2)^2)+0.18*exp(-((x-434.05)/0.2)^2)"
        for expr, domain, peaks in ((lines, [400, 700], (656.28, 486.13, 434.05)),
                                    ("1-0.6*exp(-((x-589)/0.2)^2)", [400, 700], (589,)),
                                    ("exp(-(x-500.6)^2/0.1)", [400, 700], (500.6,)),
                                    ("1/((x-656.3)^2+0.01)", [600, 700], (656.3,)),
                                    ("1/sqrt((30-x^2)^2+(0.05*x)^2)", [0, 10], (math.sqrt(30),))):
            spec = chart.parse_spec({"domain": domain, "funcs": [{"expr": expr}]})
            axis = chart._Scale(domain, chart._auto_y_range(spec["funcs"], domain))
            steps = path_steps(curve_paths(ET.fromstring(chart.render_svg(spec)))[0].get("d"))
            self.assertEqual([c for c, _, _ in steps].count("M"), 1)
            for peak in peaks:
                with self.subTest(expr=expr, peak=peak):
                    y = axis.y(spec["funcs"][0]["fn"](peak))
                    self.assertTrue(TOP < y < BOTTOM)
                    beside = [step[2] for step in steps if abs(step[1] - axis.x(peak)) < 3]
                    self.assertLess(min(abs(drawn - y) for drawn in beside), 8)

    def test_curves_with_poles_keep_their_breaks(self):
        # The break search must not add or lose a branch on the pole cases above.
        for expr, domain, branches in (("tan(x)", [-10, 10], 7), ("tan(x)", [0, 2 * math.pi], 3),
                                       ("1/x", [-5, 5], 2), ("1/(x-1.01)", [-4, 4], 2), ("1/sin(x)", [-4, 4], 4)):
            with self.subTest(expr=expr, domain=domain):
                _, root = render({"domain": domain, "funcs": [{"expr": expr}]})
                steps = path_steps(curve_paths(root)[0].get("d"))
                self.assertEqual(branches_drawn(steps), branches)
                self.assert_no_stroke_across_the_window(steps)

    def test_pole_between_two_samples_less_than_a_window_apart_is_a_break(self):
        # tan(5x) on [-10, 10] has 32 poles; at most of them the two samples on
        # either side are less than a window height apart, and were joined.
        _, root = render({"domain": [-10, 10], "funcs": [{"expr": "tan(5*x)"}]})
        steps = path_steps(curve_paths(root)[0].get("d"))
        self.assertEqual([c for c, _, _ in steps].count("M"), 33)
        for (_, _, y0), (command, x1, y1) in zip(steps, steps[1:]):
            if command == "L":   # tan only ever rises, so no stroke may come back down the page
                self.assertLessEqual(y1, y0, "a stroke joins two branches near x=%s" % x1)

    def test_pole_on_one_side_only_is_a_break(self):
        # exp(-1/x) shoots up to the left of 0 and is flat, near 0, to the right of it. With no
        # sample on the pole, the last point of the left branch was joined to the first of the
        # right one by a stroke down the whole frame.
        for expr, domain, pole in (("exp(-1/x)", [-3, 4], 0), ("exp(-1/x)", [-1, 2.3], 0),
                                   ("2^(-1/x)", [-3, 4], 0), ("exp(-1/(x-1))", [-3, 4.1], 1)):
            with self.subTest(expr=expr, domain=domain):
                self.assertFalse(any(x == pole for x in chart._sample_xs(domain)))
                _, root = render({"domain": domain, "range": [0, 2], "funcs": [{"expr": expr}]})
                steps = path_steps(curve_paths(root)[0].get("d"))
                pole_x = 56 + chart.PLOT_W * (pole - domain[0]) / (domain[1] - domain[0])
                self.assertGreaterEqual([c for c, _, _ in steps].count("M"), 2)
                for (_, _, y0), (command, x1, y1) in zip(steps, steps[1:]):
                    if command == "L" and pole_x < x1 < pole_x + 10:   # the flat start of the right branch
                        self.assertLess(abs(y1 - y0), 5, "a stroke joins the two sides of the pole")

    def test_a_curve_that_is_constant_up_to_rounding_is_drawn_as_that_constant(self):
        # The automatic window used to be fitted to the rounding noise, a few parts in 10^16
        # tall, and the noise was drawn across the whole frame.
        for expr, domain, value in (("sin(x)^2+cos(x)^2", [-10, 10], 1), ("asin(x)+acos(x)", [-1, 1], math.pi / 2),
                                    ("sqrt(x)^2-x", [-10, 10], 0), ("exp(ln(x))-x", [-10, 10], 0),
                                    ("tan(atan(x))-x", [-10, 10], 0), ("(x+1)^2-x^2-2*x", [-10, 10], 1),
                                    ("sin(2*x)-2*sin(x)*cos(x)", [-10, 10], 0),
                                    ("cosh(x)^2-sinh(x)^2", [-3, 3], 1), ("100000+sqrt(x)^2-x", [0, 10], 100000)):
            with self.subTest(expr=expr):
                spec = chart.parse_spec({"domain": domain, "funcs": [{"expr": expr}]})
                low, high = chart._auto_y_range(spec["funcs"], spec["domain"])
                same = chart._auto_y_range(chart.parse_spec({"funcs": [{"expr": repr(float(value))}]})["funcs"],
                                           [-1, 1])
                self.assertAlmostEqual(low, same[0], places=6)
                self.assertAlmostEqual(high, same[1], places=6)
                _, root = render({"domain": domain, "funcs": [{"expr": expr}]})
                ys = [y for _, _, y in path_steps(curve_paths(root)[0].get("d"))]
                self.assertLess(max(ys) - min(ys), 0.011, "one level line")
                self.assertEqual(chart.repeated_tick_labels(spec), [])
                self.assertEqual(chart.drawn_faults(spec), ([], []))

    def test_a_small_but_real_curve_keeps_its_own_window(self):
        # Small numbers are not noise: these are smooth curves, whatever their size. Steps and isolated
        # values are not noise either, although they jump between samples.
        for expr, domain in (("1.6e-19*x", [-10, 10]), ("1e-15*sin(x)", [-10, 10]), ("6.67e-11*x", [0, 0.001]),
                             ("1+1e-13*x", [-10, 10]), ("1e5+1e-9*x", [-10, 10]), ("x", [1e9, 1e9 + 1]),
                             ("1e-15*sin(40*x)", [-10, 10]), ("1e-300*x^2", [-10, 10]),
                             ("floor(x)", [-10, 10]), ("x-floor(x)", [-10, 0]), ("abs(x)/x", [-10, 10]),
                             ("floor(x)+floor(-x)", [-10, 10]), ("round(100*sin(x))", [-10, 10])):
            with self.subTest(expr=expr):
                spec = chart.parse_spec({"domain": domain, "funcs": [{"expr": expr}]})
                low, high = chart._auto_y_range(spec["funcs"], spec["domain"])
                ys = sorted(y for y in map(spec["funcs"][0]["fn"], chart._sample_xs(domain)) if math.isfinite(y))
                self.assertLess(high - low, 1.2 * (ys[-1] - ys[0]), "the window is fitted to the curve")
                self.assertGreater(high - low, 0.9 * (ys[-1] - ys[0]))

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

    def test_auto_range_keeps_the_start_the_end_and_the_peak_of_a_curve(self):
        # They are what a learner reads off the picture: the starting value of a decay, the origin of
        # a launch or a rotation curve, the ends of a half circle, the height of a resonance or a line.
        for expr, domain, x in (("100*exp(-x/2)", [0, 20], 0), ("5*(1-exp(-x/0.01))", [0, 0.05], 0),
                                ("20*x-4.9*x^2", [0, 4], 0), ("sqrt(x)", [0, 9], 0), ("sqrt(4-x^2)", [-2, 2], 2),
                                ("abs(x-1)^(1/3)", [-3, 4], 1), ("sqrt(sqrt(x-1))", [-3, 4], 1),
                                ("exp(-x/2)*cos(2*pi*x)", [0, 10], 0), ("220*sqrt(1-exp(-x))", [0, 30], 0),
                                ("exp(-(x-500)^2/8)", [400, 700], 500), ("exp(-(x-500)^2/0.5)", [400, 700], 500),
                                ("1/sqrt((1-x^2)^2+0.0004*x^2)", [0, 2], 1),
                                ("1-0.8*exp(-(x-656.3)^2/0.5)", [640, 670], 656.3)):
            with self.subTest(expr=expr, domain=domain):
                spec = chart.parse_spec({"domain": domain, "funcs": [{"expr": expr}]})
                low, high = chart._auto_y_range(spec["funcs"], spec["domain"])
                self.assertLess(low, spec["funcs"][0]["fn"](x))
                self.assertGreater(high, spec["funcs"][0]["fn"](x))

    def test_auto_range_leaves_out_poles_jumps_and_steep_walls(self):
        for expr, domain, tallest in (("1/x", [-5, 5], 11), ("1/x", [-5, 5.1], 12), ("tan(x)", [-5, 5], 50),
                                      ("ln(x)", [0, 10], 4.5), ("ln(x)", [-1.3, 5], 4.5),
                                      ("ln(x)", [-3, 4], 5), ("ln(x)", [-1, 10], 6), ("1/(x-0.6)", [0, 1], 110),
                                      ("1/(x-0.5)", [-1.5, 2.5000000000001], 30),
                                      ("1/sin(x)", [-2 * math.pi, 2 * math.pi], 50),
                                      ("1/(2*x^2)-1/x", [0.2, 10], 2), ("x^(-2.5)", [0.1, 10], 31),
                                      ("tan(pi*x/2)", [-10, 10], 50), ("tan(pi*x)", [-5, 5], 50),
                                      ("1/cos(pi*x/2)", [-10, 10], 50), ("1/sin(pi*x/2)", [-10, 10], 50),
                                      ("sin(pi*x/2)/cos(pi*x/2)", [-10, 10], 50)):
            with self.subTest(expr=expr, domain=domain):
                spec = chart.parse_spec({"domain": domain, "funcs": [{"expr": expr}]})
                low, high = chart._auto_y_range(spec["funcs"], spec["domain"])
                self.assertLess(high - low, tallest)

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

    def test_no_legend_for_a_single_unlabeled_series(self):
        _, root = render({"funcs": [{"expr": "x"}]})
        self.assertNotIn("f1(x)", texts(root))
        _, root = render({"kind": "line", "data": [{"points": [[0, 0], [1, 1]]}]})
        self.assertNotIn("series 1", texts(root))

    def test_a_single_labeled_series_still_shows_its_label(self):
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

    def test_color_and_dash_pairs_are_unique_across_20_series(self):
        """app: color+dash pairs are unique across 20 series (co-prime cycles)"""
        funcs = [{"expr": "x+%d" % i, "label": "s%d" % i} for i in range(20)]
        _, root = render({"domain": [-2, 2], "funcs": funcs})
        pairs = [(p.get("stroke"), p.get("stroke-dasharray")) for p in curve_paths(root)]
        self.assertEqual(len(pairs), 20)
        self.assertEqual(len(set(pairs)), 20)
        # Told apart without color too: the first four differ by dash alone.
        self.assertEqual(len({dash for _, dash in pairs[:4]}), 4)
        # The legend samples repeat the same pairs, in order.
        samples = [(l.get("stroke"), l.get("stroke-dasharray")) for l in tags(root, "line") if l.get("stroke-linecap")]
        self.assertEqual(samples, pairs[:chart.LEGEND_MAX_ROWS])
        self.assertIn("+ 2 more", texts(root))

    def test_every_series_color_stands_out_from_the_page(self):
        for color in chart.SERIES_COLORS:
            self.assertGreaterEqual(contrast(color, chart.SURFACE), 3, color)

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


def y_tick_labels(root):
    """The y-axis tick labels of a drawn chart (the texts that end at the frame's left side)."""
    return [el for el in tags(root, "text") if el.get("text-anchor") == "end"]


def frame_of(root):
    """The plot frame of a drawn chart."""
    return [r for r in tags(root, "rect") if r.get("fill") == "none"][0]


class LeftMarginTests(unittest.TestCase):
    """C341: the left margin grows with the y tick labels, so they never run into the axis name."""

    ORBIT = {"kind": "line", "xlabel": "day", "ylabel": "distance from the Sun (m)",
             "data": [{"points": [[0, 1.471e11], [91, 1.496e11], [182, 1.521e11], [273, 1.496e11]]}]}
    LONG_LABELS = (
        ORBIT,
        {"domain": [1, 2], "ylabel": "energy (J)", "funcs": [{"expr": "-5e-19 + 2e-19*(x-1)"}]},
        {"domain": [0, 0.3], "ylabel": "sin θ − θ", "funcs": [{"expr": "sin(x)-x"}]},
        {"kind": "bar", "ylabel": "population", "categories": ["A", "B"],
         "data": [{"points": [[0, 1500000], [1, 2500000]]}]},
        {"domain": [0, 30], "ylabel": "kinetic energy (J)", "funcs": [{"expr": "600*x^2", "label": "car"}]},
    )
    NAME_BAND_RIGHT = 17   # the rotated axis name is centered on x = 14 and its letters reach about here

    def left_edges(self, root):
        return [float(el.get("x")) - chart._text_width(el.text, 11) for el in y_tick_labels(root)]

    def test_long_tick_labels_stay_clear_of_the_axis_name(self):
        for raw in self.LONG_LABELS:
            with self.subTest(raw=raw):
                _, root = render(raw)
                labels = y_tick_labels(root)
                self.assertTrue(any(len(el.text) >= 6 for el in labels), [el.text for el in labels])
                self.assertGreater(min(self.left_edges(root)), self.NAME_BAND_RIGHT + 4)

    def test_long_tick_labels_stay_on_the_canvas_without_an_axis_name(self):
        raw = dict(self.ORBIT)
        del raw["ylabel"]
        _, root = render(raw)
        self.assertGreaterEqual(min(self.left_edges(root)), 2)

    def test_the_whole_plot_moves_with_the_margin(self):
        for raw in self.LONG_LABELS:
            with self.subTest(raw=raw):
                svg, root = render(raw)
                frame = frame_of(root)
                left, width = float(frame.get("x")), float(frame.get("width"))
                self.assertGreater(left, 56)
                self.assertLessEqual(left, chart.MARGIN_LEFT_MAX)
                for el in y_tick_labels(root):
                    self.assertAlmostEqual(float(el.get("x")), left - 8, places=2)
                if "funcs" in raw:
                    steps = path_steps(curve_paths(root)[0].get("d"))
                    self.assertAlmostEqual(steps[0][1], left, places=1)
                    self.assertAlmostEqual(steps[-1][1], left + width, places=1)
                    clip = [r for r in tags(root, "rect") if r.get("fill") is None and r.get("x")][0]
                    self.assertEqual((clip.get("x"), clip.get("width")), (frame.get("x"), frame.get("width")))
                elif raw["kind"] == "bar":
                    bars = [r for r in tags(root, "rect") if (r.get("fill") or "").startswith("url(#")]
                    self.assertAlmostEqual(float(bars[0].get("x")), left + width / 2 * 0.15, places=1)
                    self.assertAlmostEqual(float(bars[-1].get("x")) + float(bars[-1].get("width")),
                                           left + width - width / 2 * 0.15, places=1)
                else:
                    steps = path_steps(curve_paths(root)[0].get("d"))
                    self.assertAlmostEqual(steps[0][1], left, places=1)
                # Nothing is pushed off the right side: the frame and any legend end on the canvas.
                self.assertLessEqual(left + width, chart.W - chart.MARGIN_RIGHT + 0.01)
                for el in tags(root, "text"):
                    if el.get("text-anchor") == "start":
                        self.assertLessEqual(float(el.get("x")) + chart._text_width(el.text, 11), chart.W)

    def test_short_tick_labels_keep_the_usual_margin(self):
        for raw in ({"funcs": [{"expr": "x^2"}], "ylabel": "y"},
                    {"domain": [0, 1], "range": [-0.5, 0.5], "ylabel": "height (m)", "funcs": [{"expr": "x-0.5"}]},
                    {"kind": "line", "ylabel": "h (m)", "data": [{"points": [[0, 0], [1, 4.9], [2, 9.8]]}]},
                    {"kind": "bar", "ylabel": "count", "data": [{"points": [[0, 3], [1, 5]]}]},
                    {"kind": "line", "data": [{"points": [[0, 0.002], [1, 0.015], [2, 0.03]]}]}):
            with self.subTest(raw=raw):
                _, root = render(raw)
                self.assertEqual(frame_of(root).get("x"), "56")
                self.assertEqual(float(frame_of(root).get("width")), chart.PLOT_W)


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

    def test_the_table_has_no_rounding_residue_at_round_x(self):
        # sin(pi) came out as 1.2e-16 and tan(pi/2) as 1.6e16, because no float is exactly pi; and
        # the listed 0.6 was 3 * 0.2, a hair above 0.6, so a step or a hole there read wrong.
        def column(expr, domain):
            lines = chart.value_table(chart.parse_spec({"domain": domain, "funcs": [{"expr": expr}]})).split("\n")
            return [line.strip("| ").split(" | ")[1] for line in lines[2:]]
        self.assertEqual(column("sin(pi*x)", [-2, 2]), ["0"] * 5)
        self.assertEqual(column("tan(pi*x/2)", [-2, 2]), ["0", "undefined", "0", "undefined", "0"])
        self.assertEqual(column("1/cos(pi*x/2)", [-2, 2]), ["-1", "undefined", "1", "undefined", "-1"])
        self.assertEqual(column("1/tan(pi*x/2)", [-2, 2]), ["undefined", "0", "undefined", "0", "undefined"])
        self.assertEqual(column("sin(1.6e-19*x)", [0, 4]), ["0", "1.6e-19", "3.2e-19", "4.8e-19", "6.4e-19"])
        self.assertEqual(column("2+0.5*ceil(x/0.2)", [0, 1])[3], "3.5")
        self.assertEqual(column("1/(x-0.6)", [0, 1])[3], "undefined")
        self.assertEqual(column("sin(x)^2+cos(x)^2-1", [0, 4])[1], "0")
        # A zero reached by subtraction, and steps written with a division by a decimal.
        self.assertEqual(column("x^2-0.04", [0, 1])[1], "0")
        self.assertEqual(column("tan(pi*x/4)-1", [0, 1])[-1], "0")
        self.assertEqual(column("2*cos(pi*(x+1)/3)-1", [0, 1])[0], "0")
        self.assertEqual(column("floor(x/0.2)", [0, 1]), ["0", "1", "2", "3", "4", "5"])
        self.assertEqual(column("1/(x^2-0.04)", [0, 1])[1], "undefined")
        self.assertEqual(column("-5*x^2+6*x-1.8", [0, 1])[3], "0")          # a ball that just touches
        self.assertEqual(column("x^2-2.3*x+0.6", [0, 4])[2], "0")
        self.assertEqual(column("-4.9*x^2+8.33*x+2.94", [0, 4])[2], "0")
        self.assertEqual(column("x/0.2-floor(x/0.2)", [0, 1]), ["0"] * 6)
        # A start that is small beside the rest is no leftover.
        self.assertEqual(column("floor(2^x)", [0, 40])[0], "1")
        self.assertEqual(column("300+1e8*x", [0, 1e10])[0], "300")
        # What is small in itself stays.
        self.assertEqual(column("exp(-x^2)", [0, 8])[-1], "1.6e-28")
        self.assertEqual(column("1.6e-19*(x+1)", [0, 4])[0], "1.6e-19")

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

    def test_a_bar_group_without_a_name_is_shown_by_position(self):
        spec = chart.parse_spec({"kind": "bar", "categories": [2019, None],
                                 "data": [{"points": [[0, 3], [1, 5], [2, 4]]}]})
        self.assertEqual(chart.value_table(spec).split("\n")[2:], ["| 2019 | 3 |", "| #2 | 5 |", "| #3 | 4 |"])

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

    def test_a_data_table_prints_the_values_in_full(self):
        """C121: values that agree to four digits used to read the same in the table."""
        def rows(kind, points, **more):
            spec = chart.parse_spec(dict({"kind": kind, "data": [{"points": points}]}, **more))
            return chart.value_table(spec).split("\n")[2:]

        self.assertEqual(rows("line", [[1, 1.0001], [2, 1.0003], [3, 1.0002]]),
                         ["| 1 | 1.0001 |", "| 2 | 1.0003 |", "| 3 | 1.0002 |"])
        self.assertEqual(rows("scatter", [[1, 12345.5], [2, 12345.9], [3, 12346.4]]),
                         ["| 1 | 12345.5 |", "| 2 | 12345.9 |", "| 3 | 12346.4 |"])
        self.assertEqual(rows("line", [[1.00001, 1], [1.00002, 2], [1.00003, 3]]),
                         ["| 1.00001 | 1 |", "| 1.00002 | 2 |", "| 1.00003 | 3 |"])
        self.assertEqual(rows("bar", [[0, 0.12345678], [1, -2500000.5]], categories=["A", "B"]),
                         ["| A | 0.12345678 |", "| B | -2500000.5 |"])
        # Still short where the numbers are: no float dust, no trailing zeros, never "-0".
        self.assertEqual(rows("line", [[0.1 + 0.2, 2.50], [1, -0.0], [2, 1.496e11], [3, 6.626e-34]]),
                         ["| 0.3 | 2.5 |", "| 1 | 0 |", "| 2 | 1.496e+11 |", "| 3 | 6.626e-34 |"])

    def test_a_function_table_tells_different_values_apart(self):
        """C121: sampled values get more digits when four make different values read the same."""
        def column(raw, index):
            lines = chart.value_table(chart.parse_spec(raw)).split("\n")[2:]
            return [line.strip("| ").split(" | ")[index] for line in lines]

        ys = column({"domain": [0, 1], "funcs": [{"expr": "1.0001+0.0002*x"}]}, 1)
        self.assertEqual(ys, ["1.0001", "1.00014", "1.00018", "1.00022", "1.00026", "1.0003"])
        xs = column({"domain": [1.00001, 1.00003], "funcs": [{"expr": "x"}]}, 0)
        self.assertEqual(len(set(xs)), len(xs), xs)
        self.assertEqual(xs, ["1.000015", "1.00002", "1.000025", "1.00003"])
        # Only the column that needs them gets the digits, and only as many as it needs.
        both = chart.value_table(chart.parse_spec(
            {"domain": [0, 2], "funcs": [{"expr": "12345.5+0.4*x"}, {"expr": "x/3"}]})).split("\n")
        self.assertEqual(both[2], "| 0 | 12345.5 | 0 |")
        self.assertEqual(both[3], "| 0.5 | 12345.7 | 0.1667 |")
        # Rounding noise is not a difference worth showing: this is 1 everywhere.
        self.assertEqual(set(column({"funcs": [{"expr": "sin(x)^2+cos(x)^2"}]}, 1)), {"1"})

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
        plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
        return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-") or "untitled"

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

    def test_no_usable_name_or_title_gives_a_name_from_the_spec_hash(self):
        store = StubStore()
        for spec in ({"funcs": [{"expr": "x"}]}, {"title": "θ", "funcs": [{"expr": "x"}]},
                     {"title": "函数图像", "kind": "bar", "data": [{"points": [[0, 1]]}]},
                     {"title": "$$", "funcs": [{"expr": "x"}]}):
            with self.subTest(title=spec.get("title")):
                expected = "charts/chart-%s.svg" % chart.spec_hash(chart.parse_spec(spec))[:8]
                self.assertRegex(expected, r"^charts/chart-[0-9a-f]{8}\.svg$")
                self.assertEqual(chart.make("h", spec, store=store)["path"], expected)
                self.assertEqual(chart.make("h", spec, name="???", store=store)["path"], expected)
                self.assertEqual(chart.make("h", spec, name="ψ.svg", store=store)["path"], expected)

    def test_the_hash_name_is_stable_and_differs_between_specs(self):
        store = StubStore()
        one = chart.make("h", {"title": "θ", "domain": [-1, 1], "funcs": [{"expr": "x"}]}, store=store)["path"]
        same = chart.make("h", '{"funcs": [{"expr": "x"}],  "domain": [-1.0, 1], "title": "θ"}', store=store)["path"]
        other = chart.make("h", {"title": "θ", "domain": [-1, 1], "funcs": [{"expr": "-x"}]}, store=store)["path"]
        self.assertEqual(one, same)
        self.assertNotEqual(one, other)
        self.assertEqual(len(store.written), 2)   # neither overwrote the other

    def test_accented_titles_still_make_a_name(self):
        store = StubStore()
        self.assertEqual(chart.make("h", {"title": "Énergie", "funcs": [{"expr": "x"}]}, store=store)["path"],
                         "charts/energie.svg")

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
        result = chart.make("h", {"kind": "bar", "categories": ["A", None],
                                  "data": [{"points": [[0, 1], [1, "x"]]}, {"points": []}]}, store=store)
        warnings = " | ".join(result["warnings"])
        self.assertIn("series 1: 1 point(s) skipped", warnings)
        self.assertIn("series 2 dropped", warnings)
        self.assertIn("category 2 left blank", warnings)

    def test_no_warnings_key_for_a_clean_spec(self):
        self.assertNotIn("warnings", chart.make("h", self.SPEC, store=StubStore()))

    def test_with_the_real_store_module(self):
        from ettalib import store
        with tempfile.TemporaryDirectory() as home:
            result = chart.make(home, self.SPEC, name="demo")
            self.assertEqual(result["path"], "charts/demo.svg")
            self.assertEqual(result["dirty"], ["charts/demo.svg"])
            with open(os.path.join(home, "charts", "demo.svg"), encoding="utf-8") as handle:
                self.assertEqual(ET.fromstring(handle.read()).tag, SVG_NS + "svg")
            self.assertTrue(store.slug("Demo"))


# =============================================================================
# labels: the light LaTeX clean-up
# =============================================================================

class PlainTextLabelTests(unittest.TestCase):
    LATEX = [
        (r"$\theta$ (rad)", "θ (rad)"),
        (r"\(\omega\) (rad/s)", "ω (rad/s)"),
        (r"$\Delta t$ (s)", "Δt (s)"),
        (r"$2\pi r$", "2πr"),
        (r"angle $\alpha$ in degrees", "angle α in degrees"),
        (r"\theta in degrees", "θ in degrees"),
        (r"$\Omega$, $\lambda$, $\mu$, $\hbar \omega$", "Ω, λ, μ, ħ ω"),
        (r"$x^2$", "x²"),
        (r"$x^3 - x$", "x³ - x"),
        (r"$10^{-3}$ kg", "10⁻³ kg"),
        (r"$\mathrm{kg\,m^{-3}}$", "kg m⁻³"),
        (r"$x^{n+1}$", "xⁿ⁺¹"),
        (r"$e^{-x}$", "e^(-x)"),
        (r"$x^0.5$", "x^0.5"),
        (r"$v_0$", "v₀"),
        (r"$T_{\text{eff}}$ (K)", "T_eff (K)"),
        (r"$30^\circ$", "30°"),
        (r"$30^{\circ}$", "30°"),
        (r"$\frac{dv}{dt}$", "dv/dt"),
        (r"$\frac{x+1}{2}$", "(x+1)/2"),
        (r"$\sqrt{x+1}$", "√(x+1)"),
        (r"$\text{Energy (J)}$", "Energy (J)"),
        (r"$a \cdot b$, $x \times 10^{3}$", "a · b, x × 10³"),
        (r"$\sin(x)$", "sin(x)"),
        (r"$\sin\theta$, $\log_{10} L$, $\ln x$", "sin θ, log₁₀ L, ln x"),
        (r"$$E = mc^2$$", "E = mc²"),
        (r"x^{2}", "x²"),
        (r"\$5 off", "$5 off"),
    ]

    def test_latex_becomes_plain_text(self):
        for raw, shown in self.LATEX:
            with self.subTest(raw=raw):
                self.assertEqual(chart.plain_text(raw), (shown, True))

    def test_plain_labels_keep_their_text_but_powers_become_superscripts(self):
        for raw, shown in (("x^2 + 1", "x² + 1"), ("a (m/s^2)", "a (m/s²)"), ("v (m s^-1)", "v (m s⁻¹)"),
                           ("2^10", "2¹⁰"), ("x^0.5", "x^0.5"), ("x^n", "x^n"), ("Cost ($)", "Cost ($)"),
                           ("costs $5 and $10", "costs $5 and $10"), ("set {1, 2}", "set {1, 2}"),
                           ("beta decay", "beta decay"), ("", "")):
            with self.subTest(raw=raw):
                self.assertEqual(chart.plain_text(raw), (shown, False))

    def test_a_dollar_unit_in_brackets_is_money(self):
        self.assertEqual(chart.plain_text("Price ($) against cost ($)")[0], "Price ($) against cost ($)")

    def test_never_fails_and_never_leaves_markup(self):
        hostile = ["\\", "\\frac", "$\\sqrt$", "$x^$ y", "${x$ {y$ z$", "{" * 3000 + "x", "}" * 50,
                   "\\frac" + "{1}{\\frac" * 40 + "}" * 40, "\\" * 4000, "$" * 3001, "^_" * 2000,
                   "\x00\x01\x02$x$", "\\left.", "\\sqrt[3", "\\é"]
        for raw in hostile:
            with self.subTest(raw=raw[:30]):
                shown, _ = chart.plain_text(raw)
                self.assertIsInstance(shown, str)
                self.assertFalse(set(shown) & {"\x00", "\x01", "\x02"})

    def test_labels_titles_and_categories_are_cleaned_in_the_spec(self):
        spec, problems, warnings = chart.check({
            "title": r"Speed against $\theta$", "xlabel": r"$\theta$ (rad)", "ylabel": "v (m s^-1)",
            "funcs": [{"expr": "sin(x)", "label": r"$\sin\theta$"}]})
        self.assertEqual((spec["title"], spec["xlabel"], spec["ylabel"]),
                         ("Speed against θ", "θ (rad)", "v (m s⁻¹)"))
        self.assertEqual(spec["funcs"][0]["label"], "sin θ")
        self.assertEqual(problems, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("LaTeX", warnings[0])
        self.assertIn('("Speed against $\\theta$" is shown as "Speed against θ" and 2 more)', warnings[0])
        spec, _, _ = chart.check({"kind": "bar", "categories": [r"$\alpha$", r"$\beta$"],
                                  "data": [{"label": r"$\gamma$ rays", "points": [[0, 1], [1, 2]]}]})
        self.assertEqual(spec["categories"], ["α", "β"])
        self.assertEqual(spec["data"][0]["label"], "γ rays")

    def test_no_warning_for_plain_labels(self):
        _, problems, warnings = chart.check({"xlabel": "t (s)", "ylabel": "a (m/s^2)", "funcs": [{"expr": "x"}]})
        self.assertEqual((problems, warnings), ([], []))

    def test_the_picture_and_the_table_show_the_cleaned_text(self):
        spec = chart.parse_spec({"title": r"$\lambda$ peak", "xlabel": r"$\lambda$ (nm)",
                                 "kind": "line", "data": [{"label": r"$T = 5800$ K", "points": [[400, 1], [500, 2]]}]})
        root = ET.fromstring(chart.render_svg(spec))
        self.assertEqual(tags(root, "title")[0].text, "λ peak")
        self.assertIn("λ (nm)", texts(root))
        self.assertNotIn("$", chart.render_svg(spec))
        self.assertTrue(chart.value_table(spec).startswith("| λ (nm) | T = 5800 K |"))


# =============================================================================
# untrusted specs: strict parsing, check(), hostile input
# =============================================================================

class StrictAndHostileInputTests(unittest.TestCase):
    def test_check_separates_problems_from_warnings(self):
        spec, problems, warnings = chart.check({"title": r"$\alpha$", "domain": [2, 1],
                                                "funcs": [{"expr": "x"}, {"expr": "sec(x)"}]})
        self.assertIsNotNone(spec)
        self.assertEqual(len(problems), 2)
        self.assertIn("function 2 dropped: unknown function: sec", problems[0])
        self.assertIn('"domain" ignored', problems[1])
        self.assertEqual(len(warnings), 1)
        self.assertEqual(chart.check({"title": "nothing"})[0], None)
        self.assertEqual(chart.check({"title": "nothing"})[2], [])

    def test_strict_raises_bad_chart_naming_every_problem(self):
        with self.assertRaises(EttaError) as caught:
            chart.parse_spec({"domain": [2, 1], "funcs": [{"expr": "x"}, {"expr": "sec(x)"}]}, strict=True)
        error = caught.exception
        self.assertEqual(error.code, "E_BAD_CHART")
        self.assertIn("sec", error.message)
        self.assertIn('"domain" ignored', error.message)
        self.assertIn('"funcs"', error.fix)
        for bad in (None, "{", [1], {"funcs": []}, {"funcs": [{"expr": "x"}], "pad": "a" * 9000}):
            with self.subTest(bad=str(bad)[:20]):
                with self.assertRaises(EttaError) as caught:
                    chart.parse_spec(bad, strict=True)
                self.assertEqual(caught.exception.code, "E_BAD_CHART")

    def test_strict_accepts_a_clean_spec_and_latex_labels(self):
        spec = chart.parse_spec({"title": r"$\theta$", "funcs": [{"expr": "x"}]}, strict=True)
        self.assertEqual(spec["title"], "θ")

    def test_hostile_values_never_raise(self):
        circular = {"funcs": [{"expr": "x"}]}
        circular["self"] = circular
        looped = []
        looped.append(looped)
        nested = []
        for _ in range(100000):   # far deeper than Python could recurse
            nested = [nested]
        deep_dict = {"funcs": [{"expr": "x"}]}
        for _ in range(100000):
            deep_dict = {"funcs": [{"expr": "x"}], "inner": deep_dict}
        hostile = [circular, looped, nested, deep_dict, {"funcs": [{"expr": "x"}], "n": 10 ** 5000},
                   {"kind": "bar", "data": [{"points": [[10 ** 400, 1]]}]}, {"funcs": list(range(10 ** 6))},
                   {"funcs": [{"expr": "x"}], "pad": "x" * 10 ** 6}, b"{}", {1: 2}, {(1, 2): 3}, {10 ** 5000: 1},
                   {"funcs": [{"expr": "x", "label": {"nested": "label"}}]}, {"funcs": [{"expr": "(" * 40 + "x"}]},
                   float("nan"), {"kind": "line", "data": [{"points": [[float("nan"), 1], [1, float("inf")]]}]},
                   "[" * 100000, '{"funcs":[{"expr":"x"}],"n":' + "9" * 6000 + "}"]
        for number, value in enumerate(hostile):
            with self.subTest(case=number):
                result = chart.parse_spec(value)
                self.assertTrue(result is None or isinstance(result, dict))
                with self.assertRaises(EttaError):
                    if result is None:
                        chart.parse_spec(value, strict=True)
                    else:
                        raise EttaError("E_SKIP", "drawable")

    def test_random_specs_never_raise(self):
        rng = random.Random(20261220)
        atoms = [None, True, False, 0, -1, 2.5, 1e308, float("nan"), float("inf"), 10 ** 30, "", "x",
                 "$\\theta$", "^{", "\\frac{", "sin(x)", "1/x", "(((x", "line", "bar", "\\", "$", "θ"]
        keys = ["funcs", "data", "kind", "points", "expr", "label", "domain", "range", "title", "categories", "type"]

        def generate(depth=0):
            roll = rng.random()
            if depth > 4 or roll < 0.35:
                return rng.choice(atoms)
            if roll < 0.65:
                return [generate(depth + 1) for _ in range(rng.randint(0, 4))]
            return {rng.choice(keys): generate(depth + 1) for _ in range(rng.randint(0, 5))}

        for _ in range(600):
            value = generate()
            if not isinstance(value, dict):
                kind = rng.choice(chart.CHART_KINDS)
                value = {"funcs": value} if rng.random() < 0.5 else {"kind": kind, "data": value}
            spec = chart.parse_spec(value)
            if spec is not None:
                ET.fromstring(chart.render_svg(spec))
                chart.value_table(spec, hide_expressions=True)
                problems, warnings = chart.drawn_faults(spec, figure=True)
                self.assertTrue(all(isinstance(text, str) for text in problems + warnings))
            try:
                chart.parse_spec(value, strict=True)
            except EttaError as error:
                self.assertEqual(error.code, "E_BAD_CHART")

    def test_size_is_counted_without_building_the_text(self):
        self.assertEqual(chart._json_size({"a": [1, 2.5, None, True, False, "é"]}),
                         len(json.dumps({"a": [1, 2.5, None, True, False, "é"]}, ensure_ascii=False,
                                        separators=(",", ":")).encode("utf-8")))
        self.assertEqual(chart._json_size({"a": [], "b": {}}), len('{"a":[],"b":{}}'))
        self.assertEqual(chart._json_size(["x" * 100], limit=50), 51)
        self.assertIsNone(chart._json_size({"f": len}))
        self.assertIsNone(chart._json_size({(1, 2): 3}))
        for keyed in ({1: 2, True: None}, {2.5: "a", None: []}):
            self.assertEqual(chart._json_size(keyed), len(json.dumps(keyed, separators=(",", ":"))))
        self.assertLess(chart._json_size({10 ** 5000: 1}), chart.BODY_MAX_BYTES)   # never printed


# =============================================================================
# drawn_faults: what only the drawing shows
# =============================================================================

def function_plot(expr, domain=None, window=None, **more):
    raw = dict({"funcs": [{"expr": expr}]}, **more)
    if domain:
        raw["domain"] = domain
    if window:
        raw["range"] = window
    return raw


def bar_chart(names, **more):
    return dict({"kind": "bar", "categories": list(names),
                 "data": [{"points": [[i, i + 1] for i in range(len(names))]}]}, **more)


ENERGIES = ["%s energy at %s" % (kind, where) for kind in ("Kinetic", "Potential")
            for where in ("release", "the top", "the bottom")]
MONTHS = ("January February March April May June July August September October November December").split()
PLANETS = "Mercury Venus Earth Mars Jupiter Saturn Uranus Neptune".split()


class DrawnFaultTests(unittest.TestCase):
    """C123, C334: a spec of sound form whose picture does not show what it asks for."""

    def faults(self, raw, figure=False):
        spec, problems, _ = chart.check(raw)
        self.assertEqual(problems, [], "the form of the spec is sound")
        return chart.drawn_faults(spec, figure)

    def test_a_curve_with_nothing_inside_the_plot_is_a_problem(self):
        for raw, where in ((function_plot("x+100", [0, 1], [0, 1]), "x in [0, 1], y in [0, 1]"),
                           (function_plot("x^2", None, [-5, -1]), "x in [-10, 10], y in [-5, -1]"),
                           (function_plot("sqrt(x-20)"), "x in [-10, 10]"),
                           (function_plot("sqrt(-1-x^2)"), "x in [-10, 10]"),
                           (function_plot("ln(x)", [-5, -1]), "x in [-5, -1]")):
            with self.subTest(raw=raw):
                problems, warnings = self.faults(raw)
                self.assertEqual(len(problems), 1)
                self.assertIn("function 1 does not show", problems[0])
                self.assertIn(where, problems[0])
                self.assertIn('"domain" or "range"', problems[0])
                self.assertEqual(warnings, [])
                # What the message says is so: no stroke of the path is inside the frame.
                _, root = render(raw)
                steps = path_steps(curve_paths(root)[0].get("d") or "")
                for (_, _, y0), (command, _, y1) in zip(steps, steps[1:]):
                    self.assertFalse(command == "L" and max(y0, y1) >= TOP and min(y0, y1) <= BOTTOM)

    def test_it_names_the_one_curve_of_several_that_does_not_show(self):
        problems, _ = self.faults({"range": [-10, 10], "funcs": [{"expr": "x"}, {"expr": "x+100"}, {"expr": "-x"}]})
        self.assertEqual(len(problems), 1)
        self.assertIn("function 2 does not show", problems[0])

    def test_a_curve_drawn_through_the_plot_is_not_reported(self):
        # A steep line whose samples all lie outside the window still crosses it with a stroke.
        raw = function_plot("100*(x-0.04)", None, [-1, 1])
        _, root = render(raw)
        ys = [y for _, _, y in path_steps(curve_paths(root)[0].get("d"))]
        self.assertFalse(any(TOP <= y <= BOTTOM for y in ys), "no sample is inside the frame")
        self.assertEqual(self.faults(raw), ([], []))
        for raw in (function_plot("x^2"), function_plot("1/x"), function_plot("sqrt(x)"), function_plot("3"),
                    function_plot("x", [0, 1], [1, 2]), function_plot("ln(x)", [-5, 5]), ALL_KINDS["function"]):
            with self.subTest(raw=raw):
                self.assertEqual(self.faults(raw), ([], []))

    def test_a_line_series_with_one_point_is_a_problem(self):
        problems, _ = self.faults({"kind": "line", "data": [{"points": [[1, 2]]}]})
        self.assertEqual(len(problems), 1)
        self.assertIn("series 1 has a single point", problems[0])
        self.assertIn('"scatter"', problems[0])
        problems, _ = self.faults({"kind": "line", "data": [{"points": [[1, 2], [2, 3]]}, {"points": [[1, 2]]}]})
        self.assertIn("series 2 has a single point", problems[0])
        # One mark is something to look at, and one bar too.
        self.assertEqual(self.faults({"kind": "scatter", "data": [{"points": [[1, 2]]}]}), ([], []))
        self.assertEqual(self.faults({"kind": "bar", "data": [{"points": [[1, 2]]}]}), ([], []))

    def test_bar_names_cut_to_the_same_text_are_a_problem(self):
        _, root = render(bar_chart(ENERGIES))
        self.assertEqual(texts(root).count("Kinetic energ…"), 3, "what the picture shows")
        problems, warnings = self.faults(bar_chart(ENERGIES))
        self.assertEqual(len(problems), 1)
        self.assertIn('3 different bar names are all drawn as "Kinetic energ…"', problems[0])
        self.assertIn("about 14 characters fit under each of the 6 bars", problems[0])
        self.assertIn("shorten the names", problems[0])
        self.assertEqual(warnings, [])
        # Four of these names have room to differ; and the same name twice was never different.
        problems, warnings = self.faults(bar_chart(ENERGIES[:2] + ENERGIES[3:5]))
        self.assertEqual(problems, [])
        self.assertIn("4 of the bar names are cut short", warnings[0])
        self.assertEqual(self.faults(bar_chart(["a very long name for a bar " * 2] * 6))[0], [])

    def test_bar_names_that_do_not_fit_at_all_are_a_problem(self):
        raw = {"kind": "bar", "data": [{"points": [[i, i + 1] for i in range(60)]}]}
        _, root = render(raw)
        self.assertNotIn("59", texts(root), "what the picture shows: no name under any bar")
        problems, _ = self.faults(raw)
        self.assertEqual(len(problems), 1)
        self.assertIn("60 of the bar names are not drawn", problems[0])
        self.assertIn("there is no room for a name under each of the 60 bars", problems[0])
        # A group that was given no name has none to leave out.
        self.assertEqual(self.faults(bar_chart(["A", ""]))[0], [])

    def test_bar_names_cut_but_still_different_are_a_warning(self):
        problems, warnings = self.faults(bar_chart(MONTHS))
        self.assertEqual(problems, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("6 of the bar names are cut short", warnings[0])
        self.assertIn('"Decem…"', warnings[0])
        self.assertEqual(self.faults(bar_chart(PLANETS)), ([], []))
        self.assertEqual(self.faults(ALL_KINDS["bar"]), ([], []))

    def test_cut_titles_and_a_folded_legend_are_warnings(self):
        problems, warnings = self.faults(function_plot("x", title="T" * 200))
        self.assertEqual(problems, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("a title or label is too long to fit and cut short", warnings[0])
        self.assertLess(len(warnings[0]), 200)
        _, warnings = self.faults({"title": "T" * 200, "xlabel": "x" * 200, "ylabel": "y" * 100,
                                   "funcs": [{"expr": "x", "label": "L" * 60}]})
        self.assertIn("4 titles or labels are too long", warnings[0])
        problems, warnings = self.faults({"funcs": [{"expr": "x+%d" % i} for i in range(20)]})
        self.assertEqual(problems, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("the legend lists the first 18 series only, so the other 2", warnings[0])
        for raw in ALL_KINDS.values():
            self.assertEqual(self.faults(raw), ([], []))

    def test_a_curve_too_fast_for_its_samples_is_a_warning(self):
        """C334: these are drawn as clean waves of the wrong frequency or height."""
        for raw in (function_plot("sin(60*x)"), function_plot("sin(100*x)"), function_plot("sin(20*x)"),
                    function_plot("sin(2*pi*440*x)", [0, 1]), function_plot("sin(2*pi*1000*x)", [0, 1]),
                    # A wave with a whole number of cycles between samples is sampled as zero everywhere.
                    function_plot("sin(2*pi*240*x)", [0, 1]),
                    function_plot("sin(2*pi*5e14*x)"),   # light, with the domain in seconds left out
                    function_plot("sin(20*x)+sin(22*x)"), function_plot("sin(x)", [-200, 200]),
                    function_plot("sin(60*x)", None, [-2, 2])):
            with self.subTest(raw=raw):
                problems, warnings = self.faults(raw)
                self.assertEqual(problems, [])
                self.assertEqual(len(warnings), 1)
                self.assertIn("function 1 changes too fast to be drawn on this range", warnings[0])
                self.assertIn('narrow "domain"', warnings[0])
        _, warnings = self.faults({"funcs": [{"expr": "cos(x)"}, {"expr": "sin(60*x)"}]})
        self.assertEqual(len(warnings), 1)
        self.assertIn("function 2 changes too fast", warnings[0])

    def test_curves_the_samples_can_follow_get_no_such_warning(self):
        plots = [function_plot(expr) for expr in (
            "sin(x)", "sin(5*x)", "sin(10*x)", "sin(15*x)", "sin(10*x)+sin(11*x)", "x^3", "x^9", "exp(x)",
            "abs(x)", "sqrt(x)", "ln(x)", "1/x", "tan(x)", "tan(5*x)", "ln(abs(x))", "sin(x^2)",
            # Jumps are drawn as breaks, not as lines, so they are no sign of a wave too fast to draw.
            "floor(x)", "x-floor(x)", "abs(x)/x", "abs(sin(7*x))/sin(7*x)", "round(sin(3*x))",
            "floor(3*sin(5*x))", "floor(x)+floor(-x)", "tanh(1000*x)", "x^0.05")]
        plots += [function_plot("sin(2*pi*10*x)", [0, 1]), function_plot("sin(2*pi*50*x)", [0, 1]),
                  function_plot("sin(x)", [-80, 80]), function_plot("abs(sin(x))", [-60, 60]),
                  function_plot("sin(1/x)", [-1, 1]), function_plot("x*sin(x)", [-60, 60]),
                  function_plot("cos(x)*exp(-x/5)", [0, 40]), function_plot("floor(x)", [0, 4.3]),
                  function_plot("tan(x)", None, [-5, 5]), function_plot("tan(9*x)", None, [-2, 2]),
                  function_plot("1/sin(4*x)", None, [-5, 5]), function_plot("1/(x^2-1)", [-3, 3], [-5, 5]),
                  function_plot("1/(x-0.03)^2", None, [0, 100]), function_plot("exp(-1/x)", [-3, 4], [0, 2]),
                  function_plot("x^3", None, [-1, 1]), function_plot("exp(-10000*(x-0.303)^2)", [0, 1])]
        for raw in plots:
            with self.subTest(raw=raw):
                self.assertEqual(self.faults(raw), ([], []))

    def test_a_quiz_figure_with_more_rows_than_its_table_lists_is_a_warning(self):
        many = {"kind": "scatter", "data": [{"points": [[i, i % 7] for i in range(chart.FIGURE_ROWS + 5)]}]}
        _, warnings = self.faults(many, figure=True)
        self.assertEqual(len(warnings), 1)
        self.assertIn("lists 40 of this chart's 45 rows", warnings[0])
        self.assertEqual(self.faults(many), ([], []), "a lesson chart's table is a sample by design")
        just = {"kind": "scatter", "data": [{"points": [[i, i % 7] for i in range(chart.FIGURE_ROWS)]}]}
        self.assertEqual(self.faults(just, figure=True), ([], []))

    def test_a_lesson_chart_is_drawn_and_told_in_its_warnings(self):
        store = StubStore()
        result = chart.make("h", function_plot("x+100", [0, 1], [0, 1]), "empty", store=store)
        self.assertIn(("h", "charts/empty.svg"), store.written)
        self.assertEqual(len(result["warnings"]), 1)
        self.assertIn("function 1 does not show", result["warnings"][0])
        self.assertIn("changes too fast", chart.make("h", function_plot("sin(60*x)"), "fast", store=store)["warnings"][0])
        self.assertIn("all drawn as", chart.make("h", bar_chart(ENERGIES), "bars", store=store)["warnings"][0])
        # The order: what the spec lost, what the drawing lost, then what was drawn differently.
        result = chart.make("h", {"domian": [0, 1], "title": "$x^2$" + "T" * 200,
                                  "kind": "line", "data": [{"points": [[1, 2]]}]}, "order", store=store)
        self.assertEqual([text.split(" ")[0] for text in result["warnings"]], ["the", "series", "labels", "a"])

    def test_a_quiz_figure_is_refused(self):
        for raw, reason in ((function_plot("x+100", [0, 1], [0, 1]), "function 1 does not show"),
                            ({"kind": "line", "data": [{"points": [[1, 2]]}]}, "single point"),
                            (bar_chart(ENERGIES), "all drawn as")):
            with self.subTest(raw=raw):
                store = StubStore()
                with self.assertRaises(EttaError) as caught:
                    chart.figure("h", raw, "q1", store=store)
                self.assertEqual(caught.exception.code, "E_BAD_CHART")
                self.assertIn(reason, caught.exception.message)
                self.assertEqual(store.written, {})
        # A warning does not refuse a figure.
        for raw in (function_plot("sin(60*x)"), bar_chart(MONTHS), function_plot("x", title="T" * 200)):
            chart.figure("h", raw, "q2", store=StubStore())


# =============================================================================
# figure (quiz questions)
# =============================================================================

class FigureTests(unittest.TestCase):
    SPEC = {"title": "Which graph?", "domain": [-2, 2], "funcs": [{"expr": "x^2"}]}

    def test_writes_the_stem_as_given_and_returns_path_and_table_only(self):
        store = StubStore()
        result = chart.figure("/home/etta", self.SPEC, "q-20261220-153000-alg_026-q3", store=store)
        self.assertEqual(sorted(result), ["path", "table"])
        self.assertEqual(result["path"], "charts/q-20261220-153000-alg_026-q3.svg")
        svg = store.written[("/home/etta", "charts/q-20261220-153000-alg_026-q3.svg")]
        self.assertEqual(ET.fromstring(svg).tag, SVG_NS + "svg")
        self.assertEqual(chart.figure("h", self.SPEC, "q-1-q2.svg", store=store)["path"], "charts/q-1-q2.svg")

    def test_the_table_never_prints_the_formula(self):
        store = StubStore()
        table = chart.figure("h", self.SPEC, "q1", store=store)["table"]
        self.assertNotIn("x^2", table)
        self.assertTrue(table.startswith("| x | f(x) |"))
        self.assertIn("| 2 | 4 |", table)
        two = {"funcs": [{"expr": "x^2"}, {"expr": "2^x", "label": "growth"}], "domain": [0, 2]}
        self.assertTrue(chart.figure("h", two, "q2", store=store)["table"].startswith("| x | f1(x) | growth |"))
        svg = store.written[("h", "charts/q2.svg")]
        self.assertNotIn("x^2", svg)
        self.assertNotIn("2^x", svg)
        # The lesson table is unchanged: there the formula helps.
        self.assertIn("`x^2`", chart.value_table(chart.parse_spec(self.SPEC)))

    def test_a_data_figure_gets_the_lesson_table(self):
        raw = {"kind": "bar", "categories": [2019, 2020], "data": [{"label": "sales", "points": [[0, 3], [1, 5]]}]}
        result = chart.figure("h", raw, "q4", store=StubStore())
        self.assertEqual(result["table"], chart.value_table(chart.parse_spec(raw)))

    def test_a_data_figure_lists_every_row_a_question_may_ask_about(self):
        """C121: with eight points the lesson table's seven rows left one out, the peak here."""
        peak = {"kind": "line", "data": [{"points": [[1, 2], [2, 3], [3, 5], [4, 9], [5, 5], [6, 3], [7, 2], [8, 1]]}]}
        table = chart.figure("h", peak, "q5", store=StubStore())["table"]
        self.assertIn("| 4 | 9 |", table)
        self.assertEqual(len(table.split("\n")), 2 + 8)
        self.assertNotIn("rows shown", table)
        bars = {"kind": "bar", "data": [{"points": [[i, i * i] for i in range(12)]}]}
        self.assertEqual(len(chart.figure("h", bars, "q6", store=StubStore())["table"].split("\n")), 2 + 12)
        # A lesson chart keeps its small table: there the picture is the main thing.
        self.assertIn("(7 of 8 rows shown)", chart.value_table(chart.parse_spec(peak)))

    def test_a_figure_table_has_a_limit_and_says_when_it_is_reached(self):
        many = {"kind": "scatter", "data": [{"points": [[i, i % 7] for i in range(chart.FIGURE_ROWS + 5)]}]}
        lines = chart.figure("h", many, "q7", store=StubStore())["table"].split("\n")
        self.assertEqual(lines[-1], "(%d of %d rows shown)" % (chart.FIGURE_ROWS, chart.FIGURE_ROWS + 5))
        # A function plot's table is sampled at round x either way, so it stays small.
        curve = chart.figure("h", {"domain": [0, 100], "funcs": [{"expr": "x"}]}, "q8", store=StubStore())["table"]
        self.assertLessEqual(len(curve.split("\n")), 2 + 7)

    def test_accepts_a_parsed_spec_raw_json_text_or_a_dict(self):
        store = StubStore()
        expected = chart.figure("h", self.SPEC, "a", store=store)["table"]
        self.assertEqual(chart.figure("h", chart.parse_spec(self.SPEC), "b", store=store)["table"], expected)
        self.assertEqual(chart.figure("h", json.dumps(self.SPEC), "c", store=store)["table"], expected)
        data = chart.parse_spec(ALL_KINDS["scatter"])
        self.assertEqual(chart.figure("h", data, "d", store=store)["table"], chart.value_table(data))
        self.assertEqual(len(set(store.written.values())), 1 + 1)   # the same picture three times, and the scatter

    def test_a_parsed_spec_is_drawn_as_it_is(self):
        store = StubStore()
        spec = chart.parse_spec({"title": r"$\theta$", "kind": "line", "categories": ["a"],
                                 "data": [{"points": [[0, 1], [1, 2]]}]})
        chart.figure("h", spec, "q1", store=store)
        self.assertIn(">θ</title>", store.written[("h", "charts/q1.svg")])

    def test_raw_data_dressed_up_as_parsed_is_still_checked(self):
        fake = {"type": "data", "kind": "line", "data": [{"points": [[0, 1], [1, "2"]]}]}
        with self.assertRaises(EttaError) as caught:
            chart.figure("h", fake, "q1", store=StubStore())
        self.assertEqual(caught.exception.code, "E_BAD_CHART")
        huge = {"type": "data", "kind": "line", "data": [{"points": [[float(i), 1.0] for i in range(3000)]}]}
        with self.assertRaises(EttaError):
            chart.figure("h", huge, "q1", store=StubStore())

    def test_strict_about_anything_dropped(self):
        cases = [({"funcs": [{"expr": "x"}, {"expr": "sec(x)"}]}, "function 2 dropped"),
                 ({"domain": [1, 1], "funcs": [{"expr": "x"}]}, '"domain" ignored'),
                 ({"kind": "line", "data": [{"points": [[0, 1], [1]]}]}, "1 point(s) skipped"),
                 ({"kind": "bar", "categories": ["A", None], "data": [{"points": [[0, 1]]}]}, "category 2"),
                 ({"funcs": [{"expr": "x"}], "pad": "a" * 9000}, "larger than 8192 bytes"),
                 ({"title": "no chart"}, '"funcs"')]
        for raw, reason in cases:
            with self.subTest(reason=reason):
                store = StubStore()
                with self.assertRaises(EttaError) as caught:
                    chart.figure("h", raw, "q1", store=store)
                self.assertEqual(caught.exception.code, "E_BAD_CHART")
                self.assertIn(reason, caught.exception.message)
                self.assertEqual(store.written, {})

    def test_bad_stems_are_refused(self):
        for stem in ("", "../state", "a/b", "a\\b", ".hidden", "q 1", "x" * 200, None, 3, "..", "a..b", "-x"):
            with self.subTest(stem=stem):
                store = StubStore()
                with self.assertRaises(EttaError) as caught:
                    chart.figure("h", self.SPEC, stem, store=store)
                self.assertEqual(caught.exception.code, "E_BAD_PATH")
                self.assertEqual(store.written, {})

    def test_with_the_real_store_module(self):
        with tempfile.TemporaryDirectory() as home:
            result = chart.figure(home, self.SPEC, "q-20261220-153000-alg_026-q1")
            self.assertEqual(result["path"], "charts/q-20261220-153000-alg_026-q1.svg")
            with open(os.path.join(home, "charts", "q-20261220-153000-alg_026-q1.svg"), encoding="utf-8") as handle:
                self.assertEqual(ET.fromstring(handle.read()).tag, SVG_NS + "svg")

    def test_deeply_bracketed_expressions_draw(self):
        spec = chart.parse_spec({"funcs": [{"expr": "abs(" * 12 + "x" + ")" * 12}], "domain": [-1, 1]})
        self.assertIsNotNone(spec)
        self.assertEqual(spec["funcs"][0]["fn"](-0.5), 0.5)


if __name__ == "__main__":
    unittest.main()
