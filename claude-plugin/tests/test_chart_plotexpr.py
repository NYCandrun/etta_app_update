"""Tests for ettalib.plotexpr - the expression compiler behind function plots.

The cases marked "app" are carried over from src/lib/plotExpr.test.ts.
"""

import ast
import inspect
import math
import sys
import unittest

import _paths

sys.path.insert(0, _paths.SCRIPTS_DIR)

from ettalib import plotexpr  # noqa: E402


def at(expr, x):
    return plotexpr.compile(expr)(x)


class Rejects(unittest.TestCase):
    def assert_rejected(self, *exprs):
        for expr in exprs:
            with self.subTest(expr=expr[:40]):
                with self.assertRaises(ValueError):
                    plotexpr.compile(expr)


class PrecedenceTests(unittest.TestCase):
    """app: precedence & associativity"""

    def test_power_binds_tighter_than_leading_minus(self):
        self.assertEqual(at("-x^2", 3), -9)
        self.assertEqual(at("-x^2", -3), -9)
        self.assertEqual(at("-3^2", 0), -9)

    def test_bracketed_negative_base(self):
        self.assertEqual(at("(-3)^2", 0), 9)

    def test_power_is_right_associative(self):
        self.assertEqual(at("2^3^2", 0), 512)

    def test_times_and_divide_before_plus_and_minus(self):
        self.assertEqual(at("2+3*4", 0), 14)
        self.assertEqual(at("10-6/2", 0), 7)

    def test_negative_exponent(self):
        self.assertEqual(at("2^-2", 0), 0.25)

    def test_sign_chains(self):
        self.assertEqual(at("---x", 2), -2)
        self.assertEqual(at("+x", 2), 2)
        self.assertEqual(at("x--x", 2), 4)


class FunctionsAndNumbersTests(unittest.TestCase):
    """app: functions, constants, numbers"""

    def test_variable_and_arithmetic(self):
        self.assertEqual(at("x+1", 4), 5)

    def test_function_allowlist(self):
        self.assertEqual(at("sin(x)", 0), 0)
        self.assertEqual(at("cos(x)", 0), 1)
        self.assertEqual(at("sqrt(x)", 9), 3)
        self.assertEqual(at("abs(x)", -5), 5)
        self.assertEqual(at("exp(x)", 0), 1)
        self.assertEqual(at("floor(x)", 2.7), 2)
        self.assertEqual(at("ceil(x)", 2.1), 3)
        self.assertEqual(at("round(x)", 2.5), 3)

    def test_the_two_sides_of_a_jump_are_exact(self):
        # C335: the chart finds a jump by halving the gap between two samples,
        # so the step must keep its full height however close the two points are.
        below, above = 1 - 2.0 ** -40, 1 + 2.0 ** -40
        self.assertEqual((at("floor(x)", below), at("floor(x)", 1), at("floor(x)", above)), (0, 1, 1))
        self.assertEqual((at("ceil(x)", below), at("ceil(x)", 1), at("ceil(x)", above)), (1, 1, 2))
        self.assertEqual((at("round(x)", 0.5 - 2.0 ** -40), at("round(x)", 0.5)), (0, 1))
        self.assertEqual((at("abs(x)/x", -2.0 ** -40), at("abs(x)/x", 2.0 ** -40)), (-1, 1))
        self.assertFalse(math.isfinite(at("abs(x)/x", 0)))

    def test_every_listed_function_compiles(self):
        names = "sin cos tan asin acos atan sinh cosh tanh exp ln log log10 log2 sqrt abs floor ceil round".split()
        self.assertEqual(sorted(names), sorted(plotexpr.FUNCS))
        for name in names:
            self.assertTrue(math.isfinite(at("%s(x)" % name, 0.5)), name)

    def test_logarithms(self):
        self.assertAlmostEqual(at("ln(e)", 0), 1, places=12)
        self.assertAlmostEqual(at("log10(x)", 1000), 3, places=12)
        self.assertAlmostEqual(at("log2(x)", 8), 3, places=12)
        self.assertAlmostEqual(at("log(x)", 100), 2, places=12)   # bare log is base 10

    def test_constants(self):
        self.assertAlmostEqual(at("pi", 0), math.pi, places=12)
        self.assertAlmostEqual(at("e", 0), math.e, places=12)
        self.assertAlmostEqual(at("sin(pi)", 0), 0, places=12)
        self.assertAlmostEqual(at("e^x", 2), math.e ** 2, places=12)

    def test_decimals_and_scientific_notation(self):
        self.assertEqual(at("1.5", 0), 1.5)
        self.assertAlmostEqual(at("1.5e-3", 0), 0.0015, places=12)
        self.assertEqual(at("2e3", 0), 2000)
        self.assertEqual(at(".5+x", 0), 0.5)
        self.assertAlmostEqual(at("2e", 0), 2 * math.e, places=12)   # no digits after e: the constant

    def test_javascript_rounding(self):
        self.assertEqual(at("round(x)", -2.5), -2)
        self.assertEqual(at("round(x)", -0.5), 0)
        self.assertEqual(at("round(x)", 0.49999999999999994), 1)    # what rounding leaves of a half

    def test_accepts_integer_x(self):
        self.assertEqual(at("x/2", 3), 1.5)


class ImplicitMultiplicationTests(Rejects):
    """app: implicit multiplication (only the two allowed forms)"""

    def test_number_then_operand(self):
        self.assertEqual(at("2x", 3), 6)
        self.assertEqual(at("2sin(x)", 0), 0)
        self.assertEqual(at("2(x+1)", 3), 8)
        self.assertAlmostEqual(at("2pi", 0), 2 * math.pi, places=12)

    def test_closing_bracket_then_operand(self):
        self.assertEqual(at("(x+1)(x-1)", 3), 8)
        self.assertEqual(at("(x+1)2", 3), 8)
        self.assertEqual(at("(x+1)x", 3), 12)

    def test_adjacent_letters_are_one_name(self):
        self.assert_rejected("xy", "pix", "x y", "x(x+1)", "x2")


class TotalityTests(unittest.TestCase):
    """app: domain errors give non-finite values, never an exception"""

    def test_division_by_zero(self):
        fn = plotexpr.compile("1/x")
        self.assertEqual(fn(0), math.inf)
        self.assertEqual(fn(2), 0.5)
        self.assertEqual(at("-1/x", 0), -math.inf)
        self.assertTrue(math.isnan(at("x/x", 0)))

    def test_square_root_and_logs_outside_their_domain(self):
        self.assertTrue(math.isnan(at("sqrt(x)", -4)))
        self.assertTrue(math.isnan(at("ln(x)", -1)))
        self.assertEqual(at("ln(x)", 0), -math.inf)
        self.assertEqual(at("log(x)", 0), -math.inf)
        self.assertTrue(math.isnan(at("asin(x)", 2)))

    def test_tan_at_its_pole_does_not_raise(self):
        at("tan(x)", math.pi / 2)

    def test_powers(self):
        self.assertTrue(math.isnan(at("(-8)^(1/4)", 0)))   # no real value, as in JavaScript
        self.assertEqual(at("x^-1", 0), math.inf)
        self.assertEqual(at("x^0", 0), 1)
        self.assertEqual(at("10^400", 0), math.inf)
        self.assertEqual(at("(-10)^401", 0), -math.inf)
        self.assertTrue(math.isnan(at("1^(1/x)", 0)))      # JavaScript: 1^Infinity is NaN

    def test_odd_roots_of_negative_numbers(self):
        # The cube root of -8 is -2: half of x^(1/3) and x^(2/3) was missing from the picture.
        for expr, value in (("x^(1/3)", -2), ("x^(2/3)", 4), ("x^(5/3)", -32), ("x^(-1/3)", -0.5), ("4*x^(4/3)", 64)):
            with self.subTest(expr=expr):
                self.assertAlmostEqual(at(expr, -8), value, places=12)
        self.assertAlmostEqual(at("x^(1/5)", -32), -2, places=12)
        self.assertAlmostEqual(at("x^0.8", -32), 16, places=12)
        for expr in ("x^0.5", "x^1.5", "x^0.25", "x^0.33", "x^pi"):
            with self.subTest(expr=expr):
                self.assertTrue(math.isnan(at(expr, -8)))

    def test_zeros_and_poles_at_multiples_of_pi(self):
        for turns in range(-20, 21):
            for divided in (1, 2, 4, 6, 180):
                x = turns * divided
                self.assertEqual(at("sin(pi*x/%d)" % divided, x), 0)
                self.assertEqual(at("tan(x*pi/%d)" % divided, x), 0)
                self.assertEqual(at("cos(pi*x/%d+pi/2)" % divided, x), 0)
                self.assertEqual(at("tan(pi*x/%d+pi/2)" % divided, x), math.inf)
                self.assertEqual(at("1/tan(pi*x/%d+pi/2)" % divided, x), 0)   # the cotangent
        for small in (1e-300, 1.6e-19, 1e-9):   # a small argument is not rounding
            for name in ("sin", "tan"):
                self.assertEqual(at("%s(x)" % name, small), small)
        self.assertAlmostEqual(at("tan(x)", math.pi / 2 - 1e-9) / 1e9, 1, places=6)
        self.assertEqual(at("sin(x)", 3e16), math.sin(3e16))   # all rounding: left for chart._too_fast to see

    def test_overflow(self):
        self.assertEqual(at("exp(x)", 1000), math.inf)
        self.assertEqual(at("sinh(x)", -1000), -math.inf)
        self.assertEqual(at("cosh(x)", 1000), math.inf)

    def test_never_raises_for_awkward_inputs(self):
        exprs = ["1/x", "ln(x)", "sqrt(x)", "tan(x)", "x^x", "x^0.5", "exp(x^2)", "sin(1/x)", "floor(1/x)",
                 "round(x/0)", "ceil(ln(x))", "asin(x)+acos(x)", "sinh(x)/cosh(x)", "log2(x)^x", "abs(x)^-x",
                 "(x-1)/(x-1)", "10^x", "(-x)^x", "atan(1/x)", "tanh(1/x)"]
        xs = [0, -0.0, 1, -1, 0.5, 1e-300, 1e308, -1e308, math.inf, -math.inf, math.nan]
        for expr in exprs:
            fn = plotexpr.compile(expr)
            for x in xs:
                with self.subTest(expr=expr, x=x):
                    self.assertIsInstance(fn(x), float)


class ParseFailureTests(Rejects):
    """app: parse failures (the app returns null; here ValueError)"""

    def message(self, expr):
        with self.assertRaises(ValueError) as caught:
            plotexpr.compile(expr)
        return str(caught.exception)

    def test_a_missing_times_sign_is_named_as_that(self):
        """C340: these were refused as 'unknown function: x' and "unexpected 'x'"."""
        self.assertEqual(self.message("x(x+1)"), "x is the variable, not a function: write x*(...)")
        self.assertEqual(self.message("2*x(x+1)"), "x is the variable, not a function: write x*(...)")
        self.assertEqual(self.message("pi(x)"), "pi is a number, not a function: write pi*(...)")
        self.assertEqual(self.message("e(x)"), "e is a number, not a function: write e*(...)")
        self.assertEqual(self.message("x x"), "a * is missing before 'x': write products with *")
        self.assertEqual(self.message("pi x"), "a * is missing before 'x': write products with *")
        self.assertEqual(self.message("x sin(x)"), "a * is missing before 'sin': write products with *")
        self.assertEqual(self.message("x 2"), "a * is missing before '2': write products with *")
        self.assertEqual(self.message("2 3.5"), "a * is missing before '3.5': write products with *")

    def test_a_power_written_with_two_stars_is_named_as_that(self):
        """C340: this was refused as "unexpected '*'"."""
        for expr in ("x**2", "2**x", "(x+1)**2", "x ** 2", "sin(x)**2"):
            self.assertEqual(self.message(expr), "write a power with ^, not **", expr)

    def test_other_messages_are_as_they_were(self):
        self.assertEqual(self.message("sec(x)"), "unknown function: sec")
        self.assertEqual(self.message("foo(x)"), "unknown function: foo")
        self.assertEqual(self.message("x)"), "unexpected ')'")
        self.assertEqual(self.message("x*/2"), "unexpected '/'")
        self.assertEqual(self.message("*x"), "unexpected '*'")
        self.assertEqual(self.message("2*"), "expression ends too early")
        self.assertEqual(self.message("y"), "unknown name: y (the variable is x; write products with *)")
        self.assertEqual(self.message("sin"), "sin needs brackets, e.g. sin(x)")

    def test_unknown_function(self):
        self.assert_rejected("foo(x)", "sec(x)", "Sin(x)")

    def test_syntax_errors(self):
        self.assert_rejected("", "   ", "x+", "(x+1", "x)", "*x", "2 3", "$#@", "()", "sin()", "1.2.3", "x**2")

    def test_function_name_without_brackets(self):
        self.assert_rejected("sin", "sin x")

    def test_only_the_variable_x(self):
        self.assert_rejected("y", "t+1", "X")

    def test_number_too_large(self):
        self.assert_rejected("1e999")

    def test_not_text(self):
        for bad in (None, 3, ["x"], b"x"):
            with self.assertRaises(ValueError):
                plotexpr.compile(bad)

    def test_message_names_the_problem(self):
        with self.assertRaises(ValueError) as caught:
            plotexpr.compile("2*sec(x)")
        self.assertIn("sec", str(caught.exception))


class SafetyBoundTests(Rejects):
    """app: safety bounds"""

    def test_limits_match_the_app(self):
        self.assertEqual((plotexpr.SRC_MAX, plotexpr.TOKEN_MAX, plotexpr.DEPTH_MAX), (256, 512, 32))

    def test_source_longer_than_the_cap(self):
        self.assert_rejected("x" * 10000, "1+" * 256, "(" * 10000)
        self.assertEqual(at("1+" * 127 + "1", 0), 128)   # 255 characters: allowed
        self.assertEqual(at("1+" * 127 + "11", 0), 138)  # 256 characters: allowed

    def test_deep_nesting(self):
        deep = "(" * 60 + "x" + ")" * 60
        self.assertLess(len(deep), plotexpr.SRC_MAX)
        self.assert_rejected(deep)

    def test_brackets_nest_to_a_real_depth_of_32(self):
        # The app counted five levels per bracket, so only five brackets fitted.
        self.assertEqual(at("(" * 32 + "x" + ")" * 32, 7), 7)
        self.assertEqual(at("sin(cos(tan(abs(sqrt(ln(x))))))", math.e), math.sin(math.cos(math.tan(1))))
        self.assertEqual(at("abs(" * 32 + "x" + ")" * 32, -3), 3)
        self.assertEqual(at("(x+1)^(" * 31 + "1" + ")" * 31, 0), 1)
        self.assert_rejected("(" * 33 + "x" + ")" * 33, "abs(" * 33 + "x" + ")" * 33,
                             "(" * 16 + "sin(" * 17 + "x" + ")" * 33)

    def test_too_deep_says_so(self):
        with self.assertRaises(ValueError) as caught:
            plotexpr.compile("(" * 33 + "x" + ")" * 33)
        self.assertIn("nested more than 32 deep", str(caught.exception))

    def test_depth_is_nesting_not_the_number_of_brackets(self):
        flat = "+".join(["(x)"] * 60)
        self.assertLessEqual(len(flat), plotexpr.SRC_MAX)
        self.assertEqual(at(flat, 1), 60)

    def test_sign_chains_up_to_the_character_cap(self):
        self.assertEqual(at("-" * 27 + "x", 2), -2)
        self.assertEqual(at("-" * 28 + "x", 2), 2)
        self.assertEqual(at("-" * 255 + "x", 2), -2)
        self.assertEqual(at("+-" * 127 + "x", 2), -2)    # 127 minus signs
        self.assertEqual(at("-+" * 126 + "x", 2), 2)
        self.assertEqual(at("-" * 101 + "x^2", 3), -9)    # still -(x^2)
        self.assert_rejected("-" * 256 + "x")             # over the cap

    def test_power_chains_group_to_the_right_up_to_the_character_cap(self):
        self.assertEqual(at("^".join(["1"] * 128), 0), 1)
        self.assertEqual(at("^".join(["2"] * 100), 0), math.inf)
        self.assertEqual(at("2^-3^2", 0), 2 ** -9)
        self.assertEqual(at("2^--3^2", 0), 2 ** 9)
        self.assertEqual(at("-2^-1^-2", 0), -(2 ** -(1 ** -2)))
        self.assertEqual(at("(-2)^3^2", 0), (-2) ** 9)

    def test_worst_case_input_stays_far_from_the_recursion_limit(self):
        worst = ["(" * 32 + "-1^" * 20 + "x" + ")" * 32, "-1^" * 85 + "x", "+".join(["1"] * 128),
                 "(x)" * 85, "sin(" * 32 + "x" + ")" * 32, "(" * 32 + "1+" * 90 + "1" + ")" * 32]
        old = sys.getrecursionlimit()
        sys.setrecursionlimit(len(inspect.stack()) + 400)
        try:
            for expr in worst:
                plotexpr.compile(expr[:plotexpr.SRC_MAX])(0.5)
        finally:
            sys.setrecursionlimit(old)

    def test_long_names_are_cut_in_messages(self):
        with self.assertRaises(ValueError) as caught:
            plotexpr.compile("x" * 200)
        self.assertLess(len(str(caught.exception)), 100)


class NoDynamicCodeTests(Rejects):
    """app: prototype-pollution names and the no-eval gate, in their Python form"""

    def test_python_internals_cannot_be_named(self):
        self.assert_rejected("__import__(x)", "__class__", "eval(x)", "exec(x)", "open(x)", "os(x)",
                             "x.real", "x[0]", "lambda", "constructor(x)", "__proto__(x)")

    def test_module_never_evaluates_text_as_code(self):
        with open(plotexpr.__file__, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        self.assertFalse(names & {"eval", "exec", "__import__", "getattr", "globals", "locals"})
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module)
        self.assertEqual(imported, {"math"})


class StepsAtDecimals(unittest.TestCase):
    """0.6 / 0.2 is 2.9999999999999996 in binary: floor and ceil read it as the 3 it stands for."""

    def test_floor_and_ceil_of_a_whole_number_that_rounding_missed(self):
        for text, x, expected in (("floor(x/0.2)", 0.6, 3), ("floor(x/0.1)", 0.6, 6), ("ceil(5*x)", 0.6, 3),
                                  ("ceil(x/0.1)", 0.7, 7), ("floor(x/0.2)", 0.599, 2), ("ceil(x/0.2)", 0.601, 4),
                                  ("floor(x)", -0.5, -1), ("floor(x/0.2-3)", 0.6, 0), ("ceil(x)", 1e-19, 1),
                                  ("round(x/0.4)", 0.6, 2), ("round(x/0.2)", 0.3, 2),
                                  ("round(x)", 0.499, 0), ("round(x)", -2.5, -2)):
            self.assertEqual(at(text, x), expected, text)


if __name__ == "__main__":
    unittest.main()
