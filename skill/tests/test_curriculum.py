"""Tests for ettalib.curriculum, the shipped curriculum data and tools/build_curriculum.py."""

import contextlib
import copy
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
import unittest

SKILL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "etta-tutor")
sys.path.insert(0, os.path.join(SKILL, "scripts"))

from ettalib import constants, curriculum  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402

DATA = os.path.join(SKILL, "data")
OLD_APP_CURRICULUM = "/home/user/etta_app/src-tauri/resources/curriculum"


def load_build_tool():
    path = os.path.join(os.path.dirname(SKILL), "tools", "build_curriculum.py")
    spec = importlib.util.spec_from_file_location("build_curriculum", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def concept(cid, title, prerequisites=()):
    return {"id": cid, "title": title, "prerequisites": list(prerequisites),
            "learning_objectives": ["Explain " + title], "error_patterns": ["mixes_up_" + cid],
            "difficulty_tier": 1}


def tiny_files():
    """A sound two-domain curriculum small enough to reason about by eye:
    alg_001 -> alg_002 -> alg_003 and trig_001 (needs alg_002) -> trig_002."""
    return [
        {"domain": "algebra", "display_name": "Algebra", "phase": 1, "description": "d",
         "modules": [
             {"id": "alg_m01", "title": "Start", "order": 1, "concepts": [
                 concept("alg_001", "Numbers"), concept("alg_002", "Applications", ["alg_001"])]},
             {"id": "alg_m02", "title": "More", "order": 2, "concepts": [
                 concept("alg_003", "Lines", ["alg_002"])]}],
         "projects": [{"id": "alg_proj_01", "title": "Build", "description": "Do it",
                       "required_concepts": ["alg_003"], "learning_objectives": ["Make"]}]},
        {"domain": "trigonometry", "display_name": "Trigonometry", "phase": 1, "description": "d",
         "modules": [
             {"id": "trig_m01", "title": "Angles", "order": 1, "concepts": [
                 concept("trig_001", "Applications", ["alg_002"]),
                 concept("trig_002", "Unit Circle", ["trig_001"])]}],
         "projects": []},
    ]


def problems_after(change):
    """check() on the tiny curriculum after `change(files)` has damaged it."""
    files = tiny_files()
    change(files)
    return curriculum.check(curriculum.build_index(files), files)


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-cur-")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def write_tiny(self):
        files = tiny_files()
        for data in files:
            with open(os.path.join(self.tmp, data["domain"] + ".json"), "w", encoding="utf-8") as fh:
                json.dump(data, fh)
        with open(os.path.join(self.tmp, "index.json"), "w", encoding="utf-8") as fh:
            json.dump(curriculum.build_index(files), fh)
        return curriculum.Curriculum(self.tmp)


class ShippedCurriculum(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cur = curriculum.Curriculum()

    def test_counts(self):
        self.assertEqual(len(self.cur.ids()), 421)
        self.assertEqual(len(set(self.cur.ids())), 421)
        self.assertEqual(len(self.cur.projects()), 38)
        domains = self.cur.domains()
        self.assertEqual([d["domain"] for d in domains], list(constants.DOMAIN_ORDER))
        self.assertEqual([d["rank"] for d in domains], list(range(1, 13)))
        self.assertEqual(sum(d["n_concepts"] for d in domains), 421)
        self.assertEqual(sum(len(d["modules"]) for d in domains), 122)
        for d in domains:
            self.assertEqual(sum(m["n"] for m in d["modules"]), d["n_concepts"])
            self.assertEqual(len(self.cur.domain_concepts(d["domain"])), d["n_concepts"])
            for m in d["modules"]:
                self.assertEqual(len(self.cur.module_concepts(m["id"])), m["n"])

    def test_index_header_matches_constants(self):
        with open(os.path.join(DATA, "curriculum", "index.json"), encoding="utf-8") as fh:
            index = json.load(fh)
        self.assertEqual(index["curriculum_id"], constants.CURRICULUM_ID)
        self.assertEqual(index["version"], constants.CURRICULUM_VERSION)
        self.assertEqual(set(index), {"curriculum_id", "version", "domains", "concepts", "projects"})
        self.assertEqual(set(index["concepts"]["alg_002"]), {"d", "mod", "t", "tier", "pre"})
        self.assertEqual(set(index["projects"]["alg_proj_01"]), {"d", "t", "req"})

    def test_every_id_matches_its_pattern(self):
        for cid in self.cur.ids():
            self.assertRegex(cid, r"^[a-z][a-z0-9]{1,7}_[0-9]{3}$")
        for pid in self.cur.projects():
            self.assertRegex(pid, r"^[a-z][a-z0-9]{1,7}_proj_[0-9]{2}$")

    def test_ids_are_kept_verbatim(self):
        for cid in ("alg_001", "trig_007", "precalc_001", "calc1_010", "mvc_011", "linalg_015",
                    "diffeq_010", "mech_039", "em_012", "thermo_001", "qm_018", "astro_047"):
            self.assertTrue(self.cur.has(cid), cid)
        self.assertFalse(self.cur.has("alg_999"))
        self.assertFalse(self.cur.has(None))
        self.assertFalse(self.cur.has(["alg_001"]))

    def test_validate_is_clean(self):
        self.assertEqual(self.cur.validate(), [])

    def test_single_root(self):
        roots = [cid for cid in self.cur.ids() if not self.cur.prereqs(cid)]
        self.assertEqual(roots, ["alg_001"])
        self.assertEqual(self.cur.ancestors("alg_001"), [])

    def test_ancestors_known_cases(self):
        self.assertEqual(len(self.cur.ancestors("precalc_001")), 13)
        self.assertEqual(len(self.cur.ancestors("astro_001")), 25)
        self.assertEqual(self.cur.ancestors("alg_004"), ["alg_001", "alg_002"])
        self.assertEqual(self.cur.ancestors("alg_006"),
                         ["alg_001", "alg_002", "alg_003", "alg_005"])

    def test_ancestors_are_transitive_ordered_and_exclude_self(self):
        ids = self.cur.ids()
        position = {cid: n for n, cid in enumerate(ids)}
        for cid in ids:
            found = self.cur.ancestors(cid)
            self.assertNotIn(cid, found)
            self.assertEqual(found, sorted(found, key=position.get))
            expected = set()
            for pre in self.cur.prereqs(cid):
                expected.add(pre)
                expected.update(self.cur.ancestors(pre))
            self.assertEqual(set(found), expected, cid)

    def test_every_concept_descends_from_the_root(self):
        for cid in self.cur.ids()[1:]:
            self.assertIn("alg_001", self.cur.ancestors(cid))

    def test_dependents_are_direct_and_mirror_prereqs(self):
        self.assertEqual(self.cur.dependents("alg_001"),
                         ["alg_002", "alg_003", "alg_005", "alg_019"])
        self.assertNotIn("alg_004", self.cur.dependents("alg_001"))  # two steps away
        for cid in self.cur.ids():
            for dependent in self.cur.dependents(cid):
                self.assertIn(cid, self.cur.prereqs(dependent))
            for pre in self.cur.prereqs(cid):
                self.assertIn(cid, self.cur.dependents(pre))

    def test_closure(self):
        algebra = self.cur.closure("algebra")
        self.assertEqual(algebra, set(self.cur.domain_concepts("algebra")))
        self.assertEqual(len(algebra), 56)

        trig = self.cur.closure("trigonometry")
        self.assertTrue(set(self.cur.domain_concepts("trigonometry")) <= trig)
        self.assertEqual(len(trig), 49)
        for cid in trig:
            self.assertTrue(set(self.cur.prereqs(cid)) <= trig)   # closed under prerequisites
            self.assertIn(self.cur.domain(cid), ("algebra", "trigonometry"))

        astro = self.cur.closure("astrophysics")
        self.assertEqual(len(astro), 258)
        self.assertIn("alg_001", astro)
        self.assertEqual(self.cur.closure("no_such_domain"), set())
        self.assertEqual(self.cur.closure(None), set())

    def test_canonical_order_has_no_forward_prerequisite(self):
        seen = set()
        for cid in self.cur.ids():
            for pre in self.cur.prereqs(cid):
                self.assertIn(pre, seen, "%s lists %s before it appears" % (cid, pre))
            seen.add(cid)

    def test_canonical_order_is_domain_then_module_then_file_order(self):
        expected = []
        for d in self.cur.domains():
            self.assertEqual([m["order"] for m in d["modules"]],
                             list(range(1, len(d["modules"]) + 1)))
            for m in d["modules"]:
                expected.extend(self.cur.module_concepts(m["id"]))
        self.assertEqual(self.cur.ids(), expected)
        ranks = [self.cur.domain_rank(cid) for cid in self.cur.ids()]
        self.assertEqual(ranks, sorted(ranks))

    def test_domain_and_rank(self):
        self.assertEqual(self.cur.domain("calc1_010"), "single_variable_calculus")
        self.assertEqual(self.cur.domain_rank("alg_001"), 1)
        self.assertEqual(self.cur.domain_rank("calc1_010"), 4)
        self.assertEqual(self.cur.domain_rank("astrophysics"), 12)
        self.assertEqual(self.cur.domain_rank("nope"), 0)
        self.assertEqual(self.cur.domain_rank(None), 0)

    def test_meta_shape(self):
        self.assertEqual(self.cur.meta("trig_007"), {
            "id": "trig_007", "title": "Trigonometric Functions of Special Angles",
            "domain": "trigonometry", "module": "trig_m02",
            "module_title": "Right Triangle Trigonometry", "tier": 1,
            "prerequisites": ["trig_005", "alg_043"]})

    def test_unknown_concept_raises(self):
        for call in (self.cur.meta, self.cur.concept, self.cur.prereqs, self.cur.dependents,
                     self.cur.ancestors, self.cur.domain):
            with self.assertRaises(EttaError) as caught:
                call("alg_999")
            self.assertEqual(caught.exception.code, "E_UNKNOWN_CONCEPT")
            self.assertTrue(caught.exception.fix)

    def test_concept_opens_only_its_domain_file(self):
        cur = curriculum.Curriculum()
        self.assertEqual(cur.files_read, ["index.json"])
        record = cur.concept("alg_021")
        self.assertEqual(cur.files_read, ["index.json", "algebra.json"])
        self.assertEqual(record["title"], "Slope-Intercept Form")
        self.assertEqual(record["prerequisites"], ["alg_010", "alg_020"])
        self.assertEqual(len(record["learning_objectives"]), 3)
        self.assertIn("confuses_slope_and_y_intercept_in_y_equals_mx_plus_b",
                      record["error_patterns"])
        cur.concept("alg_001")                       # same file: not opened again
        self.assertEqual(cur.files_read, ["index.json", "algebra.json"])
        cur.concept("qm_018")
        self.assertEqual(cur.files_read, ["index.json", "algebra.json", "quantum_mechanics.json"])

    def test_graph_queries_open_no_domain_file(self):
        cur = curriculum.Curriculum()
        cur.ids(), cur.meta("astro_001"), cur.ancestors("astro_047"), cur.dependents("alg_001")
        cur.closure("astrophysics"), cur.outline("algebra"), cur.projects(), cur.domains()
        cur.resolve("The Quadratic Formula")
        self.assertEqual(len(cur.search("of")), 8)     # enough title hits: objectives not read
        self.assertEqual(cur.files_read, ["index.json"])

    def test_every_concept_has_authored_text(self):
        for cid in self.cur.ids():
            record = self.cur.concept(cid)
            self.assertTrue(record["learning_objectives"], cid)
            self.assertTrue(record["error_patterns"], cid)
            self.assertIn(record["tier"], (1, 2, 3, 4, 5))

    def test_returned_values_are_copies(self):
        self.cur.ids().clear()
        self.cur.prereqs("alg_002").clear()
        self.cur.ancestors("alg_006").clear()
        self.cur.dependents("alg_001").clear()
        self.cur.closure("algebra").clear()
        self.cur.meta("alg_002")["prerequisites"].clear()
        self.cur.domains()[0]["modules"].clear()
        self.cur.projects().clear()
        self.cur.concept("alg_002")["learning_objectives"].clear()
        self.assertEqual(len(self.cur.ids()), 421)
        self.assertEqual(self.cur.prereqs("alg_002"), ["alg_001"])
        self.assertEqual(len(self.cur.ancestors("alg_006")), 4)
        self.assertEqual(len(self.cur.dependents("alg_001")), 4)
        self.assertEqual(len(self.cur.closure("algebra")), 56)
        self.assertEqual(len(self.cur.domains()[0]["modules"]), 12)
        self.assertEqual(len(self.cur.projects()), 38)
        self.assertTrue(self.cur.concept("alg_002")["learning_objectives"])

    # --- resolve ---

    def test_resolve_by_id(self):
        self.assertEqual(self.cur.resolve("alg_021"), "alg_021")
        self.assertEqual(self.cur.resolve("  ALG_021 "), "alg_021")

    def test_resolve_by_unique_title(self):
        self.assertEqual(self.cur.resolve("Slope-Intercept Form"), "alg_021")
        self.assertEqual(self.cur.resolve("slope-intercept form"), "alg_021")
        self.assertEqual(self.cur.resolve("slope intercept form"), "alg_021")   # punctuation
        self.assertEqual(self.cur.resolve("quadratic formula"), "alg_049")      # part of a title
        self.assertEqual(self.cur.resolve("Spin-1/2 and the Pauli Matrices"), "qm_018")

    def test_resolve_prefers_the_exact_title(self):
        # Without its "≠" the second title reads the same as the first.
        self.assertEqual(self.cur.resolve("Factoring Trinomials (Leading Coefficient 1)"), "alg_035")
        self.assertEqual(self.cur.resolve("Factoring Trinomials (Leading Coefficient ≠ 1)"), "alg_036")
        self.assertEqual(self.cur.resolve("the chain rule"), "calc1_011")

    def test_resolve_title_containing_a_colon(self):
        self.assertEqual(self.cur.resolve("FTC Part 1: Derivatives of Integrals"), "calc1_027")

    def test_resolve_with_domain_prefix(self):
        self.assertEqual(self.cur.resolve("algebra: Slope of a Line"), "alg_020")
        self.assertEqual(self.cur.resolve("Pre-Calculus: limits at infinity"), "precalc_024")
        self.assertEqual(self.cur.resolve("multivariable calculus: chain rule"), "mvc_011")

    def test_resolve_ambiguous_title_lists_candidates(self):
        with self.assertRaises(EttaError) as caught:
            self.cur.resolve("chain rule")
        error = caught.exception
        self.assertEqual(error.code, "E_AMBIGUOUS_CONCEPT")
        self.assertIn("calc1_011", error.message)
        self.assertIn("mvc_011", error.message)
        self.assertIn("The Chain Rule for Multivariable Functions", error.message)
        self.assertTrue(error.fix)

    def test_resolve_ambiguous_message_is_capped(self):
        with self.assertRaises(EttaError) as caught:
            self.cur.resolve("of")
        self.assertEqual(caught.exception.code, "E_AMBIGUOUS_CONCEPT")
        self.assertIn("more", caught.exception.message)
        self.assertLess(len(caught.exception.message), 1000)

    def test_resolve_matches_whole_words_only(self):
        # "vectors" must not pick up "Eigenvalues and Eigenvectors".
        with self.assertRaises(EttaError) as caught:
            self.cur.resolve("vectors")
        self.assertNotIn("linalg_015", caught.exception.message)

    def test_resolve_unknown(self):
        for text in ("zzzz", "", "   ", None, "alg_999", "nonsense: more nonsense"):
            with self.assertRaises(EttaError) as caught:
                self.cur.resolve(text)
            self.assertEqual(caught.exception.code, "E_UNKNOWN_CONCEPT", text)

    def test_resolve_unknown_suggests_near_matches(self):
        with self.assertRaises(EttaError) as caught:
            self.cur.resolve("eigen")            # not a whole word of any title
        self.assertEqual(caught.exception.code, "E_UNKNOWN_CONCEPT")
        self.assertIn("linalg_015", caught.exception.message)

    # --- search ---

    def test_search_titles(self):
        hits = self.cur.search("SLOPE")
        self.assertEqual([h["id"] for h in hits[:3]], ["alg_020", "alg_021", "alg_022"])
        self.assertEqual(hits[0], {"id": "alg_020", "title": "Slope of a Line", "domain": "algebra"})

    def test_search_needs_every_word(self):
        ids = [h["id"] for h in self.cur.search("rule chain")]
        self.assertEqual(ids[:2], ["calc1_011", "mvc_011"])

    def test_search_title_hits_come_before_objective_hits(self):
        hits = self.cur.search("discriminant")
        self.assertTrue(hits)
        position = {cid: n for n, cid in enumerate(self.cur.ids())}
        in_title = [h for h in hits if "discriminant" in h["title"].lower()]
        self.assertEqual(hits[:len(in_title)], in_title)
        for hit in hits[len(in_title):]:
            text = " ".join(self.cur.concept(hit["id"])["learning_objectives"]).lower()
            self.assertIn("discriminant", text)
        rest = [position[h["id"]] for h in hits[len(in_title):]]
        self.assertEqual(rest, sorted(rest))

    def test_search_objectives_only(self):
        # No title mentions the y-intercept; alg_021's objectives do.
        self.assertFalse([cid for cid in self.cur.ids()
                          if "y-intercept" in self.cur.meta(cid)["title"].lower()])
        self.assertIn("alg_021", [h["id"] for h in self.cur.search("y-intercept")])

    def test_search_domain_and_limit(self):
        hits = self.cur.search("applications", domain="Trigonometry")
        self.assertTrue(hits)
        self.assertEqual(set(h["domain"] for h in hits), {"trigonometry"})
        self.assertEqual(len(self.cur.search("of", limit=3)), 3)
        self.assertEqual(len(self.cur.search("of")), 8)
        self.assertEqual(self.cur.search("of", limit=0), [])
        self.assertEqual(self.cur.search(""), [])
        self.assertEqual(self.cur.search("?!"), [])
        self.assertEqual(self.cur.search("qqqqzzzz"), [])
        with self.assertRaises(EttaError) as caught:
            self.cur.search("slope", domain="geometry")
        self.assertEqual(caught.exception.code, "E_UNKNOWN_DOMAIN")

    # --- outline, domains, projects ---

    def test_outline_whole_domain(self):
        outline = self.cur.outline("algebra")
        self.assertEqual(len(outline), 12)
        self.assertEqual(outline[0]["module"], "alg_m01")
        self.assertEqual(outline[0]["title"], "Numbers and Operations")
        self.assertEqual(outline[0]["concepts"][0],
                         {"id": "alg_001", "title": "Real Number System", "tier": 1})
        listed = [c["id"] for module in outline for c in module["concepts"]]
        self.assertEqual(listed, self.cur.domain_concepts("algebra"))

    def test_outline_one_module(self):
        by_number = self.cur.outline("Algebra", 3)
        self.assertEqual(len(by_number), 1)
        self.assertEqual(by_number[0]["module"], "alg_m03")
        self.assertEqual([c["id"] for c in by_number[0]["concepts"]],
                         ["alg_010", "alg_011", "alg_012", "alg_013", "alg_014"])
        self.assertEqual(self.cur.outline("algebra", "03"), by_number)
        self.assertEqual(self.cur.outline("algebra", "alg_m03"), by_number)

    def test_outline_unknown(self):
        with self.assertRaises(EttaError) as caught:
            self.cur.outline("geometry")
        self.assertEqual(caught.exception.code, "E_UNKNOWN_DOMAIN")
        self.assertIn("algebra", caught.exception.fix)
        for module in (13, 0, "trig_m01"):
            with self.assertRaises(EttaError) as caught:
                self.cur.outline("algebra", module)
            self.assertEqual(caught.exception.code, "E_UNKNOWN_MODULE")

    def test_resolve_domain(self):
        self.assertEqual(self.cur.resolve_domain("precalculus"), "precalculus")
        self.assertEqual(self.cur.resolve_domain("Pre-Calculus"), "precalculus")
        self.assertEqual(self.cur.resolve_domain("single variable calculus"),
                         "single_variable_calculus")
        self.assertEqual(self.cur.resolve_domain("Thermodynamics and Statistical Mechanics"),
                         "thermodynamics")
        for text in ("calculus", "", None):
            with self.assertRaises(EttaError):
                self.cur.resolve_domain(text)

    def test_projects(self):
        projects = self.cur.projects()
        self.assertEqual(projects["alg_proj_01"],
                         {"d": "algebra", "t": "Derive the Quadratic Formula",
                          "req": ["alg_045", "alg_048", "alg_049"]})
        for pid, entry in projects.items():
            self.assertTrue(entry["req"], pid)
            for cid in entry["req"]:
                self.assertTrue(self.cur.has(cid), "%s requires %s" % (pid, cid))

    def test_project_record(self):
        cur = curriculum.Curriculum()
        project = cur.project("alg_proj_01")
        self.assertEqual(cur.files_read, ["index.json", "algebra.json"])
        self.assertEqual(set(project), {"id", "title", "domain", "description",
                                        "required_concepts", "learning_objectives"})
        self.assertEqual(project["domain"], "algebra")
        self.assertEqual(project["required_concepts"], ["alg_045", "alg_048", "alg_049"])
        self.assertTrue(project["description"].startswith("Starting from the general quadratic"))
        self.assertEqual(len(project["learning_objectives"]), 3)
        with self.assertRaises(EttaError) as caught:
            cur.project("alg_proj_99")
        self.assertEqual(caught.exception.code, "E_UNKNOWN_PROJECT")

    def test_default_is_a_cached_singleton(self):
        self.assertIs(curriculum.default(), curriculum.default())
        self.assertEqual(len(curriculum.default().ids()), 421)

    def test_placement_file_refers_to_real_ids(self):
        with open(os.path.join(DATA, "placement.json"), encoding="utf-8") as fh:
            placement = json.load(fh)
        self.assertEqual([step["probe"] for step in placement["ladder"]],
                         ["alg_010", "alg_025", "alg_042", "alg_051"])
        self.assertEqual(placement["side"], [{"probe": "precalc_001", "min_rung": 3},
                                             {"probe": "trig_007", "min_rung": 2}])
        for step in placement["ladder"]:
            self.assertTrue(self.cur.has(step["probe"]))
            for module_id in step["seed_modules"]:
                self.assertTrue(self.cur.module_concepts(module_id), module_id)
        for side in placement["side"]:
            self.assertTrue(self.cur.has(side["probe"]))


class Check(unittest.TestCase):
    """The rules the build enforces, one damaged curriculum at a time."""

    def assert_problem(self, change, expected):
        problems = problems_after(change)
        self.assertTrue(any(expected in p for p in problems), problems)

    def first(self, files):
        return files[0]["modules"][0]["concepts"][0]

    def test_sound_curriculum_has_no_problems(self):
        self.assertEqual(problems_after(lambda files: None), [])

    def test_bad_concept_id(self):
        for bad in ("Alg_001", "alg_01", "alg-001", "a_001", "algebraic1_001", "1alg_001", 7):
            def change(files, bad=bad):
                self.first(files)["id"] = bad
            self.assert_problem(change, "bad concept id")

    def test_duplicate_concept_id(self):
        def change(files):
            files[1]["modules"][0]["concepts"][1]["id"] = "alg_003"
        self.assert_problem(change, "duplicate concept id: alg_003")

    def test_empty_objectives_or_error_patterns(self):
        for field in ("learning_objectives", "error_patterns"):
            for empty in ([], [""], ["ok", "  "], None, "text"):
                def change(files, field=field, empty=empty):
                    self.first(files)[field] = empty
                self.assert_problem(change, "alg_001: %s is empty" % field)

    def test_tier_out_of_range(self):
        for tier in (0, 6, -1, 2.5, "2", None, True):
            def change(files, tier=tier):
                self.first(files)["difficulty_tier"] = tier
            self.assert_problem(change, "difficulty_tier")

    def test_dangling_prerequisite(self):
        def change(files):
            self.first(files)["prerequisites"] = ["alg_777"]
        self.assert_problem(change, "alg_001: prerequisite alg_777 does not exist")

    def test_cycle(self):
        def change(files):
            self.first(files)["prerequisites"] = ["alg_003"]
        problems = problems_after(change)
        cycle = [p for p in problems if "cycle" in p]
        self.assertEqual(len(cycle), 1)
        for cid in ("alg_001", "alg_002", "alg_003"):
            self.assertIn(cid, cycle[0])

    def test_self_prerequisite_is_a_cycle(self):
        def change(files):
            self.first(files)["prerequisites"] = ["alg_001"]
        self.assert_problem(change, "cycle")

    def test_project_problems(self):
        def unknown(files):
            files[0]["projects"][0]["required_concepts"] = ["alg_003", "alg_404"]
        self.assert_problem(unknown, "alg_proj_01: required concept alg_404 does not exist")

        def bad_id(files):
            files[0]["projects"][0]["id"] = "alg_project_1"
        self.assert_problem(bad_id, "bad project id")

        def none_required(files):
            files[0]["projects"][0]["required_concepts"] = []
        self.assert_problem(none_required, "requires no concepts")

        def duplicate(files):
            files[1]["projects"].append(copy.deepcopy(files[0]["projects"][0]))
        self.assert_problem(duplicate, "duplicate project id")

    def test_module_problems(self):
        def bad_id(files):
            files[0]["modules"][0]["id"] = "module one"
        self.assert_problem(bad_id, "bad module id")

        def duplicate(files):
            files[1]["modules"][0]["id"] = "alg_m01"
        self.assert_problem(duplicate, "duplicate module id")

        def out_of_order(files):
            files[0]["modules"][1]["order"] = 1
        self.assert_problem(out_of_order, "module order")

    def test_domain_problems(self):
        def unknown(files):
            files[1]["domain"] = "geometry"
        self.assert_problem(unknown, "domain geometry")

        def out_of_order(files):
            files.reverse()
        self.assert_problem(out_of_order, "out of order")

    def test_stale_index_is_reported(self):
        files = tiny_files()
        index = curriculum.build_index(files)
        index["concepts"]["alg_003"]["pre"] = []
        self.assertEqual(curriculum.check(index, files),
                         ["index.json does not match the domain files; "
                          "rebuild it with tools/build_curriculum.py"])

    def test_cycle_members(self):
        graph = {"a": {"prerequisites": []}, "b": {"prerequisites": ["a", "d"]},
                 "c": {"prerequisites": ["b"]}, "d": {"prerequisites": ["c"]},
                 "e": {"prerequisites": ["a", "a", "missing"]}}
        self.assertEqual(curriculum._cycle_members(graph), ["b", "c", "d"])


class TinyCurriculum(TempDirCase):
    """Curriculum pointed at another data folder, incl. titles shared by two domains."""

    def test_loads_and_validates(self):
        cur = self.write_tiny()
        self.assertEqual(cur.ids(), ["alg_001", "alg_002", "alg_003", "trig_001", "trig_002"])
        self.assertEqual(cur.validate(), [])
        self.assertEqual(cur.ancestors("trig_002"), ["alg_001", "alg_002", "trig_001"])
        self.assertEqual(cur.dependents("alg_002"), ["alg_003", "trig_001"])
        self.assertEqual(cur.closure("trigonometry"),
                         {"alg_001", "alg_002", "trig_001", "trig_002"})
        self.assertEqual(cur.domain_rank("trig_001"), 2)

    def test_same_title_in_two_domains_is_ambiguous(self):
        cur = self.write_tiny()
        with self.assertRaises(EttaError) as caught:
            cur.resolve("applications")
        self.assertEqual(caught.exception.code, "E_AMBIGUOUS_CONCEPT")
        self.assertIn("alg_002", caught.exception.message)
        self.assertIn("trig_001", caught.exception.message)
        self.assertEqual(cur.resolve("trigonometry: Applications"), "trig_001")
        self.assertEqual(cur.resolve("Algebra: applications"), "alg_002")
        self.assertEqual(cur.resolve("unit circle"), "trig_002")

    def test_validate_reports_damage_instead_of_raising(self):
        self.write_tiny()
        path = os.path.join(self.tmp, "trigonometry.json")
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        data["modules"][0]["concepts"][1]["learning_objectives"] = []
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        problems = curriculum.Curriculum(self.tmp).validate()
        self.assertTrue(any("trig_002: learning_objectives is empty" in p for p in problems))

        os.remove(path)
        problems = curriculum.Curriculum(self.tmp).validate()
        self.assertEqual(len(problems), 1)
        self.assertIn("trigonometry.json", problems[0])

    def test_missing_or_broken_index(self):
        with self.assertRaises(EttaError) as caught:
            curriculum.Curriculum(self.tmp)
        self.assertEqual(caught.exception.code, "E_CURRICULUM_DATA")
        self.assertTrue(caught.exception.fix)
        for text in ("{not json", '{"concepts": {}}', "[]",
                     '{"concepts":{"alg_001":{"d":"algebra","mod":"x","t":"T","tier":1,"pre":[]}},'
                     '"domains":[],"projects":{}}'):
            with open(os.path.join(self.tmp, "index.json"), "w", encoding="utf-8") as fh:
                fh.write(text)
            with self.assertRaises(EttaError) as caught:
                curriculum.Curriculum(self.tmp)
            self.assertEqual(caught.exception.code, "E_CURRICULUM_DATA", text)

    def test_missing_domain_file(self):
        cur = self.write_tiny()
        os.remove(os.path.join(self.tmp, "algebra.json"))
        self.assertEqual(cur.meta("alg_001")["title"], "Numbers")   # index is enough
        with self.assertRaises(EttaError) as caught:
            cur.concept("alg_001")
        self.assertEqual(caught.exception.code, "E_CURRICULUM_DATA")


class BuildTool(TempDirCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = load_build_tool()

    def source_dir(self, change=None):
        """A 12-domain source folder in the older app's layout: one concept per
        domain, chained in order, with source-only fields the build must drop."""
        src = os.path.join(self.tmp, "src")
        os.makedirs(src)
        previous = None
        for n, name in enumerate(constants.DOMAIN_ORDER):
            cid = "d%02d_001" % n
            data = {"domain": name, "display_name": name.title(), "phase": 1,
                    "description": "About " + name, "prerequisites": ["dropped"],
                    "modules": [
                        {"id": "d%02d_m02" % n, "title": "Second", "order": 2, "concepts": []},
                        {"id": "d%02d_m01" % n, "title": "First", "order": 1, "extra": True,
                         "concepts": [dict(concept(cid, "Topic θ %d" % n, [previous] if previous else []),
                                           notes="dropped")]}],
                    "projects": [{"id": "d%02d_proj_01" % n, "title": "P", "description": "D",
                                  "required_concepts": [cid], "learning_objectives": ["L"]}]}
            if change:
                change(name, data)
            with open(os.path.join(src, name + ".json"), "w", encoding="utf-8") as fh:
                json.dump(data, fh)
            previous = cid
        with open(os.path.join(src, "curriculum.json"), "w", encoding="utf-8") as fh:
            fh.write("this summary file is ignored")
        return src

    def test_build_writes_a_loadable_curriculum(self):
        out = os.path.join(self.tmp, "data", "curriculum")
        placement = copy.deepcopy(self.tool.PLACEMENT)
        self.tool.PLACEMENT = {"ladder": [{"probe": "d00_001", "seed_modules": ["d00_m01"]}],
                               "side": [{"probe": "d0%d_001" % n, "min_rung": 1} for n in range(1, 6)]}
        try:
            written = self.tool.build(self.source_dir(), out)
        finally:
            self.tool.PLACEMENT = placement
        self.assertEqual(sorted(os.listdir(out)),
                         sorted([name + ".json" for name in constants.DOMAIN_ORDER] + ["index.json"]))
        self.assertTrue(os.path.isfile(os.path.join(self.tmp, "data", "placement.json")))
        self.assertEqual(len(written), 14)
        for path, size in written.items():
            self.assertEqual(os.path.getsize(path), size)

        cur = curriculum.Curriculum(out)
        self.assertEqual(cur.validate(), [])
        self.assertEqual(len(cur.ids()), 12)
        self.assertEqual(len(cur.ancestors("d11_001")), 11)
        self.assertEqual(cur.concept("d03_001")["title"], "Topic θ 3")

        with open(os.path.join(out, "algebra.json"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn(": ", text.replace("About ", ""))        # minified
        self.assertIn("θ", text)                                   # not \u-escaped
        data = json.loads(text)
        self.assertEqual(list(data), ["domain", "display_name", "phase", "description",
                                      "modules", "projects"])
        self.assertEqual([m["id"] for m in data["modules"]], ["d00_m01", "d00_m02"])  # by order
        self.assertEqual(list(data["modules"][0]), ["id", "title", "order", "concepts"])
        self.assertEqual(list(data["modules"][0]["concepts"][0]),
                         ["id", "title", "prerequisites", "learning_objectives",
                          "error_patterns", "difficulty_tier"])
        self.assertEqual(list(data["projects"][0]),
                         ["id", "title", "description", "required_concepts", "learning_objectives"])

    def assert_build_fails(self, change, expected):
        out = os.path.join(self.tmp, "out", "curriculum")
        with self.assertRaises(self.tool.BuildError) as caught:
            self.tool.build(self.source_dir(change), out)
        self.assertTrue(any(expected in p for p in caught.exception.problems),
                        caught.exception.problems)
        self.assertFalse(os.path.exists(os.path.dirname(out)), "a failed build wrote files")

    def test_build_fails_on_invalid_curriculum(self):
        def change(name, data):
            if name == "algebra":
                data["modules"][1]["concepts"][0]["difficulty_tier"] = 9
        self.assert_build_fails(change, "difficulty_tier")

    def test_build_fails_on_missing_field(self):
        def change(name, data):
            if name == "trigonometry":
                del data["modules"][1]["concepts"][0]["error_patterns"]
        self.assert_build_fails(change, "missing error_patterns")

    def test_build_fails_on_value_of_the_wrong_kind(self):
        def change(name, data):
            if name == "algebra":
                data["modules"][1]["concepts"][0]["id"] = ["alg_001"]
        self.assert_build_fails(change, "wrong kind")

    def test_build_fails_on_wrong_domain_name(self):
        def change(name, data):
            if name == "precalculus":
                data["domain"] = "algebra"
        self.assert_build_fails(change, "precalculus.json says its domain is")

    def test_build_fails_when_placement_ids_are_unknown(self):
        # The real ladder (alg_010, ...) does not exist in this synthetic source.
        self.assert_build_fails(None, "placement: probe alg_010 is not a concept")

    def test_build_fails_on_missing_source_file(self):
        src = self.source_dir()
        os.remove(os.path.join(src, "astrophysics.json"))
        with self.assertRaises(self.tool.BuildError) as caught:
            self.tool.build(src, os.path.join(self.tmp, "out"))
        self.assertIn("astrophysics.json", caught.exception.problems[0])

    def test_placement_problems(self):
        index = curriculum.build_index(tiny_files())
        good = {"ladder": [{"probe": "alg_001", "seed_modules": ["alg_m01"]},
                           {"probe": "alg_002", "seed_modules": ["alg_m02"]}],
                "side": [{"probe": "alg_003", "min_rung": 2}, {"probe": "trig_001", "min_rung": 1},
                         {"probe": "trig_002", "min_rung": 1}]}
        only_count = self.tool.placement_problems(good, index)
        self.assertEqual(len(only_count), 1)        # five probes here, a placement quiz has six
        self.assertIn("6 questions", only_count[0])

        bad = copy.deepcopy(good)
        bad["ladder"][0]["probe"] = "alg_404"
        bad["ladder"][1]["seed_modules"] = ["alg_m09"]
        bad["side"][0]["min_rung"] = 3
        bad["side"][1]["probe"] = "trig_002"
        text = " | ".join(self.tool.placement_problems(bad, index))
        self.assertIn("probe alg_404 is not a concept", text)
        self.assertIn("seed module alg_m09 does not exist", text)
        self.assertIn("min_rung of alg_003", text)
        self.assertIn("listed twice", text)

    def test_shipped_placement_fits_the_shipped_curriculum(self):
        with open(os.path.join(DATA, "curriculum", "index.json"), encoding="utf-8") as fh:
            index = json.load(fh)
        with open(os.path.join(DATA, "placement.json"), encoding="utf-8") as fh:
            placement = json.load(fh)
        self.assertEqual(placement, self.tool.PLACEMENT)
        self.assertEqual(self.tool.placement_problems(placement, index), [])

    def test_main_reports_failure(self):
        src = self.source_dir()
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            code = self.tool.main(["--src", src, "--out", os.path.join(self.tmp, "o", "c")])
        self.assertEqual(code, 1)
        self.assertIn("nothing was written", errors.getvalue())
        self.assertIn("placement: probe alg_010 is not a concept", errors.getvalue())
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "o")))

    @unittest.skipUnless(os.path.isdir(OLD_APP_CURRICULUM), "older app's curriculum not present")
    def test_shipped_data_is_exactly_what_the_build_produces(self):
        out = os.path.join(self.tmp, "data", "curriculum")
        report = io.StringIO()
        with contextlib.redirect_stdout(report):
            self.assertEqual(self.tool.main(["--src", OLD_APP_CURRICULUM, "--out", out]), 0)
        self.assertIn("421 concepts, 38 projects, 12 domains", report.getvalue())
        fresh = os.path.join(self.tmp, "data")
        for relative in ["placement.json"] + [os.path.join("curriculum", name)
                                              for name in sorted(os.listdir(out))]:
            with open(os.path.join(fresh, relative), "rb") as fh:
                built = fh.read()
            with open(os.path.join(DATA, relative), "rb") as fh:
                shipped = fh.read()
            self.assertEqual(built, shipped, relative)
        self.assertEqual(sorted(os.listdir(out)), sorted(os.listdir(os.path.join(DATA, "curriculum"))))

    @unittest.skipUnless(os.path.isdir(OLD_APP_CURRICULUM), "older app's curriculum not present")
    def test_nothing_authored_was_lost(self):
        cur = curriculum.Curriculum()
        for name in constants.DOMAIN_ORDER:
            with open(os.path.join(OLD_APP_CURRICULUM, name + ".json"), encoding="utf-8") as fh:
                source = json.load(fh)
            for module in source["modules"]:
                for original in module["concepts"]:
                    ours = cur.concept(original["id"])
                    self.assertEqual(ours["title"], original["title"])
                    self.assertEqual(ours["prerequisites"], original["prerequisites"])
                    self.assertEqual(ours["learning_objectives"], original["learning_objectives"])
                    self.assertEqual(ours["error_patterns"], original["error_patterns"])
                    self.assertEqual(ours["tier"], original["difficulty_tier"])
                    self.assertEqual(ours["module"], module["id"])
                    self.assertEqual(ours["domain"], name)
            for original in source["projects"]:
                ours = cur.project(original["id"])
                for field in ("title", "description", "required_concepts", "learning_objectives"):
                    self.assertEqual(ours[field], original[field])


if __name__ == "__main__":
    unittest.main()
