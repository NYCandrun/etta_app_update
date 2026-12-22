"""Tests for tools/build_curriculum.py and the data it ships: the conversion and its
failures on a synthetic source, the placement table rules (closure, capstones,
"except") on a small graph, and the shipped data (a fresh build gives the same
bytes, every id ever shipped is still there with its subject, every placement
outcome is closed under prerequisites)."""

import contextlib
import copy
import importlib.util
import io
import itertools
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _paths  # noqa: E402

sys.path.insert(0, _paths.SCRIPTS_DIR)
from ettalib import constants, curriculum  # noqa: E402


def load_build_tool():
    path = os.path.join(_paths.TOOLS_DIR, "build_curriculum.py")
    spec = importlib.util.spec_from_file_location("build_curriculum", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TOOL = load_build_tool()
SHIPPED_CURRICULUM = os.path.join(_paths.DATA_DIR, "curriculum")


@contextlib.contextmanager
def placement_table(table):
    saved = TOOL.PLACEMENT
    TOOL.PLACEMENT = table
    try:
        yield
    finally:
        TOOL.PLACEMENT = saved


def concept(cid, title, prerequisites=(), kind=None):
    # C315: the build now holds a concept to the authoring conventions, so a concept made
    # here has three objectives and three named mistakes (it had one of each).
    record = {"id": cid, "title": title, "prerequisites": list(prerequisites),
              "learning_objectives": [verb + " " + title for verb in ("Explain", "Apply", "Check")],
              "error_patterns": [slip + "_" + cid for slip in ("mixes_up", "forgets", "misreads")],
              "difficulty_tier": 1}
    if kind:
        record["kind"] = kind
    return record


# A placement table that fits the synthetic source below (one probe per subject).
SYNTHETIC_PLACEMENT = {"ladder": [{"probe": "d00_001", "seed_modules": ["d00_m01"]}],
                       "side": [{"probe": "d0%d_001" % n, "min_rung": 1} for n in range(1, 6)]}


def all_files(root):
    """{relative path: bytes} for every file under `root`."""
    found = {}
    for folder, _, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as handle:
                found[os.path.relpath(path, root)] = handle.read()
    return found


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-build-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def source_dir(self, change=None):
        """A 12-subject source in the plugin's format: one chain of concepts, each
        subject building on the one before; algebra ends with a capstone module and
        trigonometry has a bridge. Source-only fields ("notes") must not reach the data."""
        src = tempfile.mkdtemp(prefix="src-", dir=self.tmp)
        previous = None
        for n, name in enumerate(constants.DOMAIN_ORDER):
            cid = "d%02d_001" % n
            first = dict(concept(cid, "Topic \u03b8 %d" % n, [previous] if previous else []),
                         notes="source only")
            modules = [{"id": "d%02d_m01" % n, "title": "First", "order": 1,
                        "notes": "a remark on the module", "concepts": [first]}]
            if n == 0:
                modules.append({"id": "d00_m02", "title": "Capstone", "order": 2, "concepts": [
                    concept("d00_002", "Algebra Capstone", [cid], kind="capstone")]})
            if n == 1:
                modules[0]["concepts"].append(concept("d01_002", "Bridge", [cid], kind="bridge"))
            data = {"domain": name, "display_name": name.title(), "phase": 1,
                    "description": "About " + name,
                    "prerequisites": [constants.DOMAIN_ORDER[n - 1]] if n else [],
                    "modules": modules,
                    "projects": [{"id": "d%02d_proj_01" % n, "title": "P", "description": "D",
                                  "required_concepts": [cid], "learning_objectives": ["L"]}]}
            if change:
                change(name, data)
            with open(os.path.join(src, name + ".json"), "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
            previous = cid
        with open(os.path.join(src, "curriculum.json"), "w", encoding="utf-8") as handle:
            handle.write("files other than the twelve subjects are ignored")
        return src

    def build(self, src, out=None, notes=None):
        out = out or os.path.join(self.tmp, "data", "curriculum")
        with placement_table(SYNTHETIC_PLACEMENT):
            return TOOL.build(src, out, notes)


# --- the conversion ----------------------------------------------------------------

class Build(TempDirCase):
    def test_build_writes_a_loadable_curriculum(self):
        out = os.path.join(self.tmp, "data", "curriculum")
        written = self.build(self.source_dir(), out)
        data_dir = os.path.join(self.tmp, "data")
        self.assertEqual(sorted(all_files(data_dir)), sorted(
            [os.path.join("curriculum", name + ".json") for name in constants.DOMAIN_ORDER]
            + [os.path.join("curriculum", "index.json"), "placement.json"]))
        self.assertEqual(len(written), 14)
        for path, size in written.items():
            self.assertEqual(os.path.getsize(path), size)

        cur = curriculum.Curriculum(out)
        self.assertEqual(cur.validate(), [])
        self.assertEqual(len(cur.ancestors("d11_001")), 11)
        self.assertEqual(cur.concept("d03_001")["title"], "Topic \u03b8 3")
        self.assertEqual(cur.kind("d00_002"), "capstone")
        self.assertEqual(cur.kind("d01_002"), "bridge")
        self.assertEqual(cur.kind("d01_001"), "concept")
        self.assertEqual(cur.capstone("algebra"), "d00_002")
        self.assertIsNone(cur.capstone("trigonometry"))
        self.assertEqual(cur.domain_prereqs("trigonometry"), ["algebra"])
        self.assertEqual(cur.ids()[:3], ["d00_001", "d00_002", "d01_001"])

        with open(os.path.join(out, "algebra.json"), encoding="utf-8") as handle:
            text = handle.read()
        self.assertNotIn(": ", text.replace("About ", ""))        # minified
        self.assertIn("\u03b8", text)                              # not \u-escaped
        self.assertTrue(text.endswith("}\n"))
        data = json.loads(text)
        self.assertEqual(list(data), ["domain", "display_name", "phase", "description",
                                      "prerequisites", "modules", "projects"])
        self.assertEqual(list(data["modules"][0]), ["id", "title", "order", "concepts"])
        self.assertEqual(list(data["modules"][0]["concepts"][0]),
                         ["id", "title", "prerequisites", "learning_objectives",
                          "error_patterns", "difficulty_tier"])
        self.assertEqual(data["modules"][1]["concepts"][0]["kind"], "capstone")
        self.assertEqual(list(data["projects"][0]),
                         ["id", "title", "description", "required_concepts", "learning_objectives"])

        with open(os.path.join(out, "index.json"), encoding="utf-8") as handle:
            index = json.load(handle)
        self.assertEqual(index["concepts"]["d00_002"]["k"], "capstone")
        self.assertNotIn("k", index["concepts"]["d00_001"])
        self.assertEqual(index["domains"][0]["capstone"], "d00_002")
        self.assertEqual(index["domains"][1]["prerequisites"], ["algebra"])

        with open(os.path.join(data_dir, "placement.json"), encoding="utf-8") as handle:
            self.assertEqual(json.load(handle), SYNTHETIC_PLACEMENT)

    def test_build_is_deterministic(self):
        src = self.source_dir()
        first, second = os.path.join(self.tmp, "a"), os.path.join(self.tmp, "b")
        self.build(src, os.path.join(first, "curriculum"))
        self.build(src, os.path.join(second, "curriculum"))
        self.assertEqual(all_files(first), all_files(second))
        self.build(src, os.path.join(first, "curriculum"))    # over an earlier build
        self.assertEqual(all_files(first), all_files(second))

    def test_fields_the_format_does_not_carry_are_left_out_and_noted(self):
        # C315: this test's source once carried a second such field, "extra", which was left
        # out and noted like "notes". Only the declared source-only names are left out now;
        # any other unknown name stops the build (BuildFailures, a misspelled field name).
        notes = []
        self.build(self.source_dir(), notes=notes)
        text = json.dumps(all_files(os.path.join(self.tmp, "data"))
                          [os.path.join("curriculum", "algebra.json")].decode("utf-8"))
        self.assertNotIn("source only", text)
        self.assertNotIn("a remark on the module", text)
        self.assertNotIn("notes", text)
        self.assertEqual(TOOL.SOURCE_ONLY_FIELDS, ("notes",))
        self.assertEqual([note for note in notes if "does not carry" in note],
                         ["the format does not carry field 'notes'; it was left out"])

    def test_a_null_kind_is_an_ordinary_concept(self):
        def change(name, data):
            if name == "algebra":
                data["modules"][0]["concepts"][0]["kind"] = None
        notes = []
        self.build(self.source_dir(change), notes=notes)
        cur = curriculum.Curriculum(os.path.join(self.tmp, "data", "curriculum"))
        self.assertEqual(cur.kind("d00_001"), "concept")
        self.assertFalse([note for note in notes if "kind" in note])

class BuildFailures(TempDirCase):
    def assert_build_fails(self, change, expected):
        out = os.path.join(self.tmp, "out", "curriculum")
        with self.assertRaises(TOOL.BuildError) as caught:
            self.build(self.source_dir(change), out)
        self.assertTrue(any(expected in p for p in caught.exception.problems),
                        caught.exception.problems)
        self.assertFalse(os.path.exists(os.path.dirname(out)), "a failed build wrote files")

    def test_invalid_curriculum(self):
        def change(name, data):
            if name == "algebra":
                data["modules"][0]["concepts"][0]["difficulty_tier"] = 9
        self.assert_build_fails(change, "difficulty_tier")

    def test_missing_field(self):
        def change(name, data):
            if name == "trigonometry":
                del data["modules"][0]["concepts"][0]["error_patterns"]
        self.assert_build_fails(change, "missing error_patterns")

    def test_missing_subject_prerequisites(self):
        def change(name, data):
            if name == "trigonometry":
                del data["prerequisites"]
        self.assert_build_fails(change, "trigonometry.json is missing prerequisites")

    def test_subject_prerequisite_that_comes_later(self):
        def change(name, data):
            if name == "trigonometry":
                data["prerequisites"] = ["astrophysics"]
        self.assert_build_fails(change, "trigonometry: prerequisite subject astrophysics does not come")

    def test_value_of_the_wrong_kind(self):
        def change(name, data):
            if name == "algebra":
                data["modules"][0]["concepts"][0]["id"] = ["alg_001"]
        self.assert_build_fails(change, "wrong kind")

    def test_modules_listed_out_of_order(self):
        def change(name, data):
            if name == "algebra":
                data["modules"].reverse()
        self.assert_build_fails(change, "d00_m01: module order 1 must be larger than 2 (d00_m02")

    def test_wrong_domain_name(self):
        def change(name, data):
            if name == "precalculus":
                data["domain"] = "algebra"
        self.assert_build_fails(change, "precalculus.json says its domain is")

    def test_unknown_kind(self):
        def change(name, data):
            if name == "trigonometry":
                data["modules"][0]["concepts"][1]["kind"] = "topic"
        self.assert_build_fails(change, "d01_002: kind 'topic' is not")

    def test_two_capstones(self):
        def change(name, data):
            if name == "algebra":
                data["modules"][1]["concepts"].append(
                    concept("d00_003", "Second Capstone", ["d00_001"], kind="capstone"))
        self.assert_build_fails(change, "algebra has 2 capstones (d00_002, d00_003)")

    def test_something_depends_on_a_capstone(self):
        def change(name, data):
            if name == "trigonometry":
                data["modules"][0]["concepts"][0]["prerequisites"].append("d00_002")
        self.assert_build_fails(change, "d01_001: prerequisite d00_002 is a capstone")

    # C315: the build accepted a concept with a misspelled optional field, one meaningless
    # objective, repeated entries or a title another concept of the subject already has.

    def test_a_misspelled_field_name(self):
        # "kynd" was left out with a note nobody saw, and the capstone became an ordinary concept
        def change(name, data):
            if name == "algebra":
                capstone = data["modules"][1]["concepts"][0]
                capstone["kynd"] = capstone.pop("kind")
        self.assert_build_fails(change, "d00_m02 concept d00_002: the format has no field 'kynd'")

    def test_an_unknown_field_on_a_module_a_subject_or_a_project(self):
        for level in ("module", "subject", "project"):
            def change(name, data, level=level):
                if name == "algebra":
                    {"module": data["modules"][0], "subject": data,
                     "project": data["projects"][0]}[level]["remark"] = "x"
            self.assert_build_fails(change, "the format has no field 'remark'")

    def test_a_concept_without_exactly_three_objectives(self):
        for objectives in (["Explain it"], ["One", "Two"], ["One", "Two", "Three", "Four"]):
            def change(name, data, objectives=objectives):
                if name == "algebra":
                    data["modules"][0]["concepts"][0]["learning_objectives"] = objectives
            self.assert_build_fails(change, "d00_001: %d learning objectives; a concept has "
                                            "exactly 3" % len(objectives))

    def test_a_concept_with_fewer_than_three_error_patterns(self):
        def change(name, data):
            if name == "algebra":
                data["modules"][0]["concepts"][0]["error_patterns"] = ["drops_the_sign", "adds_the_bases"]
        self.assert_build_fails(change, "d00_001: 2 error patterns; a concept has at least 3")

    def test_an_error_pattern_that_is_not_lowercase_words_joined_by_underscores(self):
        for pattern in ("Some free text!!", "uses_T_instead_of_T_to_the_fourth", "drops__the_sign",
                        "_drops_the_sign", "drops_the_sign_"):
            def change(name, data, pattern=pattern):
                if name == "algebra":
                    data["modules"][0]["concepts"][0]["error_patterns"][0] = pattern
            self.assert_build_fails(change, "d00_001: error pattern %r is not lowercase words "
                                            "joined by single underscores" % pattern)

    def test_a_repeated_prerequisite_objective_or_error_pattern(self):
        for field, said in (("prerequisites", "prerequisites"),
                            ("learning_objectives", "learning objectives"),
                            ("error_patterns", "error patterns")):
            def change(name, data, field=field):
                if name == "trigonometry":
                    record = data["modules"][0]["concepts"][0]
                    if field == "prerequisites":
                        record[field] = record[field] * 2
                    else:
                        record[field][-1] = record[field][0]
            self.assert_build_fails(change, "d01_001: its %s list " % said)

    def test_two_concepts_of_a_subject_with_the_same_title(self):
        def change(name, data):
            if name == "trigonometry":
                data["modules"][0]["concepts"][1]["title"] = " topic \u03b8 1"
        self.assert_build_fails(change, 'trigonometry: the title "Topic \u03b8 1" is used by '
                                        "d01_001 and d01_002; a title is used once in a subject")

    def test_the_same_title_in_two_subjects_is_allowed(self):
        def change(name, data):
            if name == "trigonometry":
                data["modules"][0]["concepts"][0]["title"] = "Topic \u03b8 0"
        self.build(self.source_dir(change))

    def test_a_subject_whose_concepts_build_on_a_subject_it_does_not_list(self):
        # The subject map, outline and "needs another subject first" read the declared list.
        def change(name, data):
            if name == "precalculus":
                data["prerequisites"] = []          # but its concept builds on trigonometry
        self.assert_build_fails(change, 'precalculus: its concepts build on trigonometry, which its '
                                        '"prerequisites" (none) do not reach')

    def test_a_transitively_reduced_subject_list_is_enough(self):
        def change(name, data):
            if name == "single_variable_calculus":   # lists precalculus, which reaches algebra
                data["modules"][0]["concepts"][0]["prerequisites"].append("d00_001")
        self.build(self.source_dir(change))

    def test_placement_ids_unknown(self):
        out = os.path.join(self.tmp, "out", "curriculum")
        with self.assertRaises(TOOL.BuildError) as caught:
            TOOL.build(self.source_dir(), out)     # the real table, a synthetic source
        self.assertIn("placement: probe alg_010 is not a concept", caught.exception.problems)
        self.assertFalse(os.path.exists(os.path.dirname(out)))

    def test_missing_source_file(self):
        src = self.source_dir()
        os.remove(os.path.join(src, "astrophysics.json"))
        with self.assertRaises(TOOL.BuildError) as caught:
            self.build(src, os.path.join(self.tmp, "out"))
        self.assertIn("astrophysics.json", caught.exception.problems[0])

    def test_main_reports_failure(self):
        src = self.source_dir()
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            code = TOOL.main(["--src", src, "--out", os.path.join(self.tmp, "o", "c")])
        self.assertEqual(code, 1)
        self.assertIn("nothing was written", errors.getvalue())
        self.assertIn("placement: probe alg_010 is not a concept", errors.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "o")))

    def test_main_reports_success(self):
        report = io.StringIO()
        with placement_table(SYNTHETIC_PLACEMENT), contextlib.redirect_stdout(report):
            code = TOOL.main(["--src", self.source_dir(), "--out", os.path.join(self.tmp, "o", "c")])
        self.assertEqual(code, 0)
        self.assertIn("14 concepts (1 bridges, 1 capstones), 12 projects, 12 domains",
                      report.getvalue())
        # C315: "extra" is no longer left out with a note; "notes" is the declared name
        self.assertIn("note: the format does not carry field 'notes'", report.getvalue())


# --- the placement table rules, on a small graph ----------------------------------

def placement_files():
    """A small graph; "a -> b" means b rests on a, and brackets list other prerequisites.
       algebra   alg_m01: alg_001 -> alg_002
                 alg_m02: alg_003 (alg_002) -> alg_004
                 alg_m03: alg_005 (alg_004), alg_006 (alg_001, added later), alg_010 (alg_006)
                 alg_m04: alg_007 (alg_005) -> alg_008
                 alg_m05: alg_009 capstone (alg_008, alg_006)
       trig      trig_m01: trig_001 (alg_003) -> trig_002
       precalc   precalc_m01: precalc_001 (alg_003)"""
    def subject(name, prerequisites, modules):
        return {"domain": name, "display_name": name.title(), "phase": 1, "description": "d",
                "prerequisites": prerequisites, "modules": modules, "projects": []}

    def module(mid, order, *concepts):
        return {"id": mid, "title": "Module %d" % order, "order": order, "concepts": list(concepts)}

    return [
        subject("algebra", [], [
            module("alg_m01", 1, concept("alg_001", "One"), concept("alg_002", "Two", ["alg_001"])),
            module("alg_m02", 2, concept("alg_003", "Three", ["alg_002"]),
                   concept("alg_004", "Four", ["alg_003"])),
            module("alg_m03", 3, concept("alg_005", "Five", ["alg_004"]),
                   concept("alg_006", "Six", ["alg_001"]), concept("alg_010", "Ten", ["alg_006"])),
            module("alg_m04", 4, concept("alg_007", "Seven", ["alg_005"]),
                   concept("alg_008", "Eight", ["alg_007"])),
            module("alg_m05", 5, concept("alg_009", "Capstone", ["alg_008", "alg_006"],
                                         kind="capstone"))]),
        subject("trigonometry", ["algebra"], [
            module("trig_m01", 1, concept("trig_001", "Angles", ["alg_003"]),
                   concept("trig_002", "Sines", ["trig_001"]))]),
        subject("precalculus", ["algebra"], [
            module("precalc_m01", 1, concept("precalc_001", "Pieces", ["alg_003"]))]),
    ]


GOOD_TABLE = {
    "ladder": [{"probe": "alg_002", "seed_modules": ["alg_m01"]},
               {"probe": "alg_004", "seed_modules": ["alg_m02"]},
               {"probe": "alg_005", "seed_modules": ["alg_m03"], "except": ["alg_006", "alg_010"]},
               {"probe": "alg_008", "seed_modules": ["alg_m04"]}],
    "side": [{"probe": "precalc_001", "min_rung": 3, "seed_modules": ["alg_m04"]},
             {"probe": "trig_002", "min_rung": 2}],
}


class PlacementTable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = curriculum.build_index(placement_files())
        assert curriculum.check(cls.index, placement_files()) == []

    def problems(self, change=None):
        table = copy.deepcopy(GOOD_TABLE)
        if change:
            change(table)
        return TOOL.placement_problems(table, self.index)

    def assert_problem(self, change, expected):
        problems = self.problems(change)
        self.assertTrue(any(expected in p for p in problems), problems)
        return problems

    def test_a_table_that_fits(self):
        self.assertEqual(self.problems(), [])

    def test_a_seed_set_that_is_not_closed_names_the_step_the_concept_and_the_prerequisite(self):
        def change(table):
            table["ladder"][0]["seed_modules"].append("alg_m03")
            table["ladder"][0]["except"] = ["alg_006", "alg_010"]
        problems = self.problems(change)
        self.assertEqual(problems, [
            'placement: ladder step 1 (probe alg_002) seeds alg_005 "Five" (in seed module alg_m03) '
            'but not its prerequisite alg_004 "Four" (module alg_m02), which this step does not seed. '
            "Seed alg_m02 in this or an earlier step, or list alg_005 in this step's except"])

    def test_later_steps_count_what_earlier_steps_seed(self):
        def change(table):
            table["ladder"][1]["seed_modules"].append("alg_m04")
        problem = self.assert_problem(change, "ladder step 2 (probe alg_004) seeds alg_007")
        self.assertIn("which neither this step nor ladder step 1 seed", " ".join(problem))

    def test_a_side_probe_counts_only_the_ladder_up_to_its_min_rung(self):
        def change(table):
            table["side"][0]["min_rung"] = 2       # alg_m04 needs alg_005, which step 3 seeds
        self.assert_problem(change, 'side probe precalc_001 (counts from rung 2) seeds alg_007 "Seven" '
                                    '(in seed module alg_m04) but not its prerequisite alg_005 "Five" '
                                    '(module alg_m03), which neither this probe nor ladder steps 1-2 seed')

    def test_except_is_allowed_when_nothing_seeded_depends_on_it(self):
        self.assertEqual(self.problems(), [])     # GOOD_TABLE leaves alg_006 and alg_010 out

    def test_except_with_a_seeded_dependent(self):
        def change(table):
            table["ladder"][2]["except"] = ["alg_006"]          # alg_010 needs it and stays seeded
        problems = self.problems(change)
        self.assertEqual(problems, [
            'placement: ladder step 3 (probe alg_005): except lists alg_006 "Six" (module alg_m03), '
            'but the seeded concept alg_010 "Ten" (module alg_m03) depends on it; an excepted concept '
            "may have no seeded dependent"])

    def test_except_that_a_later_step_needs(self):
        def change(table):
            table["ladder"][3]["seed_modules"].append("alg_m03")
            table["ladder"][3]["except"] = ["alg_010"]
        self.assertEqual(self.problems(change), [])           # step 4 seeds alg_006 itself

        def needs_it(table):
            table["ladder"][3]["seed_modules"].append("alg_m03")
            table["ladder"][3]["except"] = ["alg_006"]
        self.assert_problem(needs_it, "ladder step 4 (probe alg_008): except lists alg_006")

    def test_except_rules(self):
        cases = [
            (["alg_404"], "ladder step 3 (probe alg_005): except lists alg_404, which is not a concept"),
            (["alg_001"], 'except lists alg_001 "One" (module alg_m01), which is not in its seed '
                          "modules (alg_m03)"),
            (["alg_005"], 'except lists alg_005 "Five" (module alg_m03), but the probe is that concept'),
            (["alg_007", "alg_006", "alg_010"], "which is not in its seed modules"),
            ("alg_006", "ladder step 3 (probe alg_005): except must be a list of concept ids"),
        ]
        for excepted, expected in cases:
            def change(table, excepted=excepted):
                table["ladder"][2]["except"] = excepted
            self.assert_problem(change, expected)

        def ancestor(table):
            table["ladder"][3]["seed_modules"] = ["alg_m03", "alg_m04"]
            table["ladder"][3]["except"] = ["alg_005", "alg_006", "alg_010"]
        self.assert_problem(ancestor, 'except lists alg_005 "Five" (module alg_m03), but the probe '
                                      "depends on it")

    def test_a_capstone_is_never_placed(self):
        def module(table):
            table["ladder"][3]["seed_modules"].append("alg_m05")
        self.assert_problem(module, "placement: ladder step 4 (probe alg_008) lists the Capstone module "
                                    "alg_m05, which holds the capstone alg_009")

        def side_module(table):
            table["side"][1]["seed_modules"] = ["alg_m05"]
        self.assert_problem(side_module, "side probe trig_002 lists the Capstone module alg_m05")

        def excepted_still_named(table):
            table["ladder"][3]["seed_modules"].append("alg_m05")
            table["ladder"][3]["except"] = ["alg_009"]
        self.assert_problem(excepted_still_named, "lists the Capstone module alg_m05")

        def probe(table):
            table["ladder"][3]["probe"] = "alg_009"
        self.assert_problem(probe, "ladder step 4 (probe alg_009): the probe is a capstone")

    def test_shape_problems(self):
        def unknown(table):
            table["ladder"][0]["probe"] = "alg_404"
            table["ladder"][1]["seed_modules"] = ["alg_m09"]
            table["side"][0]["seed_modules"] = ["trig_m09"]
            table["side"][1]["min_rung"] = 5
            table["side"][0]["probe"] = "trig_002"
        text = " | ".join(self.problems(unknown))
        self.assertIn("placement: probe alg_404 is not a concept", text)
        self.assertIn("placement: seed module alg_m09 does not exist (ladder step 2 (probe alg_004))", text)
        self.assertIn("placement: seed module trig_m09 does not exist (side probe trig_002)", text)
        self.assertIn("min_rung of trig_002 is outside the ladder", text)
        self.assertIn("listed twice", text)

        for rung in (0, "2", True, None):
            def bad_rung(table, rung=rung):
                table["side"][0]["min_rung"] = rung
            self.assert_problem(bad_rung, "min_rung of precalc_001 is outside the ladder")

        def not_a_list(table):
            table["ladder"][0]["seed_modules"] = "alg_m01"
        self.assert_problem(not_a_list, "ladder step 1 (probe alg_002): seed_modules must be a list")

        def five_probes(table):
            del table["side"][1]
        self.assert_problem(five_probes, "5 probes, but a placement quiz has 6 questions")

        self.assertEqual(TOOL.placement_problems({"ladder": []}, self.index),
                         ['placement: the table needs a "ladder" and a "side" list'])
        self.assertEqual(TOOL.placement_problems({"ladder": ["alg_001"], "side": []}, self.index),
                         ["placement: ladder step 1 is not an object"])

    def test_a_side_probe_without_seed_modules_seeds_its_ancestors(self):
        problems = self.problems(lambda table: table["side"][1].pop("seed_modules", None))
        self.assertEqual(problems, [])


# --- the shipped data ---------------------------------------------------------------

class ShippedData(TempDirCase):
    @classmethod
    def setUpClass(cls):
        cls.cur = curriculum.Curriculum(SHIPPED_CURRICULUM)
        with open(os.path.join(SHIPPED_CURRICULUM, "index.json"), encoding="utf-8") as handle:
            cls.index = json.load(handle)
        with open(os.path.join(_paths.DATA_DIR, "placement.json"), encoding="utf-8") as handle:
            cls.placement = json.load(handle)

    def test_shipped_data_is_exactly_what_the_build_produces(self):
        out = os.path.join(self.tmp, "data", "curriculum")
        report = io.StringIO()
        with contextlib.redirect_stdout(report):
            self.assertEqual(TOOL.main(["--src", _paths.CURRICULUM_SRC_DIR, "--out", out]), 0)
        self.assertIn("%d concepts" % len(self.cur.ids()), report.getvalue())
        fresh, shipped = all_files(os.path.join(self.tmp, "data")), all_files(_paths.DATA_DIR)
        self.assertEqual(sorted(fresh), sorted(shipped),
                         "rebuild the data with tools/build_curriculum.py")
        for relative in sorted(fresh):
            self.assertEqual(fresh[relative], shipped[relative],
                             "%s differs from a fresh build; rebuild it with "
                             "tools/build_curriculum.py, never edit it by hand" % relative)

    def test_nothing_authored_is_lost_between_source_and_data(self):
        for name in constants.DOMAIN_ORDER:
            with open(os.path.join(_paths.CURRICULUM_SRC_DIR, name + ".json"), encoding="utf-8") as fh:
                source = json.load(fh)
            self.assertEqual(self.cur.domain_prereqs(name), source["prerequisites"])
            modules = [m["id"] for m in self.cur.domains()[self.cur.domain_rank(name) - 1]["modules"]]
            self.assertEqual(modules, [m["id"] for m in source["modules"]])
            for module in source["modules"]:
                self.assertEqual(self.cur.module_concepts(module["id"]),
                                 [c["id"] for c in module["concepts"]])
                for original in module["concepts"]:
                    ours = self.cur.concept(original["id"])
                    self.assertEqual(ours["title"], original["title"])
                    self.assertEqual(ours["prerequisites"], original["prerequisites"])
                    self.assertEqual(ours["learning_objectives"], original["learning_objectives"])
                    self.assertEqual(ours["error_patterns"], original["error_patterns"])
                    self.assertEqual(ours["tier"], original["difficulty_tier"])
                    self.assertEqual(ours["kind"], original.get("kind") or "concept")
                    self.assertEqual((ours["module"], ours["domain"]), (module["id"], name))
            for original in source["projects"]:
                ours = self.cur.project(original["id"])
                for field in ("title", "description", "required_concepts", "learning_objectives"):
                    self.assertEqual(ours[field], original[field])

    def test_every_id_ever_shipped_is_still_there_in_the_same_subject(self):
        with open(_paths.LEGACY_IDS, encoding="utf-8") as handle:
            legacy = json.load(handle)
        self.assertTrue(legacy["concepts"] and legacy["projects"])
        projects = self.cur.projects()
        for cid, subject in legacy["concepts"].items():
            self.assertTrue(self.cur.has(cid), "concept %s was shipped before and is missing" % cid)
            self.assertEqual(self.cur.domain(cid), subject, cid)
        for pid, subject in legacy["projects"].items():
            self.assertIn(pid, projects, "project %s was shipped before and is missing" % pid)
            self.assertEqual(projects[pid]["d"], subject, pid)
        # C310: the list must hold every id of the curriculum, or an id added after the list
        # was made could be renamed or removed with no test failing.
        advice = ("a new id: add it to tests/fixtures/legacy_ids.json in the same change; "
                  "never remove or edit a line that is already there")
        self.assertEqual(sorted(set(self.cur.ids()) - set(legacy["concepts"])), [], advice)
        self.assertEqual(sorted(set(projects) - set(legacy["projects"])), [], advice)

    def test_the_curriculum_version_goes_up_when_the_course_changes(self):
        # C314: the course was revised twice after it was first published (33 concepts
        # reworded, four with a new prerequisite) and the version stayed at 4, so no record
        # ever got its "the course changed" line. The hash of each version's course is kept
        # in a fixture, and a change under a version that is already listed fails here.
        with open(_paths.CURRICULUM_RELEASE, encoding="utf-8") as handle:
            versions = json.load(handle)["versions"]
        current = constants.CURRICULUM_VERSION
        now = TOOL.course_hash(SHIPPED_CURRICULUM)
        self.assertEqual(max(int(version) for version in versions), current,
                         "tests/fixtures/curriculum_release.json must list the course hash of "
                         "curriculum version %d, the one in constants.py, as its newest line "
                         "(the hash of the built data is %s)" % (current, now))
        self.assertEqual(
            versions[str(current)], now,
            "the course changed: the built data has course hash %s, and curriculum version %d "
            "is recorded with another. If a release has been published with curriculum version "
            "%d, raise CURRICULUM_VERSION in constants.py, rebuild the data and add a line for "
            "the new version to tests/fixtures/curriculum_release.json (never edit the line of "
            "a published version). If version %d has not been published yet, put the new hash "
            "on its line." % (now, current, current, current))
        self.assertEqual(len(set(versions.values())), len(versions),
                         "two curriculum versions are recorded with the same course; the "
                         "version is raised only when the course changes")

    def test_the_course_hash_is_of_the_subject_files_and_the_placement_table(self):
        # index.json carries the version number and is worked out from the subject files, so
        # the hash must not move with it; it must move with any subject file and the table.
        out = os.path.join(self.tmp, "data", "curriculum")
        shutil.copytree(SHIPPED_CURRICULUM, out)
        shutil.copy(os.path.join(_paths.DATA_DIR, "placement.json"), os.path.join(self.tmp, "data"))
        shipped = TOOL.course_hash(SHIPPED_CURRICULUM)
        self.assertRegex(shipped, "^[0-9a-f]{64}$")
        self.assertEqual(TOOL.course_hash(out), shipped)
        with open(os.path.join(out, "index.json"), "ab") as handle:
            handle.write(b" ")
        self.assertEqual(TOOL.course_hash(out), shipped)
        for changed in (os.path.join(out, "astrophysics.json"),
                        os.path.join(self.tmp, "data", "placement.json")):
            with open(changed, "rb") as handle:
                kept = handle.read()
            with open(changed, "ab") as handle:
                handle.write(b" ")
            self.assertNotEqual(TOOL.course_hash(out), shipped, changed)
            with open(changed, "wb") as handle:
                handle.write(kept)
        self.assertEqual(TOOL.course_hash(out), shipped)

    def test_every_subject_lists_the_subjects_its_concepts_build_on(self):
        self.assertEqual(TOOL.subject_problems(self.index), [])
        for name in constants.DOMAIN_ORDER:
            reach, todo = set(), list(self.cur.domain_prereqs(name))
            while todo:
                other = todo.pop()
                if other not in reach:
                    reach.add(other)
                    todo.extend(self.cur.domain_prereqs(other))
            for cid in self.cur.domain_concepts(name):
                for pre in self.cur.prereqs(cid):
                    other = self.cur.domain(pre)
                    order = constants.DOMAIN_ORDER
                    if order.index(other) < order.index(name):     # a later subject cannot be listed
                        self.assertIn(other, reach, "%s builds on %s (%s)" % (cid, pre, other))
        # Links to a later subject are deliberate and named in the build's notes.
        for note in TOOL.subject_notes(self.index):
            self.assertIn("a later subject", note)

    def test_shipped_placement_is_the_tools_table_and_fits(self):
        self.assertEqual(self.placement, TOOL.PLACEMENT)
        self.assertEqual(TOOL.placement_problems(self.placement, self.index), [])
        probes = [step["probe"] for step in self.placement["ladder"] + self.placement["side"]]
        self.assertEqual(len(probes), constants.QUIZ_KINDS["placement"][0])

    def test_the_precalculus_probe_vouches_for_algebra_functions(self):
        side = {step["probe"]: step for step in self.placement["side"]}
        self.assertIn("alg_m12", side["precalc_001"]["seed_modules"])

    def seeds(self, rung, sides):
        """What placement seeds for a learner who passed `rung` ladder steps and
        the side probes in `sides`, worked out here from the curriculum API."""
        def own(step):
            found = set()
            for module_id in step.get("seed_modules") or []:
                found.update(self.cur.module_concepts(module_id))
            found -= set(step.get("except") or [])
            found.update(self.cur.ancestors(step["probe"]))
            found.add(step["probe"])
            return found
        seeded = set()
        for step in self.placement["ladder"][:rung]:
            seeded |= own(step)
        for step in sides:
            if rung >= step["min_rung"]:
                seeded |= own(step)
        return seeded

    def test_every_placement_outcome_is_closed_and_places_no_capstone(self):
        ladder, side = self.placement["ladder"], self.placement["side"]
        self.assertEqual(self.seeds(0, side), set())
        for rung in range(len(ladder) + 1):
            for n in range(len(side) + 1):
                for sides in itertools.combinations(side, n):
                    seeded = self.seeds(rung, sides)
                    for cid in seeded:
                        self.assertNotEqual(self.cur.kind(cid), "capstone", cid)
                        for pre in self.cur.prereqs(cid):
                            self.assertIn(pre, seeded, "rung %d with %s: %s is placed, its "
                                          "prerequisite %s is not"
                                          % (rung, [s["probe"] for s in sides], cid, pre))

    def test_except_lists_hold_only_concepts_nothing_placed_depends_on(self):
        # Where a step applies (its rung, or its min_rung for a side probe), an excepted
        # concept is not placed and nothing placed rests on it; a later step may place it.
        ladder = self.placement["ladder"]
        applies = [(n, [], step) for n, step in enumerate(ladder, 1)]
        applies += [(step["min_rung"], [step], step) for step in self.placement["side"]]
        for rung, sides, step in applies:
            seeded = self.seeds(rung, sides)
            for cid in step.get("except") or []:
                self.assertIn(self.cur.meta(cid)["module"], step["seed_modules"])
                self.assertNotIn(cid, seeded, step["probe"])
                for dependent in self.cur.dependents(cid):
                    self.assertNotIn(dependent, seeded, "%s needs excepted %s" % (dependent, cid))

    def test_the_probes_are_the_ones_part_one_asked(self):
        # Their ids never change meaning (fixtures/legacy_ids.json), so the placement quiz
        # still tests what it did: linear equations, systems, rational equations, quadratics,
        # then piecewise functions and special angles on the side.
        ladder = [step["probe"] for step in self.placement["ladder"]]
        side = [step["probe"] for step in self.placement["side"]]
        self.assertEqual((ladder, side), (["alg_010", "alg_025", "alg_042", "alg_051"],
                                          ["precalc_001", "trig_007"]))
        with open(_paths.LEGACY_IDS, encoding="utf-8") as handle:
            legacy = json.load(handle)["concepts"]
        for probe in ladder + side:
            self.assertIn(probe, legacy)

    def test_concepts_no_probe_tests_are_never_placed(self):
        everything = self.seeds(len(self.placement["ladder"]), self.placement["side"])
        tested = set()
        for step in self.placement["ladder"] + self.placement["side"]:
            tested |= self.seeds(0, []) | set(self.cur.ancestors(step["probe"])) | {step["probe"]}
            for module_id in step.get("seed_modules") or []:
                tested |= set(self.cur.module_concepts(module_id)) - set(step.get("except") or [])
        self.assertEqual(everything, tested)
        self.assertTrue(set(self.cur.domain_concepts("algebra")) - everything,
                        "some algebra is left for the learner to start on")


if __name__ == "__main__":
    unittest.main()
