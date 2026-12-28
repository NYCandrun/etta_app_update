"""Tests for ettalib.curriculum: the API on a small curriculum written to a temporary
folder (known shape, so exact answers), the rules `check` enforces, and properties
of the shipped curriculum (its content is revised over time, so no counts and no
titles are pinned here, only a few error patterns that must not be lost and the
corrections a review made, so that none comes back; see test_curriculum_build.py
for the build tool)."""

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
from ettalib.errors import EttaError  # noqa: E402


# --- a small curriculum with known shape ---------------------------------------------

def concept(cid, title, prerequisites=(), kind=None, objectives=None):
    record = {"id": cid, "title": title, "prerequisites": list(prerequisites),
              "learning_objectives": objectives or ["Explain " + title],
              "error_patterns": ["mixes_up_" + cid], "difficulty_tier": 1}
    if kind:
        record["kind"] = kind
    return record


def small_files():
    """Three subjects. Ids are deliberately not in canonical order: alg_009 sits
    before alg_004 (a topic added to a module later), so id order != position.

    algebra      alg_m01: alg_001 -> alg_002
                 alg_m02: alg_003 (alg_002), alg_009 (alg_002), alg_004 (alg_009)
                 alg_m03: alg_006 capstone (alg_003, alg_004)
    trigonometry trig_m01: trig_001 (alg_002) -> trig_002 -> trig_003 bridge
    calculus     calc1_m01: calc1_001 (trig_001) -> calc1_002 -> calc1_003, calc1_004;
                            calc1_005 (alg_003)
    """
    return [
        {"domain": "algebra", "display_name": "Algebra", "phase": 1, "description": "d",
         "prerequisites": [],
         "modules": [
             {"id": "alg_m01", "title": "Numbers and Operations", "order": 1, "concepts": [
                 concept("alg_001", "Real Numbers"),
                 concept("alg_002", "Order of Operations", ["alg_001"],
                         objectives=["Use applications of the order of operations",
                                     "Evaluate nested brackets"])]},
             {"id": "alg_m02", "title": "Lines and Factoring", "order": 2, "concepts": [
                 concept("alg_003", "Slope-Intercept Form", ["alg_002"],
                         objectives=["Identify the y-intercept of a line"]),
                 concept("alg_009", "Factoring Trinomials (Leading Coefficient 1)", ["alg_002"]),
                 concept("alg_004", "Factoring Trinomials (Leading Coefficient \u2260 1)",
                         ["alg_009"])]},
             {"id": "alg_m03", "title": "Capstone", "order": 3, "concepts": [
                 concept("alg_006", "Algebra Capstone", ["alg_003", "alg_004"], kind="capstone")]}],
         "projects": [{"id": "alg_proj_01", "title": "Build a Model", "description": "Model a line",
                       "required_concepts": ["alg_003", "alg_004"],
                       "learning_objectives": ["Model", "Check"]}]},
        {"domain": "trigonometry", "display_name": "Trigonometry", "phase": 1, "description": "d",
         "prerequisites": ["algebra"],
         "modules": [
             {"id": "trig_m01", "title": "Angles", "order": 1, "concepts": [
                 concept("trig_001", "Applications", ["alg_002"]),
                 concept("trig_002", "Vectors in the Plane", ["trig_001"]),
                 concept("trig_003", "Error Analysis", ["trig_002"], kind="bridge")]}],
         "projects": []},
        {"domain": "single_variable_calculus", "display_name": "Single-Variable Calculus",
         "phase": 2, "description": "d", "prerequisites": ["algebra", "trigonometry"],
         "modules": [
             {"id": "calc1_m01", "title": "Limits", "order": 1, "concepts": [
                 concept("calc1_001", "Applications", ["trig_001"]),
                 concept("calc1_002", "The Chain Rule", ["calc1_001"]),
                 concept("calc1_003", "FTC Part 1: Derivatives of Integrals", ["calc1_002"]),
                 concept("calc1_004", "The Chain Rule for Multivariable Functions", ["calc1_002"]),
                 concept("calc1_005", "Eigenvalues and Eigenvectors", ["alg_003"])]}],
         "projects": [{"id": "calc1_proj_01", "title": "Rates", "description": "Chain it",
                       "required_concepts": ["calc1_002", "trig_002"],
                       "learning_objectives": ["Differentiate"]}]},
    ]


SMALL_IDS = ["alg_001", "alg_002", "alg_003", "alg_009", "alg_004", "alg_006",
             "trig_001", "trig_002", "trig_003",
             "calc1_001", "calc1_002", "calc1_003", "calc1_004", "calc1_005"]


def problems_after(change):
    """check() on the small curriculum after `change(files)` has damaged it."""
    files = small_files()
    change(files)
    return curriculum.check(curriculum.build_index(files), files)


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="etta-cur-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.data_dir = os.path.join(self.tmp, "data", "curriculum")

    def write_small(self, files=None):
        files = files or small_files()
        os.makedirs(self.data_dir, exist_ok=True)
        for data in files:
            with open(os.path.join(self.data_dir, data["domain"] + ".json"), "w",
                      encoding="utf-8") as handle:
                json.dump(data, handle)
        with open(os.path.join(self.data_dir, "index.json"), "w", encoding="utf-8") as handle:
            json.dump(curriculum.build_index(files), handle)
        return curriculum.Curriculum(self.data_dir)


# --- the API, on the small curriculum ---------------------------------------------------

class SmallCurriculum(TempDirCase):
    def setUp(self):
        super().setUp()
        self.cur = self.write_small()

    def test_ids_and_position_follow_canonical_order_not_id_order(self):
        self.assertEqual(self.cur.ids(), SMALL_IDS)
        self.assertNotEqual(self.cur.ids(), sorted(self.cur.ids()))
        self.assertEqual([self.cur.position(cid) for cid in SMALL_IDS], list(range(len(SMALL_IDS))))
        self.assertLess(self.cur.position("alg_009"), self.cur.position("alg_004"))
        self.assertEqual(sorted(["alg_004", "trig_001", "alg_009"], key=self.cur.position),
                         ["alg_009", "alg_004", "trig_001"])

    def test_position_of_an_unknown_id_sorts_last(self):
        for unknown in ("alg_999", "", None, ["alg_001"]):
            self.assertEqual(self.cur.position(unknown), len(SMALL_IDS))
        ordered = sorted(["alg_999", "calc1_005", "alg_001"], key=self.cur.position)
        self.assertEqual(ordered, ["alg_001", "calc1_005", "alg_999"])

    def test_has(self):
        self.assertTrue(self.cur.has("alg_009"))
        for value in ("alg_999", None, ["alg_001"], 7):
            self.assertFalse(self.cur.has(value))

    def test_meta_shape(self):
        self.assertEqual(self.cur.meta("alg_004"), {
            "id": "alg_004", "title": "Factoring Trinomials (Leading Coefficient \u2260 1)",
            "domain": "algebra", "module": "alg_m02", "module_title": "Lines and Factoring",
            "tier": 1, "kind": "concept", "prerequisites": ["alg_009"]})
        self.assertEqual(self.cur.meta("alg_006")["kind"], "capstone")
        self.assertEqual(self.cur.meta("trig_003")["kind"], "bridge")

    def test_kind(self):
        kinds = {cid: self.cur.kind(cid) for cid in SMALL_IDS}
        self.assertEqual(kinds["alg_006"], "capstone")
        self.assertEqual(kinds["trig_003"], "bridge")
        self.assertEqual(set(cid for cid, kind in kinds.items() if kind == "concept"),
                         set(SMALL_IDS) - {"alg_006", "trig_003"})

    def test_capstone(self):
        self.assertEqual(self.cur.capstone("algebra"), "alg_006")
        self.assertIsNone(self.cur.capstone("trigonometry"))
        self.assertIsNone(self.cur.capstone("single_variable_calculus"))
        for unknown in ("geometry", None, "Algebra"):
            self.assertIsNone(self.cur.capstone(unknown))

    def test_domain_prereqs(self):
        self.assertEqual(self.cur.domain_prereqs("algebra"), [])
        self.assertEqual(self.cur.domain_prereqs("trigonometry"), ["algebra"])
        self.assertEqual(self.cur.domain_prereqs("single_variable_calculus"),
                         ["algebra", "trigonometry"])
        self.assertEqual(self.cur.domain_prereqs("geometry"), [])
        self.assertEqual(self.cur.domain_prereqs(None), [])
        self.cur.domain_prereqs("trigonometry").clear()          # a copy
        self.assertEqual(self.cur.domain_prereqs("trigonometry"), ["algebra"])

    def test_domains_carry_prerequisites_and_capstone(self):
        domains = self.cur.domains()
        self.assertEqual([d["domain"] for d in domains],
                         ["algebra", "trigonometry", "single_variable_calculus"])
        self.assertEqual([d["rank"] for d in domains], [1, 2, 4])
        self.assertEqual([d["capstone"] for d in domains], ["alg_006", None, None])
        self.assertEqual([d["prerequisites"] for d in domains],
                         [[], ["algebra"], ["algebra", "trigonometry"]])
        self.assertEqual([m["n"] for m in domains[0]["modules"]], [2, 3, 1])

    def test_unknown_concept_raises(self):
        for call in (self.cur.meta, self.cur.concept, self.cur.prereqs, self.cur.dependents,
                     self.cur.ancestors, self.cur.domain, self.cur.kind):
            with self.assertRaises(EttaError) as caught:
                call("alg_999")
            self.assertEqual(caught.exception.code, "E_UNKNOWN_CONCEPT")
            self.assertTrue(caught.exception.fix)

    def test_prereqs_dependents_ancestors(self):
        self.assertEqual(self.cur.prereqs("alg_004"), ["alg_009"])
        self.assertEqual(self.cur.dependents("alg_002"), ["alg_003", "alg_009", "trig_001"])
        self.assertNotIn("alg_004", self.cur.dependents("alg_002"))          # two steps away
        self.assertEqual(self.cur.ancestors("alg_006"),
                         ["alg_001", "alg_002", "alg_003", "alg_009", "alg_004"])   # canonical order
        self.assertEqual(self.cur.ancestors("calc1_004"),
                         ["alg_001", "alg_002", "trig_001", "calc1_001", "calc1_002"])
        self.assertEqual(self.cur.ancestors("alg_001"), [])

    def test_domain_and_rank(self):
        self.assertEqual(self.cur.domain("calc1_003"), "single_variable_calculus")
        self.assertEqual(self.cur.domain_rank("alg_001"), 1)
        self.assertEqual(self.cur.domain_rank("calc1_001"), 4)
        self.assertEqual(self.cur.domain_rank("astrophysics"), 12)
        self.assertEqual(self.cur.domain_rank("nope"), 0)
        self.assertEqual(self.cur.domain_rank(None), 0)

    def test_module_and_domain_concepts_and_closure(self):
        self.assertEqual(self.cur.module_concepts("alg_m02"), ["alg_003", "alg_009", "alg_004"])
        self.assertEqual(self.cur.module_concepts("nope"), [])
        self.assertEqual(self.cur.domain_concepts("trigonometry"), ["trig_001", "trig_002", "trig_003"])
        self.assertEqual(self.cur.domain_concepts("nope"), [])
        self.assertEqual(self.cur.closure("trigonometry"),
                         {"alg_001", "alg_002", "trig_001", "trig_002", "trig_003"})
        self.assertEqual(self.cur.closure("no_such_domain"), set())
        self.assertEqual(self.cur.closure(None), set())

    def test_concept_opens_only_its_domain_file(self):
        cur = curriculum.Curriculum(self.data_dir)
        self.assertEqual(cur.files_read, ["index.json"])
        record = cur.concept("alg_003")
        self.assertEqual(cur.files_read, ["index.json", "algebra.json"])
        self.assertEqual(record["kind"], "concept")
        self.assertEqual(record["learning_objectives"], ["Identify the y-intercept of a line"])
        self.assertEqual(record["error_patterns"], ["mixes_up_alg_003"])
        self.assertEqual(cur.concept("alg_006")["kind"], "capstone")      # same file: not reopened
        self.assertEqual(cur.files_read, ["index.json", "algebra.json"])
        cur.concept("trig_003")
        self.assertEqual(cur.files_read, ["index.json", "algebra.json", "trigonometry.json"])

    def test_graph_queries_open_no_domain_file(self):
        cur = curriculum.Curriculum(self.data_dir)
        cur.ids(), cur.meta("calc1_005"), cur.ancestors("calc1_004"), cur.dependents("alg_001")
        cur.closure("single_variable_calculus"), cur.outline("algebra"), cur.projects(), cur.domains()
        cur.kind("alg_006"), cur.capstone("algebra"), cur.position("trig_003")
        cur.domain_prereqs("trigonometry"), cur.resolve("Slope-Intercept Form")
        self.assertEqual(len(cur.search("chain", limit=2)), 2)     # enough title hits
        self.assertEqual(cur.files_read, ["index.json"])

    def test_outline(self):
        outline = self.cur.outline("algebra")
        self.assertEqual([m["module"] for m in outline], ["alg_m01", "alg_m02", "alg_m03"])
        self.assertEqual(outline[0]["title"], "Numbers and Operations")
        self.assertEqual(outline[0]["concepts"][0],
                         {"id": "alg_001", "title": "Real Numbers", "tier": 1, "kind": "concept"})
        self.assertEqual(outline[2]["concepts"][0]["kind"], "capstone")
        listed = [c["id"] for module in outline for c in module["concepts"]]
        self.assertEqual(listed, self.cur.domain_concepts("algebra"))

        by_number = self.cur.outline("Algebra", 2)
        self.assertEqual(len(by_number), 1)
        self.assertEqual([c["id"] for c in by_number[0]["concepts"]], ["alg_003", "alg_009", "alg_004"])
        self.assertEqual(self.cur.outline("algebra", "02"), by_number)
        self.assertEqual(self.cur.outline("algebra", "alg_m02"), by_number)
        self.assertEqual(self.cur.outline("Trigonometry")[0]["concepts"][2]["kind"], "bridge")

    def test_outline_unknown(self):
        with self.assertRaises(EttaError) as caught:
            self.cur.outline("geometry")
        self.assertEqual(caught.exception.code, "E_UNKNOWN_DOMAIN")
        self.assertIn("algebra", caught.exception.fix)
        for module in (4, 0, "trig_m01"):
            with self.assertRaises(EttaError) as caught:
                self.cur.outline("algebra", module)
            self.assertEqual(caught.exception.code, "E_UNKNOWN_MODULE")

    def test_resolve_domain(self):
        self.assertEqual(self.cur.resolve_domain("trigonometry"), "trigonometry")
        self.assertEqual(self.cur.resolve_domain("single variable calculus"), "single_variable_calculus")
        self.assertEqual(self.cur.resolve_domain("Single-Variable Calculus"), "single_variable_calculus")
        for text in ("calculus", "", None):
            with self.assertRaises(EttaError):
                self.cur.resolve_domain(text)

    # --- resolve ---

    def test_resolve_by_id(self):
        self.assertEqual(self.cur.resolve("alg_009"), "alg_009")
        self.assertEqual(self.cur.resolve("  ALG_009 "), "alg_009")

    def test_resolve_by_title(self):
        self.assertEqual(self.cur.resolve("Slope-Intercept Form"), "alg_003")
        self.assertEqual(self.cur.resolve("slope-intercept form"), "alg_003")
        self.assertEqual(self.cur.resolve("slope intercept form"), "alg_003")    # punctuation
        self.assertEqual(self.cur.resolve("intercept form"), "alg_003")          # part of a title
        self.assertEqual(self.cur.resolve("the chain rule"), "calc1_002")        # exact beats part

    def test_resolve_prefers_the_exact_title(self):
        # Without its "\u2260" the second title reads the same as the first.
        self.assertEqual(self.cur.resolve("Factoring Trinomials (Leading Coefficient 1)"), "alg_009")
        self.assertEqual(self.cur.resolve("Factoring Trinomials (Leading Coefficient \u2260 1)"),
                         "alg_004")

    def test_resolve_title_containing_a_colon(self):
        self.assertEqual(self.cur.resolve("FTC Part 1: Derivatives of Integrals"), "calc1_003")

    def test_resolve_with_domain_prefix(self):
        self.assertEqual(self.cur.resolve("trigonometry: Applications"), "trig_001")
        self.assertEqual(self.cur.resolve("Single-Variable Calculus: applications"), "calc1_001")

    def test_resolve_ambiguous_title_lists_candidates(self):
        for text in ("applications", "chain rule"):
            with self.assertRaises(EttaError) as caught:
                self.cur.resolve(text)
            self.assertEqual(caught.exception.code, "E_AMBIGUOUS_CONCEPT")
            self.assertTrue(caught.exception.fix)
        self.assertIn("calc1_002", caught.exception.message)
        self.assertIn("calc1_004", caught.exception.message)
        self.assertIn("The Chain Rule for Multivariable Functions", caught.exception.message)

    def test_resolve_matches_whole_words_only(self):
        # "vectors" is part of one title and must not pick up "Eigenvalues and Eigenvectors".
        self.assertEqual(self.cur.resolve("vectors"), "trig_002")
        self.assertEqual(self.cur.resolve("eigenvectors"), "calc1_005")

    def test_resolve_unknown(self):
        for text in ("zzzz", "", "   ", None, "alg_999", "nonsense: more nonsense"):
            with self.assertRaises(EttaError) as caught:
                self.cur.resolve(text)
            self.assertEqual(caught.exception.code, "E_UNKNOWN_CONCEPT", text)

    def test_resolve_unknown_suggests_near_matches(self):
        with self.assertRaises(EttaError) as caught:
            self.cur.resolve("eigen")            # not a whole word of any title
        self.assertIn("calc1_005", caught.exception.message)

    # --- search ---

    def test_search_titles(self):
        hits = self.cur.search("FACTORING")
        self.assertEqual([h["id"] for h in hits], ["alg_009", "alg_004"])     # canonical order
        self.assertEqual(self.cur.search("slope")[0],
                         {"id": "alg_003", "title": "Slope-Intercept Form", "domain": "algebra"})

    def test_search_needs_every_word(self):
        self.assertEqual([h["id"] for h in self.cur.search("rule chain")], ["calc1_002", "calc1_004"])

    def test_search_title_hits_come_before_objective_hits(self):
        ids = [h["id"] for h in self.cur.search("applications")]
        self.assertEqual(ids, ["trig_001", "calc1_001", "alg_002"])

    def test_search_objectives_only(self):
        self.assertEqual([h["id"] for h in self.cur.search("y-intercept")], ["alg_003"])

    def test_search_domain_and_limit(self):
        hits = self.cur.search("applications", domain="Trigonometry")
        self.assertEqual([h["id"] for h in hits], ["trig_001"])
        self.assertEqual(len(self.cur.search("applications", limit=1)), 1)
        self.assertEqual(self.cur.search("applications", limit=0), [])
        for text in ("", "?!", "qqqqzzzz"):
            self.assertEqual(self.cur.search(text), [])
        with self.assertRaises(EttaError) as caught:
            self.cur.search("slope", domain="geometry")
        self.assertEqual(caught.exception.code, "E_UNKNOWN_DOMAIN")

    # --- projects, copies ---

    def test_projects(self):
        self.assertEqual(self.cur.projects(), {
            "alg_proj_01": {"d": "algebra", "t": "Build a Model", "req": ["alg_003", "alg_004"]},
            "calc1_proj_01": {"d": "single_variable_calculus", "t": "Rates",
                              "req": ["calc1_002", "trig_002"]}})

    def test_project_record(self):
        cur = curriculum.Curriculum(self.data_dir)
        project = cur.project("alg_proj_01")
        self.assertEqual(cur.files_read, ["index.json", "algebra.json"])
        self.assertEqual(project, {"id": "alg_proj_01", "title": "Build a Model", "domain": "algebra",
                                   "description": "Model a line",
                                   "required_concepts": ["alg_003", "alg_004"],
                                   "learning_objectives": ["Model", "Check"]})
        for unknown in ("alg_proj_99", None):
            with self.assertRaises(EttaError) as caught:
                cur.project(unknown)
            self.assertEqual(caught.exception.code, "E_UNKNOWN_PROJECT")

    def test_returned_values_are_copies(self):
        self.cur.ids().clear()
        self.cur.prereqs("alg_004").clear()
        self.cur.ancestors("alg_006").clear()
        self.cur.dependents("alg_002").clear()
        self.cur.closure("trigonometry").clear()
        self.cur.meta("alg_004")["prerequisites"].clear()
        self.cur.domains()[0]["modules"].clear()
        self.cur.domains()[1]["prerequisites"].clear()
        self.cur.projects().clear()
        self.cur.concept("alg_002")["learning_objectives"].clear()
        self.cur.outline("algebra")[0]["concepts"].clear()
        self.assertEqual(self.cur.ids(), SMALL_IDS)
        self.assertEqual(self.cur.prereqs("alg_004"), ["alg_009"])
        self.assertEqual(len(self.cur.ancestors("alg_006")), 5)
        self.assertEqual(len(self.cur.dependents("alg_002")), 3)
        self.assertEqual(len(self.cur.closure("trigonometry")), 5)
        self.assertEqual(len(self.cur.domains()[0]["modules"]), 3)
        self.assertEqual(self.cur.domains()[1]["prerequisites"], ["algebra"])
        self.assertEqual(len(self.cur.projects()), 2)
        self.assertTrue(self.cur.concept("alg_002")["learning_objectives"])
        self.assertEqual(len(self.cur.outline("algebra")[0]["concepts"]), 2)

    def test_validate(self):
        self.assertEqual(self.cur.validate(), [])


class DataFolder(TempDirCase):
    """Curriculum pointed at a damaged, older or partial data folder."""

    def test_validate_reports_damage_instead_of_raising(self):
        self.write_small()
        path = os.path.join(self.data_dir, "trigonometry.json")
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        data["modules"][0]["concepts"][1]["learning_objectives"] = []
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)
        problems = curriculum.Curriculum(self.data_dir).validate()
        self.assertTrue(any("trig_002: learning_objectives is empty" in p for p in problems))

        os.remove(path)
        problems = curriculum.Curriculum(self.data_dir).validate()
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
            with open(os.path.join(self.tmp, "index.json"), "w", encoding="utf-8") as handle:
                handle.write(text)
            with self.assertRaises(EttaError) as caught:
                curriculum.Curriculum(self.tmp)
            self.assertEqual(caught.exception.code, "E_CURRICULUM_DATA", text)

    def test_missing_domain_file(self):
        cur = self.write_small()
        os.remove(os.path.join(self.data_dir, "algebra.json"))
        self.assertEqual(cur.meta("alg_001")["title"], "Real Numbers")   # index is enough
        with self.assertRaises(EttaError) as caught:
            cur.concept("alg_001")
        self.assertEqual(caught.exception.code, "E_CURRICULUM_DATA")

    def test_an_index_written_before_kinds_still_loads(self):
        # Part 1 data: no "k", no subject "prerequisites" or "capstone".
        files = small_files()
        for data in files:
            del data["prerequisites"]
            for module in data["modules"]:
                for record in module["concepts"]:
                    record.pop("kind", None)
        cur = self.write_small(files)
        index_path = os.path.join(self.data_dir, "index.json")
        with open(index_path, encoding="utf-8") as handle:
            index = json.load(handle)
        for domain in index["domains"]:
            del domain["prerequisites"], domain["capstone"]
        with open(index_path, "w", encoding="utf-8") as handle:
            json.dump(index, handle)
        cur = curriculum.Curriculum(self.data_dir)
        self.assertEqual(cur.kind("alg_006"), "concept")
        self.assertIsNone(cur.capstone("algebra"))
        self.assertEqual(cur.domain_prereqs("trigonometry"), [])
        self.assertEqual(cur.meta("alg_001")["kind"], "concept")

    def test_capstone_found_from_the_kinds_when_the_index_does_not_name_it(self):
        self.write_small()
        index_path = os.path.join(self.data_dir, "index.json")
        with open(index_path, encoding="utf-8") as handle:
            index = json.load(handle)
        for domain in index["domains"]:
            del domain["capstone"]
        with open(index_path, "w", encoding="utf-8") as handle:
            json.dump(index, handle)
        self.assertEqual(curriculum.Curriculum(self.data_dir).capstone("algebra"), "alg_006")


# --- the rules check() enforces ------------------------------------------------------

class Check(unittest.TestCase):
    """The rules the build and `curriculum validate` enforce, one damage at a time."""

    def assert_problem(self, change, expected):
        problems = problems_after(change)
        self.assertTrue(any(expected in p for p in problems), problems)

    def first(self, files):
        return files[0]["modules"][0]["concepts"][0]

    def test_sound_curriculum_has_no_problems(self):
        self.assertEqual(problems_after(lambda files: None), [])

    def test_index_carries_kinds_subjects_and_capstones(self):
        index = curriculum.build_index(small_files())
        self.assertEqual(index["concepts"]["alg_006"]["k"], "capstone")
        self.assertEqual(index["concepts"]["trig_003"]["k"], "bridge")
        self.assertNotIn("k", index["concepts"]["alg_001"])          # omitted when ordinary
        self.assertEqual(set(index["concepts"]["alg_001"]), {"d", "mod", "t", "tier", "pre"})
        self.assertEqual([d["capstone"] for d in index["domains"]], ["alg_006", None, None])
        self.assertEqual(index["domains"][2]["prerequisites"], ["algebra", "trigonometry"])
        self.assertEqual((index["curriculum_id"], index["version"]),
                         (constants.CURRICULUM_ID, constants.CURRICULUM_VERSION))

    def test_files_without_subject_prerequisites_are_still_sound(self):
        def change(files):
            for data in files:
                del data["prerequisites"]
        self.assertEqual(problems_after(change), [])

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

    def test_empty_title(self):
        def change(files):
            self.first(files)["title"] = "  "
        self.assert_problem(change, "alg_001: title is empty")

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
        cycle = [p for p in problems_after(change) if "cycle" in p]
        self.assertEqual(len(cycle), 1)
        for cid in ("alg_001", "alg_002", "alg_003"):
            self.assertIn(cid, cycle[0])

    def test_self_prerequisite_is_a_cycle(self):
        def change(files):
            self.first(files)["prerequisites"] = ["alg_001"]
        self.assert_problem(change, "cycle")

    def test_kind_values(self):
        for bad in ("topic", "concept", "Capstone", "", 1, ["bridge"]):
            def change(files, bad=bad):
                self.first(files)["kind"] = bad
            self.assert_problem(change, 'alg_001: kind %r is not "bridge" or "capstone"' % (bad,))

        def null(files):
            self.first(files)["kind"] = None       # same as leaving it out
        self.assertEqual(problems_after(null), [])

    def test_at_most_one_capstone_per_subject(self):
        def change(files):
            self.first(files)["kind"] = "capstone"
        problems = problems_after(change)
        self.assertIn("algebra has 2 capstones (alg_001, alg_006); a subject has at most one", problems)

        def other_subjects(files):
            files[1]["modules"][0]["concepts"][2]["kind"] = "capstone"
            files[2]["modules"][0]["concepts"][4]["kind"] = "capstone"
        self.assertEqual(problems_after(other_subjects), [])     # one each is fine

    def test_nothing_depends_on_a_capstone(self):
        def change(files):
            files[2]["modules"][0]["concepts"][4]["prerequisites"].append("alg_006")
        self.assert_problem(change, "calc1_005: prerequisite alg_006 is a capstone; "
                                    "nothing may depend on a capstone")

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
            files[1]["projects"].append(dict(files[0]["projects"][0]))
        self.assert_problem(duplicate, "duplicate project id")

    def test_module_problems(self):
        def bad_id(files):
            files[0]["modules"][0]["id"] = "module one"
        self.assert_problem(bad_id, "bad module id")

        def duplicate(files):
            files[1]["modules"][0]["id"] = "alg_m01"
        self.assert_problem(duplicate, "duplicate module id: alg_m01")

        def same_order(files):
            files[0]["modules"][1]["order"] = 1
        self.assert_problem(same_order, "alg_m02: module order 1 must be larger than 1 (alg_m01")

        def listed_out_of_order(files):
            files[0]["modules"].reverse()
        self.assert_problem(listed_out_of_order, "list the modules in increasing order")

        def not_a_number(files):
            files[0]["modules"][0]["order"] = "1"
        self.assert_problem(not_a_number, "alg_m01: module order '1' must be a whole number")

    def test_domain_problems(self):
        def unknown(files):
            files[1]["domain"] = "geometry"
        self.assert_problem(unknown, "domain geometry")

        def out_of_order(files):
            files.reverse()
        self.assert_problem(out_of_order, "out of order")

    def test_subject_prerequisites(self):
        def change(files, value, index=1):
            files[index]["prerequisites"] = value
        cases = [
            (["algebra", "algebra"], "trigonometry: prerequisite subject algebra is listed twice"),
            (["geometry"], "trigonometry: prerequisite subject 'geometry' is not a subject"),
            (["trigonometry"], "trigonometry: prerequisite subject trigonometry does not come before it"),
            (["single_variable_calculus"], "prerequisite subject single_variable_calculus does not come"),
            ("algebra", "trigonometry: prerequisites must be a list of subject names"),
            ([["algebra"]], "trigonometry: prerequisites must be a list of subject names"),
        ]
        for value, expected in cases:
            self.assert_problem(lambda files, value=value: change(files, value), expected)

    def test_stale_index_is_reported(self):
        files = small_files()
        for damage in (lambda index: index["concepts"]["alg_004"].update(pre=[]),
                       lambda index: index["concepts"]["alg_006"].pop("k"),
                       lambda index: index["domains"][0].update(capstone=None),
                       lambda index: index["domains"][1].update(prerequisites=[])):
            index = curriculum.build_index(files)
            damage(index)
            self.assertEqual(curriculum.check(index, files),
                             ["index.json does not match the domain files; "
                              "rebuild it with tools/build_curriculum.py"])

    def test_cycle_members(self):
        graph = {"a": {"prerequisites": []}, "b": {"prerequisites": ["a", "d"]},
                 "c": {"prerequisites": ["b"]}, "d": {"prerequisites": ["c"]},
                 "e": {"prerequisites": ["a", "a", "missing"]}}
        self.assertEqual(curriculum._cycle_members(graph), ["b", "c", "d"])


# --- the shipped curriculum: properties, never counts or titles ----------------------

class TheBeforeATitle(unittest.TestCase):
    """C440: 92 concept titles begin with "The" ("The Unit Circle"), and a message that
    wrote "the %s test-out" read "the The Unit Circle test-out". Every message that puts
    "the" before a title asks curriculum.the, which gives the title's own article up."""

    def test_a_title_with_its_own_article_gets_one(self):
        self.assertEqual(curriculum.the("The Unit Circle test-out"), "the Unit Circle test-out")
        self.assertEqual(curriculum.the("The Pythagorean Theorem and Similar Triangles quiz of 2026-12-20"),
                         "the Pythagorean Theorem and Similar Triangles quiz of 2026-12-20")
        self.assertEqual(curriculum.the("the Chain Rule"), "the Chain Rule")

    def test_any_other_title_is_as_it_was(self):
        for named in ("Trigonometry Capstone test-out", "Real Number System quiz of 2026-12-21",
                      "Mixed review of 2026-12-21", "Thermodynamics Capstone test-out", "Theorems of Calculus",
                      "Then and Now", "earlier quiz of an earlier day"):
            self.assertEqual(curriculum.the(named), "the " + named)

    def test_the_shipped_titles_that_need_it(self):
        cur = curriculum.Curriculum(os.path.join(_paths.DATA_DIR, "curriculum"))
        titles = [cur.meta(cid)["title"] for cid in cur.ids()]
        with_article = [title for title in titles if title.split(" ")[0].lower() in ("the", "a", "an")]
        self.assertGreater(len(with_article), 50)
        self.assertEqual({title.split(" ")[0] for title in with_article}, {"The"},
                         "a title that begins with another article: teach curriculum.the about it")
        for title in with_article:
            self.assertNotIn("the the", curriculum.the(title + " test-out").lower())

    def test_no_message_writes_the_article_before_a_title_itself(self):
        # The four ways the six messages wrote it. A new message that names a quiz or a
        # test-out after "the" asks curriculum.the, as these now do.
        for module, written in (("quizflow", "as the %s."), ("quizflow", "from the %s"),
                                ("quizflow", "the %s test-out"), ("brief", "the %s test-out")):
            with open(os.path.join(_paths.SCRIPTS_DIR, "ettalib", module + ".py"), encoding="utf-8") as handle:
                self.assertNotIn(written, handle.read(), module)


class ShippedCurriculum(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cur = curriculum.Curriculum(os.path.join(_paths.DATA_DIR, "curriculum"))
        cls.ids = cls.cur.ids()
        with open(os.path.join(_paths.DATA_DIR, "curriculum", "index.json"), encoding="utf-8") as fh:
            cls.index = json.load(fh)

    def test_validate_is_clean(self):
        self.assertEqual(self.cur.validate(), [])

    def test_data_says_which_curriculum_it_is(self):
        self.assertEqual((self.cur.curriculum_id, self.cur.version),
                         (constants.CURRICULUM_ID, constants.CURRICULUM_VERSION))

    def test_index_header_and_shape(self):
        self.assertEqual(set(self.index), {"curriculum_id", "version", "domains", "concepts", "projects"})
        self.assertEqual(self.index["curriculum_id"], constants.CURRICULUM_ID)
        self.assertEqual(self.index["version"], constants.CURRICULUM_VERSION)
        for cid, entry in self.index["concepts"].items():
            self.assertTrue({"d", "mod", "t", "tier", "pre"} <= set(entry) <= {"d", "mod", "t", "tier",
                                                                               "pre", "k"}, cid)
            if "k" in entry:
                self.assertIn(entry["k"], ("bridge", "capstone"), cid)
        for domain in self.index["domains"]:
            self.assertEqual(set(domain), {"domain", "display_name", "phase", "rank", "n_concepts",
                                           "prerequisites", "capstone", "modules"})
        for pid, entry in self.index["projects"].items():
            self.assertEqual(set(entry), {"d", "t", "req"}, pid)

    def test_counts_agree_with_each_other(self):
        self.assertTrue(self.ids)
        self.assertEqual(len(set(self.ids)), len(self.ids))
        domains = self.cur.domains()
        self.assertEqual([d["domain"] for d in domains], list(constants.DOMAIN_ORDER))
        self.assertEqual([d["rank"] for d in domains], list(range(1, len(constants.DOMAIN_ORDER) + 1)))
        self.assertEqual(sum(d["n_concepts"] for d in domains), len(self.ids))
        for d in domains:
            self.assertEqual(sum(m["n"] for m in d["modules"]), d["n_concepts"])
            self.assertEqual(len(self.cur.domain_concepts(d["domain"])), d["n_concepts"])
            for m in d["modules"]:
                self.assertEqual(len(self.cur.module_concepts(m["id"])), m["n"])
                self.assertTrue(m["n"], m["id"])

    def test_every_id_matches_its_pattern(self):
        for cid in self.ids:
            self.assertRegex(cid, r"^[a-z][a-z0-9]{1,7}_[0-9]{3}$")
        for pid in self.cur.projects():
            self.assertRegex(pid, r"^[a-z][a-z0-9]{1,7}_proj_[0-9]{2}$")

    def test_canonical_order_is_domain_then_module_then_file_order(self):
        expected = []
        for d in self.cur.domains():
            orders = [m["order"] for m in d["modules"]]
            self.assertEqual(orders, sorted(set(orders)), d["domain"])
            for m in d["modules"]:
                expected.extend(self.cur.module_concepts(m["id"]))
        self.assertEqual(self.ids, expected)
        ranks = [self.cur.domain_rank(cid) for cid in self.ids]
        self.assertEqual(ranks, sorted(ranks))

    def test_position_is_the_place_in_canonical_order(self):
        self.assertEqual([self.cur.position(cid) for cid in self.ids], list(range(len(self.ids))))
        self.assertEqual(self.cur.position("zz_999"), len(self.ids))

    def test_canonical_order_has_no_forward_prerequisite_inside_a_subject(self):
        # The whole curriculum taken in order never asks for something not yet met, except
        # where a concept deliberately builds on a LATER subject (thermodynamics' quantum
        # statistics on quantum mechanics): it waits, locked, until that subject is reached.
        order = list(constants.DOMAIN_ORDER)
        seen = set()
        for cid in self.ids:
            for pre in self.cur.prereqs(cid):
                if pre in seen:
                    continue
                self.assertGreater(order.index(self.cur.domain(pre)), order.index(self.cur.domain(cid)),
                                   "%s lists %s, which comes after it in its own or an earlier subject"
                                   % (cid, pre))
            seen.add(cid)

    def test_ancestors_are_transitive_ordered_and_exclude_self(self):
        for cid in self.ids:
            found = self.cur.ancestors(cid)
            self.assertNotIn(cid, found)
            self.assertEqual(found, sorted(found, key=self.cur.position))
            expected = set()
            for pre in self.cur.prereqs(cid):
                expected.add(pre)
                expected.update(self.cur.ancestors(pre))
            self.assertEqual(set(found), expected, cid)

    def test_dependents_mirror_prereqs(self):
        for cid in self.ids:
            for dependent in self.cur.dependents(cid):
                self.assertIn(cid, self.cur.prereqs(dependent))
            for pre in self.cur.prereqs(cid):
                self.assertIn(cid, self.cur.dependents(pre))

    def test_closure_is_closed_under_prerequisites(self):
        for domain in constants.DOMAIN_ORDER:
            members = self.cur.closure(domain)
            self.assertTrue(set(self.cur.domain_concepts(domain)) <= members)
            for cid in members:
                self.assertTrue(set(self.cur.prereqs(cid)) <= members, cid)
        self.assertEqual(self.cur.closure(constants.DOMAIN_ORDER[0]),
                         set(self.cur.domain_concepts(constants.DOMAIN_ORDER[0])))

    def test_kinds_and_capstones(self):
        capstones = {}
        for cid in self.ids:
            kind = self.cur.kind(cid)
            self.assertIn(kind, ("concept", "bridge", "capstone"))
            self.assertEqual(self.cur.meta(cid)["kind"], kind)
            if kind == "capstone":
                capstones.setdefault(self.cur.domain(cid), []).append(cid)
                self.assertEqual(self.cur.dependents(cid), [], "%s is a capstone" % cid)
        for domain in constants.DOMAIN_ORDER:
            found = capstones.get(domain, [])
            self.assertLessEqual(len(found), 1, domain)
            self.assertEqual(self.cur.capstone(domain), found[0] if found else None)
        for domain in constants.DOMAIN_ORDER:
            for module in self.cur.outline(domain):
                for row in module["concepts"]:
                    self.assertEqual(row["kind"], self.cur.kind(row["id"]))

    def test_every_capstone_rests_on_its_whole_subject(self):
        # The tutor is told a capstone "opens only when the whole subject is held"
        # (references/teaching.md), and a concept opens on its own prerequisites. So every
        # other concept of the subject must lie behind the capstone, a new one included
        # (docs/CURRICULUM-AUTHORING.md, "Kind").
        for domain in constants.DOMAIN_ORDER:
            capstone = self.cur.capstone(domain)
            self.assertIsNotNone(capstone, domain)
            behind = set(self.cur.ancestors(capstone))
            self.assertEqual([cid for cid in self.cur.domain_concepts(domain)
                              if cid != capstone and cid not in behind], [], capstone)

    def test_subjects_build_only_on_earlier_subjects(self):
        for entry in self.cur.domains():
            prereqs = self.cur.domain_prereqs(entry["domain"])
            self.assertEqual(prereqs, entry["prerequisites"])
            self.assertEqual(len(set(prereqs)), len(prereqs))
            for other in prereqs:
                self.assertLess(self.cur.domain_rank(other), entry["rank"], entry["domain"])

    def test_every_concept_has_authored_text(self):
        for cid in self.ids:
            record = self.cur.concept(cid)
            self.assertTrue(record["title"].strip(), cid)
            self.assertTrue(record["learning_objectives"], cid)
            self.assertTrue(record["error_patterns"], cid)
            self.assertIn(record["tier"], (1, 2, 3, 4, 5))

    def test_error_patterns_added_after_the_teaching_test_are_still_listed(self):
        # Simulated learners made these mistakes and the tutor had no label to name them
        # with. A rebuild from an older source must not quietly drop them again.
        added = {"alg_001": "thinks_the_rationals_sit_inside_the_irrationals",
                 "alg_032": "leaves_out_one_product_when_expanding_multi_term_brackets",
                 "alg_049": "uses_b_instead_of_negative_b_in_the_numerator"}
        for cid, label in added.items():
            self.assertIn(label, self.cur.concept(cid)["error_patterns"], cid)

    def test_the_chain_rule_rests_on_the_trigonometric_derivatives_it_uses(self):
        # C112: the chain rule, implicit differentiation and derivatives of inverse functions
        # all differentiate trigonometric functions in their objectives, and each opened
        # without "Derivatives of Trigonometric Functions" being held.
        self.assertIn("calc1_010", self.cur.prereqs("calc1_011"))
        for cid in ("calc1_011", "calc1_012", "calc1_013"):
            self.assertIn("calc1_010", self.cur.ancestors(cid), cid)

    def test_no_named_mistake_is_the_correct_method(self):
        # C114: four concepts listed correct mathematics as a common mistake, and the tutor is
        # told to warn learners off the listed mistakes. For an orthogonal matrix the inverse
        # is the transpose; the point may be put in before solving for dy/dx; the square root
        # of a product of positive factors is the product of their square roots; and -b does
        # stand in the numerator, outside the radical. Each was replaced by a real slip.
        was_correct = {"alg_049": "places_negative_b_only_in_numerator_not_under_radical",
                       "linalg_022": "writes_q_inverse_instead_of_q_transpose_for_orthogonal_matrix",
                       "trig_024": "takes_square_root_of_each_factor_separately_in_herons_formula",
                       "calc1_012": "substitutes_point_before_solving_for_dy_dx"}
        now = {"alg_049": "drops_plus_or_minus_and_reports_only_one_root",
               "linalg_022": "lists_eigenvalues_in_d_in_a_different_order_from_their_eigenvectors_in_q",
               "trig_024": "forgets_the_square_root_in_herons_formula",
               "calc1_012": "substitutes_the_point_before_differentiating"}
        for cid, label in was_correct.items():
            patterns = self.cur.concept(cid)["error_patterns"]
            self.assertNotIn(label, patterns, cid)
            self.assertIn(now[cid], patterns, cid)
            self.assertGreaterEqual(len(patterns), 4, cid)
        # Found by reading the labels of the same shapes ("instead of", "before", "only") once
        # more: in a projection the squared norm is an inner product, so "divides by the inner
        # product" was the right method; and in the fourth quadrant the reference angle is
        # found by subtracting from 360.
        self.assert_reworded([
            ("linalg_020", "divides_by_inner_product_instead_of_squared_norm_in_projection",
             "divides_by_the_norm_instead_of_the_squared_norm_in_projection"),
            ("trig_003", "computes_reference_angle_by_subtracting_from_360_instead_of_180",
             "subtracts_a_second_quadrant_angle_from_360_instead_of_180_for_its_reference_angle")])

    def test_a_named_mistake_names_what_the_learner_did(self):
        # C116: these said only that the learner "makes errors" in a step, or did it
        # "incorrectly", which gives the tutor nothing to build a wrong option or a diagnosis
        # from. Each now names one slip that gives a wrong answer.
        reworded = [
            ("precalc_021", "makes_error_completing_the_square_with_leading_coefficient_not_one",
             "adds_the_square_constant_to_the_other_side_without_the_factored_out_coefficient"),
            ("calc1_033", "makes_error_in_back_substitution_triangle",
             "labels_the_wrong_side_as_the_hypotenuse_in_the_back_substitution_triangle"),
            ("diffeq_020", "makes_algebraic_error_solving_for_y_of_s",
             "moves_initial_condition_terms_across_without_changing_sign_when_solving_for_y_of_s"),
            ("thermo_001", "makes_errors_converting_celsius_to_fahrenheit",
             "adds_32_before_multiplying_by_nine_fifths_when_converting_celsius_to_fahrenheit"),
            ("thermo_018", "makes_errors_in_energy_level_spacing_for_two_state_system",
             "takes_the_two_state_paramagnet_level_spacing_as_mu_b_instead_of_two_mu_b"),
            ("alg_024", "graphs_one_equation_incorrectly_leading_to_wrong_intersection",
             "plots_the_slope_as_run_over_rise_when_graphing_one_of_the_lines"),
            ("alg_036", "groups_incorrectly_after_splitting_middle_term",
             "keeps_the_signs_inside_the_second_group_when_factoring_out_a_negative"),
            ("alg_039", "factors_incorrectly_before_canceling",
             "factors_a_difference_of_squares_as_a_squared_binomial_before_canceling"),
            ("mech_012", "reads_force_time_graph_area_incorrectly",
             "counts_area_below_the_time_axis_as_positive_impulse_on_a_force_time_graph"),
            ("diffeq_019", "performs_partial_fractions_incorrectly_in_s_domain",
             "uses_a_constant_numerator_over_an_irreducible_quadratic_factor_in_partial_fractions"),
            ("diffeq_020", "incorrectly_expresses_piecewise_function_in_terms_of_unit_steps",
             "adds_each_new_piece_with_its_unit_step_without_subtracting_the_piece_it_replaces"),
            ("precalc_024", "incorrectly_simplifies_radical_expressions_when_dividing_by_x",
             "replaces_the_square_root_of_x_squared_by_x_when_x_goes_to_negative_infinity"),
            ("calc1_024", "uses_power_rule_exponent_adjustment_in_reverse_incorrectly",
             "multiplies_by_the_new_exponent_instead_of_dividing_by_it_in_the_reverse_power_rule"),
            ("calc1_041", "squares_derivative_incorrectly_in_arc_length_formula",
             "squares_a_sum_term_by_term_when_squaring_the_derivative_in_arc_length"),
            ("calc1_061", "simplifies_ratio_of_factorials_incorrectly",
             "treats_2n_factorial_as_two_times_n_factorial_when_simplifying_the_ratio"),
            ("calc1_048", "uses_center_of_series_incorrectly_in_ratio_test",
             "centers_the_interval_of_convergence_at_zero_instead_of_at_the_series_center"),
            ("calc1_062", "cycles_powers_of_i_incorrectly_when_splitting_the_series",
             "takes_i_squared_as_plus_one_when_splitting_the_series_into_real_and_imaginary_parts"),
            ("trig_024", "computes_semi_perimeter_incorrectly_in_herons_formula",
             "uses_the_full_perimeter_instead_of_half_of_it_in_herons_formula")]
        self.assert_reworded(reworded)

    def test_a_named_mistake_is_written_in_lowercase_words(self):
        # C317: a symbol flattened into a name read ambiguously ("a_T", "kT", "f_F"). Each
        # is now said in words, and every label is lowercase words joined by underscores.
        reworded = [
            ("astro_005", "uses_T_instead_of_T_to_the_fourth_in_stefan_boltzmann_law",
             "uses_temperature_to_the_first_power_instead_of_the_fourth_in_stefan_boltzmann_law"),
            ("astro_054", "expects_ionization_only_when_kT_approaches_the_ionization_energy",
             "expects_ionization_only_when_the_thermal_energy_kt_approaches_the_ionization_energy"),
            ("mvc_042", "subtracts_a_T_from_the_magnitude_of_a_instead_of_using_quadrature",
             "subtracts_tangential_acceleration_from_total_acceleration_instead_of_using_quadrature"),
            ("mvc_024", "draws_the_vector_F_of_P_from_the_origin_instead_of_from_P",
             "draws_each_field_vector_from_the_origin_instead_of_from_its_own_point"),
            ("mvc_040", "drops_the_grad_f_dot_F_term_in_divergence_of_f_F",
             "drops_the_gradient_dot_field_term_in_the_divergence_of_a_scalar_times_a_vector_field"),
            ("qm_015", "confuses_radial_wavefunction_R_with_reduced_u_equals_rR",
             "confuses_the_radial_wavefunction_with_the_reduced_one_that_is_r_times_it"),
            ("qm_016", "confuses_L_squared_eigenvalue_l_squared_with_l_times_l_plus_one",
             "takes_the_angular_momentum_squared_eigenvalue_as_l_squared_instead_of_l_times_l_plus_one"),
            ("qm_016", "thinks_all_components_of_L_can_be_simultaneously_determined",
             "thinks_all_components_of_angular_momentum_can_be_simultaneously_determined"),
            ("thermo_016", "writes_temperature_as_dS_dU_instead_of_its_reciprocal",
             "writes_temperature_as_the_energy_derivative_of_entropy_instead_of_its_reciprocal")]
        self.assert_reworded(reworded)
        for cid in self.ids:
            for label in self.cur.concept(cid)["error_patterns"]:
                self.assertRegex(label, r"^[a-z0-9]+(_[a-z0-9]+)*$", cid)

    def test_two_quantum_objectives_no_longer_reach_ahead(self):
        # C113: qm_013 asked for commutators of the angular momentum operator, which qm_016
        # introduces (and qm_016 rests on qm_013, so no prerequisite could mend it); qm_040
        # gave the density of states "for spin-1/2 particles", and spin is taught in qm_018,
        # which rests on qm_040. Both objectives were reworded.
        self.assertIn("qm_013", self.cur.ancestors("qm_016"))
        self.assertIn("qm_040", self.cur.ancestors("qm_018"))
        commutators = self.cur.concept("qm_013")["learning_objectives"][1]
        self.assertIn("position, momentum and the Hamiltonian", commutators)
        self.assertNotIn("L\u0302", commutators)
        states = self.cur.concept("qm_040")["learning_objectives"][1]
        self.assertNotIn("spin-\u00bd particles", states)
        # for one spin state: half of the form that carries the factor 2 for spin
        self.assertIn("for one spin state, g(E) = (V/4\u03c0\u00b2)(2m/\u210f\u00b2)^(3/2) \u221aE", states)

    def test_the_curvature_tensors_are_read_where_the_field_equations_need_them(self):
        # C115: the third objective of astro_061 held the geodesic derivation and the meaning
        # of two curvature tensors. It now asks for the derivation only; reading the Riemann
        # and Ricci tensors as tidal divergence moved to astro_032, its only dependent.
        self.assertEqual(self.cur.dependents("astro_061"), ["astro_032"])
        geodesics = self.cur.concept("astro_061")["learning_objectives"]
        self.assertEqual(geodesics[2], "Derive the geodesic equation from extremal proper time")
        self.assertFalse([text for text in geodesics if "Riemann" in text or "Ricci" in text])
        field_equations = self.cur.concept("astro_032")["learning_objectives"]
        self.assertEqual(len(field_equations), 3)
        self.assertIn("Interpret the Riemann tensor and its contraction, the Ricci tensor, as "
                      "measures of the tidal divergence of nearby geodesics", field_equations[0])
        self.assertIn("Einstein's field equations", field_equations[0])

    def test_a_concept_rests_on_what_its_objectives_use(self):
        # A learner on a direct route meets only what lies behind the target, so a topic that an
        # objective uses and no prerequisite reaches is never taught to them at all: domains were
        # asked for in interval notation without inequalities, stable equilibrium and saddle points
        # without the derivative tests, a wire's magnetic force without electric current, and
        # partial fractions and critical points without two equations in two unknowns.
        for cid, needed, target in (
                ("alg_053", "alg_015", "trigonometry"),
                ("mech_010", "calc1_021", "classical_mechanics"),
                ("thermo_014", "calc1_019", "thermodynamics"),
                ("em_011", "em_009", "quantum_mechanics"),
                ("mvc_014", "calc1_021", "multivariable_calculus"),
                ("mvc_014", "alg_026", "multivariable_calculus"),
                ("calc1_034", "alg_026", "single_variable_calculus")):
            self.assertIn(needed, self.cur.prereqs(cid), cid)
            route = self.cur.closure(target)
            self.assertIn(cid, route, target)
            self.assertIn(needed, route, target)

    def test_a_concept_does_not_lean_on_the_order_of_the_course(self):
        # The direct route teaches the topics of the target subject as soon as they are open, so
        # what an objective uses has to be a prerequisite and not only an earlier subject or an
        # earlier page: the oscillator in phase space, a dipole's radiated power without the energy
        # a wave carries, work and potential energy in the electric potential.
        for cid, needed in (
                ("linalg_007", "trig_026"),
                ("mech_027", "mech_048"),
                ("mech_029", "mech_019"),
                ("mech_033", "mech_019"),
                ("mech_034", "mech_048"),
                ("mech_043", "mech_019"),
                ("em_004", "mech_010"),
                ("em_029", "em_024"),
                ("em_041", "em_022"),
                ("astro_033", "em_038")):
            self.assertIn(needed, self.cur.prereqs(cid), cid)

    def test_no_named_mistake_is_the_right_answer(self):
        # The dashboard prints a label to the learner as the mistake they made, and the tutor builds
        # wrong options from it. These named the right answer or a right step: L/R is the time
        # constant of an RL circuit; a sinusoidal force on a damped system needs both sine and
        # cosine; the variable of integration is bound; the sites of a two-state system or an
        # Einstein solid are distinguishable; either point gives the same line; a normal vector's
        # sign changes neither the tangent plane nor the area; a variable is isolated by undoing the
        # operations in reverse order; and the temperature axis of the HR diagram runs backward.
        self.assert_reworded([
            ("em_016", "uses_wrong_time_constant_l_over_r_for_rl_circuit",
             "inverts_the_rl_time_constant_as_r_over_l_instead_of_l_over_r"),
            ("diffeq_013", "uses_wrong_form_for_sinusoidal_forcing_with_both_sin_and_cos",
             "guesses_only_a_sine_or_only_a_cosine_instead_of_both_for_sinusoidal_forcing"),
            ("calc1_027", "confuses_variable_of_integration_with_bound_variable",
             "confuses_the_variable_of_integration_with_the_variable_in_the_limit"),
            ("thermo_016", "miscounts_microstates_by_treating_identical_particles_as_distinguishable",
             "counts_rearrangements_of_identical_energy_quanta_as_different_microstates"),
            ("alg_022", "confuses_x1_y1_with_x2_y2_in_point_slope_formula",
             "pairs_the_x_of_one_point_with_the_y_of_the_other_in_point_slope_form"),
            ("mvc_029", "computes_cross_product_of_tangent_vectors_in_wrong_order",
             "misses_the_minus_sign_of_the_middle_component_in_the_cross_product_of_tangent_vectors"),
            ("alg_012", "inverts_operation_order_when_isolating_variable",
             "undoes_operations_in_the_wrong_order_when_isolating_a_variable"),
            ("astro_007", "reverses_temperature_axis_direction_on_hr_diagram",
             "plots_temperature_increasing_to_the_right_on_the_hr_diagram")])

    def test_an_objective_says_when_its_formula_holds(self):
        # Each was true only with a condition, a convention or an average it did not name.
        for cid, number, words in (
                ("precalc_021", 1, "general form with no xy term (B = 0)"),
                ("em_043", 1, "of a relativistic electron, averaged over pitch angle,"),
                ("mech_039", 0, "s\u00b2 = \u2212c\u00b2\u0394t\u00b2 + \u0394x\u00b2 + "
                                "\u0394y\u00b2 + \u0394z\u00b2"),
                ("qm_009", 1, "with the factor 1/\u221a(2\u03c0) in both directions"),
                ("qm_026", 1, "for l > 0 using degenerate perturbation theory, and the Darwin term "
                              "that takes its place for l = 0"),
                ("qm_039", 1, "between two smooth turning points (each hard wall adds \u00bc to the \u00bd)"),
                ("astro_023", 0, "balances the inward pull of gravity")):
            self.assertIn(words, self.cur.concept(cid)["learning_objectives"][number], cid)
        for pid, words in (
                ("em_proj_03", "charged by a constant current, ignoring the fringing field"),
                ("astro_proj_06", "above which the star counts drop sharply"),
                ("astro_proj_07", "exact for the spherical halo and only approximate for a flattened disk")):
            self.assertIn(words, self.cur.project(pid)["description"], pid)

    def test_a_project_explains_what_no_topic_teaches(self):
        # The learner reads this text as the task. Each used a name or a symbol that nothing in
        # the course explains, so the work could not be started from the text.
        for pid, words in (
                ("thermo_proj_01", "adiabatic compression, heating at constant volume, adiabatic "
                                   "expansion, cooling at constant volume"),
                ("thermo_proj_01", "the volume has grown by a chosen factor, the cutoff ratio"),
                ("linalg_proj_02", "with probability 0.85 a reader follows a random link"),
                ("diffeq_proj_02", "\u03c9\u2099 = \u221a(k/m), for damping ratios \u03b6 = c/(2\u221a(mk))"),
                ("mech_proj_01", "the equilibrium point ahead of the smaller mass, at distance 1 from both"),
                ("qm_proj_03", "sends Bob the two results, and he corrects his half with Pauli gates")):
            self.assertIn(words, self.cur.project(pid)["description"], pid)

    def test_the_two_longest_quantum_derivations_are_marked_hard(self):
        # The tutor warns before a tier 3 topic that it needs more than twenty minutes, and gives a
        # second worked example: each of these solves a differential equation by power series.
        for cid in ("qm_008", "qm_017"):
            self.assertEqual(self.cur.concept(cid)["tier"], 3, cid)

    def assert_reworded(self, reworded):
        """Each (concept, old label, new label): the old one is gone and the new one is there."""
        for cid, old, new in reworded:
            patterns = self.cur.concept(cid)["error_patterns"]
            self.assertNotIn(old, patterns, cid)
            self.assertIn(new, patterns, cid)
            self.assertEqual(len(set(patterns)), len(patterns), cid)

    def test_concept_opens_only_its_domain_file(self):
        cur = curriculum.Curriculum(os.path.join(_paths.DATA_DIR, "curriculum"))
        first, last = self.ids[0], self.ids[-1]
        cur.concept(first)
        cur.concept(cur.domain_concepts(cur.domain(first))[-1])
        cur.concept(last)
        self.assertEqual(cur.files_read, ["index.json", cur.domain(first) + ".json",
                                          cur.domain(last) + ".json"])

    def test_every_concept_resolves_by_id_and_by_title(self):
        titles = {}
        for cid in self.ids:
            titles.setdefault(self.cur.meta(cid)["title"].lower(), []).append(cid)
        for cid in self.ids:
            self.assertEqual(self.cur.resolve(cid.upper()), cid)
            title = self.cur.meta(cid)["title"]
            if len(titles[title.lower()]) == 1:
                self.assertEqual(self.cur.resolve(title), cid, title)
            else:
                with self.assertRaises(EttaError) as caught:
                    self.cur.resolve(title)
                self.assertIn(cid, caught.exception.message)

    def test_ambiguous_message_is_capped(self):
        counts = {}
        for cid in self.ids:
            for word in set(curriculum._words(self.cur.meta(cid)["title"])):
                counts[word] = counts.get(word, 0) + 1
        common = [w for w, n in counts.items() if n > curriculum.CANDIDATES_LISTED + 2]
        if not common:
            self.skipTest("no title word is common enough")
        with self.assertRaises(EttaError) as caught:
            self.cur.resolve(common[0])
        self.assertEqual(caught.exception.code, "E_AMBIGUOUS_CONCEPT")
        self.assertIn("more", caught.exception.message)
        self.assertLess(len(caught.exception.message), 1200)

    def test_search_finds_every_concept_by_its_title(self):
        for cid in self.ids:
            meta = self.cur.meta(cid)
            hits = self.cur.search(meta["title"], domain=meta["domain"], limit=len(self.ids))
            self.assertIn(cid, [hit["id"] for hit in hits], meta["title"])

    def test_projects_require_known_concepts(self):
        projects = self.cur.projects()
        self.assertTrue(projects)
        for pid, entry in projects.items():
            self.assertTrue(entry["req"], pid)
            for cid in entry["req"]:
                self.assertTrue(self.cur.has(cid), "%s requires %s" % (pid, cid))
            record = self.cur.project(pid)
            self.assertEqual((record["domain"], record["title"], record["required_concepts"]),
                             (entry["d"], entry["t"], entry["req"]))
            self.assertTrue(record["description"] and record["learning_objectives"], pid)

    def test_default_is_a_cached_singleton(self):
        self.assertIs(curriculum.default(), curriculum.default())
        self.assertEqual(curriculum.default().ids(), self.ids)


if __name__ == "__main__":
    unittest.main()
