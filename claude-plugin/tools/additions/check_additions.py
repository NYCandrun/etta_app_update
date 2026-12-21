#!/usr/bin/env python3
"""Global checks for the staged curriculum additions in this folder.

    python3 -B skill/tools/additions/check_additions.py [--old DIR] [--new DIR] [--write-map]

The plugin's curriculum is the older desktop app's 421 hand-authored concepts. The
newer app lists 402 concepts under different ids; the twelve <domain>.json files
beside this script say, for every one of them, which plugin concept teaches it
("mapping"), and stage the concepts that had to be authored because nothing in
the older curriculum does ("additions"). This script checks that the staged
files are complete, well-formed and consistent with both curricula, so that a
merge tool can apply them without further judgement:

  1. all twelve subjects have a staging file of the agreed shape
  2. ids: pattern, numbering, and uniqueness across additions and older ids
  3. prerequisites resolve in the union, the union graph is acyclic (Kahn), and
     no older concept is altered or depends on an addition
  4. field rules: 3 objectives, 4 snake_case error patterns, tier, title, kind,
     placement (module / new_module_title / after)
  5. exactly one capstone per subject (astrophysics also has its synthesis),
     each a leaf, each with the prerequisites the capstone rule gives
  6. mapping: every newer-app concept exactly once, pointing at real ids
  7. duplication: no addition repeats another concept of the union
  8. etta_v1_map.json matches the mapping rows (--write-map regenerates it)

It reads the two curricula and the staging files and writes nothing, except
etta_v1_map.json when --write-map is given and no problem was found.
Exit status: 0 = sound, 1 = at least one problem, 2 = an input folder is missing.
"""

import argparse
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
DEFAULT_NEW = os.path.join(REPO, "src-tauri", "src", "curriculum", "data")
DEFAULT_OLD = os.path.join(os.path.dirname(REPO), "etta_app", "src-tauri",
                           "resources", "curriculum")
MAP_FILE = "etta_v1_map.json"

# domain (file name in both apps), older-app id prefix, newer-app id prefix.
# The order is the curriculum's canonical order (algebra first, astrophysics last).
SUBJECTS = (
    ("algebra", "alg", "alg"),
    ("trigonometry", "trig", "trig"),
    ("precalculus", "precalc", "prec"),
    ("single_variable_calculus", "calc1", "svc"),
    ("multivariable_calculus", "mvc", "mvc"),
    ("linear_algebra", "linalg", "lin"),
    ("differential_equations", "diffeq", "de"),
    ("classical_mechanics", "mech", "cm"),
    ("electromagnetism", "em", "em"),
    ("thermodynamics", "thermo", "thm"),
    ("quantum_mechanics", "qm", "qm"),
    ("astrophysics", "astro", "astr"),
)
OLDER_TOTAL = 421
NEWER_TOTAL = 402
# sha256 of the older curriculum's concept records (see older_fingerprint). The
# mapping and every rationale were written against exactly this text; if it
# changes, the staged files have to be re-verified, not just re-checked.
OLDER_FINGERPRINT = "a58e478f319419024c3e122984f2977ecc1cfcdcda0f1c0c4951954cb9778700"

KINDS = ("topic", "bridge", "capstone")
MATCHES = ("same", "covered", "added", "dropped")
CAPSTONE_MODULE = "Capstone"
MAX_TERMINALS = 8          # capstone rule: with more terminal concepts than this, the capstone
                           # rests on the last concept of each module instead

ADDITION_FIELDS = ("id", "title", "kind", "module", "new_module_title", "after",
                   "prerequisites", "learning_objectives", "error_patterns",
                   "difficulty_tier", "origin", "rationale")
ADDITION_OPTIONAL = ("review",)
MAPPING_FIELDS = ("new_id", "new_title", "match", "plugin_ids", "note")
FILE_FIELDS = ("domain", "additions", "mapping", "dropped")

CONCEPT_ID = re.compile(r"^[a-z][a-z0-9]{1,7}_[0-9]{3}$")   # the plugin's own rule
SNAKE = re.compile(r"^[a-z0-9]+(?:_[a-z0-9]+)*$")
ORIGIN = re.compile(r"^([a-z]+_[0-9]{3}): (.+)$")

# Objectives start with a verb. The verbs the older curriculum opens with are
# read from it at run time; these are the further ones accepted in additions.
EXTRA_VERBS = {"Decide", "Eliminate", "Formulate", "Propagate", "Partition",
               "Predict", "Test", "Justify"}
NOT_VERBS = {"Orthogonally"}       # older first words that are not verbs
UNASSESSABLE = {"Understand", "Know", "Learn", "Appreciate", "Be", "Become",
                "Gain", "Study", "Explore", "Review", "Familiarize"}
# Error patterns must name a misconception of the topic, not a generic slip.
GENERIC_PATTERN = re.compile(
    r"^(makes?_)?(a_)?(sign|unit|units|arithmetic|calculation|computation|"
    r"computational|algebra|algebraic|careless|conceptual|rounding|math)_"
    r"(error|errors|mistake|mistakes|slip|slips)$|^(forgets|wrong|missing|"
    r"omits|drops)_(the_)?units$")
MIN_PATTERN_WORDS = 4      # the shortest older pattern has four words

# --- duplication (check 7) ----------------------------------------------------
# Every pair (addition, other concept) whose title-and-objectives similarity
# reaches SIMILARITY_REVIEW has to be listed here with the reason it is not a
# duplicate; an unlisted pair is a problem until somebody reads both records.
# (For scale: sibling concepts of the hand-authored curriculum reach 0.5 to 0.75,
# e.g. alg_021/alg_022. A capstone is not compared with its own subject, which
# it integrates by design, or with other capstones.) The list also records the
# overlaps that were found by reading rather than by score.
SIMILARITY_REVIEW = 0.24
REVIEWED_OVERLAPS = {
    # statistics / error-analysis bridges: four concepts in four subjects
    ("mvc_035", "thermo_024"):
        "mvc_035 states and applies the general quadrature formula; thermo_024 is "
        "about thermal fluctuations (energy variance from ln Z, 1/sqrt(N)) and derives "
        "the standard error from additivity of variances. One shared sub-skill.",
    ("mvc_035", "astro_048"):
        "astro_048 requires mvc_035 and applies its rule to magnitudes and parallaxes; "
        "its own content is random vs systematic error and Poisson signal-to-noise.",
    ("mvc_035", "qm_033"):
        "qm_033 is the statistics of quantum measurement (distributions, Born rule on "
        "superpositions, ensembles); no propagation of uncertainties.",
    ("astro_048", "thermo_024"):
        "Both use the standard error sigma/sqrt(N) in one objective: thermo_024 derives "
        "it, astro_048 uses it on repeated observations. Topics differ (photon-counting "
        "noise vs thermal fluctuations).",
    ("astro_048", "qm_033"):
        "Both mention the standard error in one objective; astro_048 is observational "
        "error and signal-to-noise, qm_033 the meaning of <x> and sigma_x for ensembles.",
    ("qm_033", "thermo_024"):
        "Standard error appears in one objective of each; quantum measurement "
        "statistics vs canonical-ensemble fluctuations.",
    ("mvc_035", "mvc_013"):
        "mvc_013 objective 3 gives the worst-case estimate from the total differential; "
        "mvc_035 teaches the statistical (quadrature) rule and compares the two.",
    ("mvc_035", "calc1_017"):
        "calc1_017 objective 3 estimates error with single-variable differentials "
        "(deterministic bound); no independent uncertainties, no quadrature.",
    ("qm_033", "qm_004"):
        "qm_004 interprets |psi|^2 and normalizes it; it does not teach the mean and "
        "spread of a distribution or |c_n|^2 for a superposition.",
    ("qm_033", "qm_012"):
        "qm_012 objective 3 computes <A> and standard deviations in operator form; "
        "qm_033 supplies the statistics underneath and the ensemble reading.",
    ("linalg_032", "linalg_021"):
        "linalg_021 fits a line to data by least squares; linalg_032 treats observations "
        "as vectors (centering, distance, cosine similarity, covariance).",
    ("linalg_032", "linalg_025"):
        "linalg_025 compresses data with a low-rank SVD; no covariance or similarity.",
    ("diffeq_033", "linalg_018"):
        "linalg_018 treats Markov chains (discrete, matrix); diffeq_033 adds noise to a "
        "differential equation (drift, diffusion, Euler-Maruyama).",
    # algebra / precalculus
    ("alg_057", "alg_005"):
        "Shared wording only ('add, subtract, multiply, and divide'): signed rational "
        "numbers vs complex numbers.",
    ("alg_057", "alg_049"):
        "alg_049 uses the discriminant to count solutions but never writes or computes "
        "with the non-real ones; alg_057 follows it and does.",
    ("alg_057", "alg_040"):
        "Shared wording only (multiply and divide): rational expressions vs complex numbers.",
    ("alg_057", "linalg_017"):
        "linalg_017 uses complex eigenvalues of real matrices; it assumes complex "
        "arithmetic and does not teach it.",
    ("alg_057", "diffeq_011"):
        "diffeq_011 handles complex conjugate characteristic roots; complex numbers "
        "are used there, not taught.",
    ("alg_058", "alg_015"):
        "Shared word 'inequalities': alg_015 solves linear inequalities, alg_058 proves "
        "statements by induction.",
    ("precalc_026", "precalc_017"):
        "precalc_017 computes binomial coefficients and expands (a + b)^n; counting "
        "principle, permutations and combinations as counts are taught nowhere else.",
    ("precalc_027", "alg_022"):
        "Shared wording only (standard form, write the equation): lines vs circles.",
    ("precalc_027", "precalc_021"):
        "precalc_021 classifies general conics and completes the square; the circle is "
        "at most an unstated special case and is never written or graphed.",
    ("precalc_027", "precalc_019"):
        "precalc_019 teaches ellipses (foci, axes, eccentricity); the circle as a = b is "
        "not an objective.",
    ("precalc_027", "mvc_001"):
        "mvc_001 writes equations of spheres in R^3; the plane circle is not taught.",
    ("precalc_028", "mvc_029"):
        "mvc_029 parameterizes surfaces with two parameters; precalc_028 is plane "
        "curves with one parameter.",
    ("precalc_028", "mvc_004"):
        "mvc_004 writes parametric equations of a line in R^3 only.",
    ("precalc_028", "mvc_005"):
        "mvc_005 teaches vector-valued functions and space curves, after calc1_041 has "
        "already used parametric curves; plane curves, orientation and eliminating the "
        "parameter are in no objective. The most arguable addition; kept by two reviews.",
    # calculus / linear algebra / differential equations
    ("calc1_052", "calc1_020"):
        "calc1_020 is the Mean Value Theorem for derivatives; calc1_052 is the average "
        "value of a function and the Mean Value Theorem for Integrals.",
    ("calc1_052", "calc1_008"):
        "calc1_008 is average vs instantaneous rate of change; no integral average.",
    ("mvc_034", "mvc_008"):
        "mvc_008 describes level surfaces without classifying them; quadric surfaces, "
        "cylinders and traces are in no objective.",
    ("linalg_031", "linalg_003"):
        "linalg_003 multiplies matrices entry by entry; block structure, block inverses "
        "and the column-row expansion are not taught.",
    ("diffeq_028", "diffeq_024"):
        "diffeq_024 classifies equilibria of two-dimensional nonlinear systems with the "
        "Jacobian; diffeq_028 is the phase line of one first-order autonomous equation.",
    ("diffeq_028", "diffeq_002"):
        "diffeq_002 objective 3 only finds equilibrium solutions on a direction field; "
        "it does not classify their stability.",
    ("diffeq_029", "linalg_027"):
        "linalg_027 is a preview: orthogonality of sin(nx), cos(nx) on [-pi, pi] and "
        "coefficients as projections. Period 2L, half-range series and the convergence "
        "theorem are taught only in diffeq_029. Borderline; kept by two reviews.",
    ("diffeq_029", "calc1_003"):
        "Shared words only (jump discontinuities, continuity).",
    ("diffeq_029", "calc1_048"):
        "Power series and radius of convergence vs trigonometric series.",
    ("diffeq_029", "diffeq_032"):
        "diffeq_032 uses the series of diffeq_029 (through diffeq_030) to solve the "
        "heat equation; prerequisite chain, not a repeat.",
    ("diffeq_030", "em_008"):
        "em_008 solves Laplace's equation as electrostatics; two-point boundary value "
        "problems for ODEs and their eigenfunctions are not taught as a method.",
    ("diffeq_030", "qm_007"):
        "qm_007 solves one eigenvalue problem (the infinite well) behind physics "
        "prerequisites; diffeq_030 teaches the general y'' + lambda y = 0 problem.",
    ("diffeq_031", "diffeq_001"):
        "diffeq_001 only labels an equation ODE or PDE and verifies ODE solutions.",
    ("diffeq_031", "em_008"):
        "One physical PDE inside electrostatics; diffeq_031 introduces PDEs as a "
        "subject (model equations, side conditions, separation of variables).",
    ("diffeq_031", "qm_005"):
        "qm_005 separates the Schrodinger equation only, behind quantum prerequisites.",
    ("diffeq_031", "em_022"):
        "em_022 derives the electromagnetic wave equation; it does not teach PDE methods.",
    ("diffeq_031", "diffeq_004"):
        "Separable first-order ODEs vs separation of variables for PDEs.",
    # physics
    ("mech_040", "mech_009"):
        "mech_009 teaches work and the work-energy theorem; the rate of doing work, "
        "P = F.v and efficiency are in no objective.",
    ("mech_040", "em_019"):
        "em_019 is electrical power in AC circuits; mechanical power is not taught.",
    ("mech_041", "mech_029"):
        "Shared words (rigid body, stable): Euler's equations of rotation vs statics.",
    ("mech_041", "trig_028"):
        "trig_028 balances concurrent forces by vector addition; no torque condition.",
    ("mech_042", "diffeq_024"):
        "diffeq_024 stops at local stability from the Jacobian; chaos, Lyapunov "
        "exponents and Poincare sections are taught nowhere (only named in mech_proj_01).",
    ("mech_043", "mech_024"):
        "mech_024 classifies inverse-square orbits from energy and angular momentum; "
        "reduced mass, the effective potential and orbit stability are in no objective.",
    ("mech_043", "mech_025"):
        "mech_025 derives Kepler's laws for the inverse-square force only.",
    ("mech_043", "mech_007"):
        "Shared words (circular): uniform circular motion vs central-force orbits.",
    ("em_031", "em_027"):
        "em_027 teaches phase and group velocity in dispersive media; guided waves, "
        "modes and cutoff are in no objective.",
    ("qm_034", "qm_007"):
        "qm_007 is the infinite well only; bound states that leak into the forbidden "
        "region and the transcendental energy conditions are new.",
    ("qm_034", "qm_010"):
        "qm_010 treats scattering from a step and a barrier; no bound states of a well.",
    # astrophysics
    ("astro_049", "astro_028"):
        "astro_028 classifies individual galaxies; clusters, their virial masses and "
        "the intracluster gas are taught nowhere.",
    ("astro_049", "astro_030"):
        "astro_030 covers mergers and hierarchical formation, not clusters as objects.",
    ("astro_049", "astro_027"):
        "astro_027 names lensing and large-scale structure as dark matter evidence in "
        "one objective; no cluster dynamics.",
    ("astro_050", "astro_035"):
        "astro_035 solves the Friedmann equations per era; no objective turns them "
        "into recollapse vs eternal expansion. Borderline; kept by two reviews.",
    ("astro_050", "astro_037"):
        "astro_037 introduces the cosmological constant with w = -1; the long-term "
        "future, the event horizon and the Big Rip are not taught.",
    ("astro_052", "astro_047"):
        "astro_047 surveys open problems; astro_052 is the cross-subject synthesis "
        "that closes the whole path and requires astro_047.",
}


# --- reporting ----------------------------------------------------------------

class Report:
    def __init__(self):
        self.problems = []
        self.warnings = []

    def problem(self, where, text):
        self.problems.append("%s: %s" % (where, text))

    def warn(self, where, text):
        self.warnings.append("%s: %s" % (where, text))


class CannotRun(Exception):
    pass


def read_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


# --- the two curricula ---------------------------------------------------------

def load_older(old_dir):
    """{domain: {"display_name", "modules": [{"id", "title", "ids": [...]}]}},
    and {concept id: record + "domain" + "module"} in canonical order."""
    domains, concepts = {}, {}
    for domain, _, _ in SUBJECTS:
        path = os.path.join(old_dir, domain + ".json")
        try:
            data = read_json(path)
        except (OSError, ValueError) as exc:
            raise CannotRun("cannot read the older curriculum file %s (%s)" % (path, exc))
        modules = []
        for module in sorted(data["modules"], key=lambda m: m["order"]):
            ids = []
            for concept in module["concepts"]:
                record = dict(concept)
                record["domain"] = domain
                record["module"] = module["id"]
                concepts[concept["id"]] = record
                ids.append(concept["id"])
            modules.append({"id": module["id"], "title": module["title"], "ids": ids})
        domains[domain] = {"display_name": data["display_name"], "modules": modules}
    return domains, concepts


def older_fingerprint(concepts):
    """A digest of everything the plugin keeps of the older concepts."""
    rows = [[cid, c["domain"], c["module"], c["title"], c["prerequisites"],
             c["learning_objectives"], c["error_patterns"], c["difficulty_tier"]]
            for cid, c in sorted(concepts.items())]
    text = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_newer(new_dir):
    """{domain: [(id, title), ...] in the newer app's order}."""
    out = {}
    for domain, _, _ in SUBJECTS:
        path = os.path.join(new_dir, domain + ".json")
        try:
            data = read_json(path)
        except (OSError, ValueError) as exc:
            raise CannotRun("cannot read the newer curriculum file %s (%s)" % (path, exc))
        out[domain] = [(concept["id"], concept["title"])
                       for module in sorted(data["modules"], key=lambda m: m["order"])
                       for concept in module["concepts"]]
    return out


# --- 1. staging files ------------------------------------------------------------

def is_text(value):
    return isinstance(value, str) and value.strip() != "" and value == value.strip()


def load_staging(add_dir, report):
    """{domain: staging record} for every file that could be read and has the
    agreed shape; anything wrong with the shape is reported and the file skipped."""
    staged = {}
    for domain, _, _ in SUBJECTS:
        name = domain + ".json"
        path = os.path.join(add_dir, name)
        if not os.path.isfile(path):
            report.problem(name, "the subject has no staging file")
            continue
        try:
            data = read_json(path)
        except ValueError as exc:
            report.problem(name, "is not valid JSON (%s)" % exc)
            continue
        if not isinstance(data, dict) or sorted(data) != sorted(FILE_FIELDS):
            report.problem(name, "top-level keys must be exactly %s" % ", ".join(FILE_FIELDS))
            continue
        if data["domain"] != domain:
            report.problem(name, "says its domain is %r" % (data["domain"],))
            continue
        shape_ok = True
        for key in ("additions", "mapping", "dropped"):
            if not isinstance(data[key], list):
                report.problem(name, "%s must be a list" % key)
                shape_ok = False
        if not shape_ok:
            continue
        for position, addition in enumerate(data["additions"]):
            where = "%s additions[%d]" % (name, position)
            if not isinstance(addition, dict):
                report.problem(where, "is not an object")
                shape_ok = False
                continue
            missing = [f for f in ADDITION_FIELDS if f not in addition]
            extra = [f for f in addition if f not in ADDITION_FIELDS + ADDITION_OPTIONAL]
            if missing:
                report.problem(where, "is missing %s" % ", ".join(missing))
                shape_ok = False
            if extra:
                report.problem(where, "has unknown fields %s" % ", ".join(extra))
            if "id" in addition and not isinstance(addition["id"], str):
                report.problem(where, "id is not text")
                shape_ok = False
        for position, row in enumerate(data["mapping"]):
            where = "%s mapping[%d]" % (name, position)
            if not isinstance(row, dict) or sorted(row) != sorted(MAPPING_FIELDS):
                report.problem(where, "keys must be exactly %s" % ", ".join(MAPPING_FIELDS))
                shape_ok = False
        if shape_ok:
            staged[domain] = data
    return staged


# --- 2-4. ids, fields, placement ----------------------------------------------------

def check_ids(staged, older_domains, older, report):
    """Pattern, prefix, numbering and global uniqueness. Returns {id: addition}."""
    additions = {}
    for domain, prefix, _ in SUBJECTS:
        if domain not in staged:
            continue
        name = domain + ".json"
        highest = max(int(cid.rsplit("_", 1)[1]) for module in older_domains[domain]["modules"]
                      for cid in module["ids"])
        numbers = []
        for addition in staged[domain]["additions"]:
            cid = addition["id"]
            where = "%s %s" % (name, cid)
            if not CONCEPT_ID.match(cid) or cid.rsplit("_", 1)[0] != prefix:
                report.problem(where, "id must look like %s_NNN" % prefix)
            else:
                numbers.append(int(cid.rsplit("_", 1)[1]))
            if cid in older:
                report.problem(where, "id collides with an older-app concept")
            elif cid in additions:
                report.problem(where, "id is used by two additions")
            else:
                record = dict(addition)
                record["domain"] = domain
                additions[cid] = record
        expected = list(range(highest + 1, highest + 1 + len(numbers)))
        if sorted(numbers) != expected:
            report.problem(name, "addition ids must continue the numbering without gaps "
                           "(%s_%03d onward)" % (prefix, highest + 1))
    return additions


def check_fields(staged, older_verbs, report):
    for domain, _, _ in SUBJECTS:
        for addition in staged.get(domain, {}).get("additions", []):
            where = "%s.json %s" % (domain, addition["id"])
            if not is_text(addition["title"]):
                report.problem(where, "title is empty or has stray spaces")
            if addition["kind"] not in KINDS:
                report.problem(where, "kind %r is not one of %s" % (addition["kind"], "|".join(KINDS)))
            tier = addition["difficulty_tier"]
            if isinstance(tier, bool) or not isinstance(tier, int) or not 1 <= tier <= 3:
                report.problem(where, "difficulty_tier %r is outside 1..3" % (tier,))
            objectives = addition["learning_objectives"]
            if not isinstance(objectives, list) or len(objectives) != 3 \
                    or not all(is_text(o) for o in objectives):
                report.problem(where, "needs exactly 3 non-empty learning objectives")
            else:
                if len(set(objectives)) != 3:
                    report.problem(where, "repeats a learning objective")
                for objective in objectives:
                    first = objective.split()[0].rstrip(",:;")
                    if first in UNASSESSABLE:
                        report.problem(where, "objective opens with %r, which a quiz cannot assess" % first)
                    elif first not in older_verbs and first not in EXTRA_VERBS:
                        report.problem(where, "objective does not open with a known verb: %r" % first)
                    if objective.endswith("."):
                        report.problem(where, "objective ends with a full stop (the older ones do not)")
                    if len(objective) > 140 and addition["kind"] != "capstone":
                        report.warn(where, "objective is %d characters; the longest older one is 130"
                                    % len(objective))
            patterns = addition["error_patterns"]
            if not isinstance(patterns, list) or len(patterns) != 4 \
                    or not all(isinstance(p, str) for p in patterns):
                report.problem(where, "needs exactly 4 error patterns")
            else:
                if len(set(patterns)) != 4:
                    report.problem(where, "repeats an error pattern")
                for pattern in patterns:
                    if not SNAKE.match(pattern):
                        report.problem(where, "error pattern is not snake_case: %r" % pattern)
                    elif GENERIC_PATTERN.match(pattern) or len(pattern.split("_")) < MIN_PATTERN_WORDS:
                        report.problem(where, "error pattern is generic filler: %r" % pattern)
            prerequisites = addition["prerequisites"]
            if not isinstance(prerequisites, list) or not prerequisites \
                    or not all(isinstance(p, str) for p in prerequisites):
                report.problem(where, "prerequisites must be a non-empty list of ids")
            elif len(set(prerequisites)) != len(prerequisites):
                report.problem(where, "lists a prerequisite twice")
            elif addition["id"] in prerequisites:
                report.problem(where, "lists itself as a prerequisite")
            if not is_text(addition["rationale"]):
                report.problem(where, "rationale is empty")
            if not isinstance(addition["origin"], str) or not ORIGIN.match(addition["origin"]):
                report.problem(where, "origin must read '<newer-app id>: <newer-app title>'")


def merge_order(staged, older_domains, report):
    """Apply every placement the way a merge tool has to: additions in list
    order, each put after its `after` concept (or at the end) of its module, new
    modules appended in order of first appearance. Returns
    {domain: [{"id" or None, "title", "ids"}]} for the merged subject."""
    merged = {}
    for domain, _, _ in SUBJECTS:
        modules = [{"id": m["id"], "title": m["title"], "ids": list(m["ids"])}
                   for m in older_domains[domain]["modules"]]
        by_id = {m["id"]: m for m in modules}
        by_title = {}
        older_titles = set(m["title"].lower() for m in modules)
        taken = set()
        for addition in staged.get(domain, {}).get("additions", []):
            where = "%s.json %s" % (domain, addition["id"])
            module_id, new_title, after = (addition["module"], addition["new_module_title"],
                                           addition["after"])
            if (module_id is None) == (new_title is None):
                report.problem(where, "exactly one of module and new_module_title must be set")
                continue
            if module_id is not None:
                target = by_id.get(module_id) if isinstance(module_id, str) else None
                if target is None:
                    report.problem(where, "module %r is not a module of this subject" % (module_id,))
                    continue
            else:
                if not is_text(new_title):
                    report.problem(where, "new_module_title is empty")
                    continue
                if new_title.lower() in older_titles:
                    report.problem(where, "new module %r repeats the title of an older module; "
                                   "use its id instead" % new_title)
                    continue
                target = by_title.get(new_title)
                if target is None:
                    target = {"id": None, "title": new_title, "ids": []}
                    by_title[new_title] = target
                    modules.append(target)
            if after is None:
                target["ids"].append(addition["id"])
            elif not isinstance(after, str) or after not in target["ids"]:
                report.problem(where, "after=%r is not a concept of %s (an addition can only "
                               "follow one listed before it)" % (after, target["id"] or target["title"]))
                target["ids"].append(addition["id"])
            else:
                if (target["title"], after) in taken:
                    report.problem(where, "two additions ask to follow %s; chain them instead" % after)
                taken.add((target["title"], after))
                target["ids"].insert(target["ids"].index(after) + 1, addition["id"])
        new_titles = [m["title"] for m in modules if m["id"] is None]
        if CAPSTONE_MODULE in new_titles and new_titles[-1] != CAPSTONE_MODULE:
            report.problem(domain + ".json", "the %s module must be the last new module"
                           % CAPSTONE_MODULE)
        merged[domain] = modules
    return merged


# --- 3. the union graph ------------------------------------------------------------

def cycle_members(prerequisites):
    """Kahn's algorithm over {id: [prerequisite ids]}; the ids left on a cycle."""
    waiting, dependents = {}, {cid: [] for cid in prerequisites}
    for cid, needs in prerequisites.items():
        known = set(p for p in needs if p in prerequisites)
        waiting[cid] = len(known)
        for pre in known:
            dependents[pre].append(cid)
    ready = [cid for cid, count in waiting.items() if count == 0]
    while ready:
        for dependent in dependents[ready.pop()]:
            waiting[dependent] -= 1
            if waiting[dependent] == 0:
                ready.append(dependent)
    return sorted(cid for cid, count in waiting.items() if count > 0)


def check_graph(older, additions, merged, report):
    union = {cid: list(c["prerequisites"]) for cid, c in older.items()}
    for cid, concept in older.items():
        for pre in concept["prerequisites"]:
            if pre in additions:
                report.problem(cid, "an older concept depends on the addition %s" % pre)
            elif pre not in older:
                report.problem(cid, "older prerequisite %s does not exist" % pre)
    for cid, addition in additions.items():
        needs = addition["prerequisites"] if isinstance(addition["prerequisites"], list) else []
        union[cid] = [p for p in needs if isinstance(p, str)]
        for pre in union[cid]:
            if pre not in older and pre not in additions:
                report.problem("%s.json %s" % (addition["domain"], cid),
                               "prerequisite %s does not exist" % pre)
    stuck = cycle_members(union)
    if stuck:
        report.problem("union graph", "prerequisite cycle among: " + ", ".join(stuck))

    # The older curriculum lists every concept after its prerequisites: later in
    # the same subject, or in an earlier subject. Additions keep that property.
    rank = {domain: position for position, (domain, _, _) in enumerate(SUBJECTS)}
    place, home = {}, {}
    for domain, modules in merged.items():
        counter = 0
        for module in modules:
            for cid in module["ids"]:
                place[cid] = counter
                home[cid] = domain
                counter += 1
    for cid, addition in additions.items():
        where = "%s.json %s" % (addition["domain"], cid)
        if cid not in place:
            continue
        for pre in union[cid]:
            if pre not in place:
                continue
            if home[pre] == home[cid] and place[pre] > place[cid]:
                report.problem(where, "is placed before its prerequisite %s" % pre)
            elif rank[home[pre]] > rank[home[cid]]:
                report.problem(where, "depends on %s from a later subject" % pre)
    return union


# --- 5. capstones ---------------------------------------------------------------

def origin_id(addition):
    match = ORIGIN.match(addition["origin"]) if isinstance(addition["origin"], str) else None
    return match.group(1) if match else None


def check_capstones(staged, older_domains, newer, additions, merged, union, report):
    """One capstone per subject (and the synthesis where the newer app has one),
    each a leaf in the final Capstone module, with the prerequisites the rule gives:
    the terminal concepts of the subject, or the last concept of each module when
    there are more than MAX_TERMINALS. The subject here is the older concepts plus
    the staged topic and bridge additions, except a bridge the newer app orders
    after its capstone (it is not part of what the capstone closes)."""
    depended_on = set(pre for needs in union.values() for pre in needs)
    for domain, _, _ in SUBJECTS:
        if domain not in staged:
            continue
        name = domain + ".json"
        newer_titles = dict(newer[domain])
        newer_place = {nid: position for position, (nid, _) in enumerate(newer[domain])}
        capstones, syntheses = [], []
        for addition in staged[domain]["additions"]:
            title = newer_titles.get(origin_id(addition), "")
            is_bridge = title.startswith("Bridge:")
            is_closing = title.endswith("Capstone") or title.endswith("Synthesis")
            where = "%s %s" % (name, addition["id"])
            if (addition["kind"] == "bridge") != is_bridge:
                report.problem(where, "kind 'bridge' is for the newer app's 'Bridge:' concepts, and only them")
            if (addition["kind"] == "capstone") != is_closing:
                report.problem(where, "kind 'capstone' is for the newer app's capstone and synthesis, and only them")
            if addition["kind"] == "capstone":
                (syntheses if title.endswith("Synthesis") else capstones).append(addition)
        wanted_syntheses = sum(1 for _, title in newer[domain] if title.endswith("Synthesis"))
        if len(capstones) != 1:
            report.problem(name, "has %d capstones; exactly one is required" % len(capstones))
        if len(syntheses) != wanted_syntheses:
            report.problem(name, "has %d synthesis concepts; the newer app has %d"
                           % (len(syntheses), wanted_syntheses))
        for addition in capstones + syntheses:
            where = "%s %s" % (name, addition["id"])
            if addition["id"] in depended_on:
                report.problem(where, "must be a leaf, but another concept depends on it")
            if addition["difficulty_tier"] != 3:
                report.problem(where, "a capstone is tier 3")
            if addition["module"] is not None or addition["new_module_title"] != CAPSTONE_MODULE:
                report.problem(where, "belongs in a new final module titled %r" % CAPSTONE_MODULE)
        for module in merged[domain]:
            if module["id"] is None and module["title"] == CAPSTONE_MODULE:
                strays = [cid for cid in module["ids"]
                          if additions.get(cid, {}).get("kind") != "capstone"]
                if strays:
                    report.problem(name, "the Capstone module holds non-capstone concepts: %s"
                                   % ", ".join(strays))
                order = [c["id"] for c in capstones + syntheses]
                if [cid for cid in module["ids"] if cid in order] != order:
                    report.problem(name, "the capstone must come before the synthesis")
        if len(capstones) != 1:
            continue
        capstone = capstones[0]
        where = "%s %s" % (name, capstone["id"])
        display = older_domains[domain]["display_name"]
        accepted = (display + " Capstone", newer_titles.get(origin_id(capstone)))
        if capstone["title"] not in accepted:
            report.problem(where, "title should be %r" % accepted[0])
        for synthesis in syntheses:
            if synthesis["title"] != newer_titles.get(origin_id(synthesis)):
                report.problem("%s %s" % (name, synthesis["id"]),
                               "title should be the newer app's synthesis title")

        capstone_place = newer_place.get(origin_id(capstone), len(newer_place))
        outside = set(c["id"] for c in capstones + syntheses)
        for addition in staged[domain]["additions"]:
            if addition["kind"] == "bridge" \
                    and newer_place.get(origin_id(addition), -1) > capstone_place:
                outside.add(addition["id"])
        sequence = [[cid for cid in module["ids"] if cid not in outside]
                    for module in merged[domain]]
        sequence = [ids for ids in sequence if ids]
        members = set(cid for ids in sequence for cid in ids)
        needed = set(pre for cid in members for pre in union.get(cid, []))
        terminals = [cid for ids in sequence for cid in ids if cid not in needed]
        expected = terminals if len(terminals) <= MAX_TERMINALS else [ids[-1] for ids in sequence]
        if sorted(union.get(capstone["id"], [])) != sorted(expected):
            rule = ("its %d terminal concepts" % len(terminals) if len(terminals) <= MAX_TERMINALS
                    else "the last concept of each module (%d terminals)" % len(terminals))
            report.problem(where, "prerequisites should be %s: %s" % (rule, ", ".join(expected)))


# --- 6. mapping -------------------------------------------------------------------

def check_mapping(staged, newer, older, additions, report):
    """Returns the import map {newer id: {"title", "match", "plugin_ids"}} in the
    newer app's order (only for subjects whose mapping could be read)."""
    result = {}
    seen = Counter()
    pointed_at = {}
    for domain, _, _ in SUBJECTS:
        if domain not in staged:
            continue
        name = domain + ".json"
        titles = dict(newer[domain])
        rows = {}
        for row in staged[domain]["mapping"]:
            where = "%s mapping %s" % (name, row["new_id"])
            if not isinstance(row["new_id"], str):
                report.problem(where, "new_id is not text")
                continue
            seen[(domain, row["new_id"])] += 1
            if row["new_id"] not in titles:
                report.problem(where, "is not a newer-app concept of this subject")
                continue
            if row["new_title"] != titles[row["new_id"]]:
                report.problem(where, "new_title should be %r" % titles[row["new_id"]])
            ids = row["plugin_ids"]
            if row["match"] not in MATCHES:
                report.problem(where, "match %r is not one of %s" % (row["match"], "|".join(MATCHES)))
                continue
            if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids) \
                    or len(set(ids)) != len(ids):
                report.problem(where, "plugin_ids must be a list of distinct ids")
                continue
            if not isinstance(row["note"], str):
                report.problem(where, "note must be text")
            elif row["match"] in ("covered", "added") and not row["note"].strip():
                report.problem(where, "a %s row needs a note saying what teaches it" % row["match"])
            if row["match"] == "dropped":
                if ids:
                    report.problem(where, "a dropped row has no plugin_ids")
                if not is_text(row["note"]):
                    report.problem(where, "a dropped row needs its reason in note")
            elif not ids:
                report.problem(where, "a %s row needs at least one plugin id" % row["match"])
            elif row["match"] == "added":
                for cid in ids:
                    if cid not in additions:
                        report.problem(where, "is 'added' but %s is not an addition" % cid)
                    else:
                        pointed_at.setdefault(cid, []).append(row["new_id"])
            else:
                for cid in ids:
                    if cid in additions:
                        report.problem(where, "is '%s' but %s is an addition, not an older concept"
                                       % (row["match"], cid))
                    elif cid not in older:
                        report.problem(where, "points at %s, which does not exist" % cid)
            rows[row["new_id"]] = row
        for new_id, title in newer[domain]:
            count = seen[(domain, new_id)]
            if count != 1:
                report.problem("%s mapping" % name, "%s (%s) appears %d times; exactly once is required"
                               % (new_id, title, count))
            if new_id in rows:
                result[new_id] = {"title": title, "match": rows[new_id]["match"],
                                  "plugin_ids": list(rows[new_id]["plugin_ids"])}
        for entry in staged[domain]["dropped"]:
            # the list records what a review threw out; nothing in it may still be live
            if isinstance(entry, dict) and entry.get("id") in additions:
                report.problem(name, "%s is in the dropped list but still an addition" % entry["id"])
        for addition in staged[domain]["additions"]:
            where = "%s %s" % (name, addition["id"])
            source = origin_id(addition)
            if source is None:
                continue
            if source not in titles:
                report.problem(where, "origin %s is not a newer-app concept of this subject" % source)
            elif addition["origin"] != "%s: %s" % (source, titles[source]):
                report.problem(where, "origin title should be %r" % titles[source])
            if source not in pointed_at.get(addition["id"], []):
                report.problem(where, "its origin %s has no 'added' mapping row pointing at it" % source)
    return result


# --- 7. duplication ----------------------------------------------------------------

STOP_WORDS = set("""a an and the of to in on for with by from at as is are be or its it
that this these those into using use used each which when whether how what why their
them than then not no both between about over under such including given via per two
one three""".split())


def tokens(text):
    out = []
    for word in re.findall(r"[a-zA-Z]+", text.lower()):
        if word in STOP_WORDS or len(word) < 2:
            continue
        for suffix in ("ing", "es", "s"):
            if len(word) > 4 and word.endswith(suffix):
                word = word[:-len(suffix)]
                break
        out.append(word)
    return out


def similarity_vectors(records):
    """Unit TF-IDF vectors over title (counted twice) and learning objectives."""
    documents = {}
    for cid, record in records.items():
        objectives = record["learning_objectives"]
        words = tokens(record["title"] if isinstance(record["title"], str) else "") * 2
        for objective in objectives if isinstance(objectives, list) else []:
            words += tokens(objective) if isinstance(objective, str) else []
        documents[cid] = words
    frequency = Counter()
    for words in documents.values():
        frequency.update(set(words))
    total = len(documents)
    vectors = {}
    for cid, words in documents.items():
        weights = {word: (1 + math.log(count)) * math.log(total / frequency[word])
                   for word, count in Counter(words).items()}
        norm = math.sqrt(sum(value * value for value in weights.values())) or 1.0
        vectors[cid] = {word: value / norm for word, value in weights.items()}
    return vectors


def cosine(left, right):
    if len(left) > len(right):
        left, right = right, left
    return sum(value * right.get(word, 0.0) for word, value in left.items())


def check_duplication(older, additions, report):
    union = dict(older)
    union.update(additions)
    reviewed = {frozenset(pair): reason for pair, reason in REVIEWED_OVERLAPS.items()}
    for pair in REVIEWED_OVERLAPS:
        missing = [cid for cid in pair if cid not in union]
        if missing or not any(cid in additions for cid in pair):
            report.warn("REVIEWED_OVERLAPS", "entry %s/%s no longer names an addition and a concept"
                        % pair)

    titles = {}
    for cid, record in union.items():
        if isinstance(record["title"], str):
            titles.setdefault(" ".join(record["title"].lower().split()), []).append(cid)
    for title, ids in titles.items():
        if len(ids) > 1 and any(cid in additions for cid in ids):
            report.problem("duplication", "the title %r is used by %s" % (title, ", ".join(ids)))

    patterns = {}
    for cid, record in union.items():
        listed = record["error_patterns"] if isinstance(record["error_patterns"], list) else []
        for pattern in listed:
            patterns.setdefault(pattern, []).append(cid)
    for pattern, ids in patterns.items():
        if len(ids) > 1 and any(cid in additions for cid in ids):
            report.problem("duplication", "the error pattern %r is used by %s"
                           % (pattern, ", ".join(ids)))

    vectors = similarity_vectors(union)
    for cid in sorted(additions):
        addition = additions[cid]
        for other in union:
            if other == cid or (other in additions and other < cid):
                continue
            if addition["kind"] == "capstone":
                if union[other]["domain"] == addition["domain"]:
                    continue
                if other in additions and additions[other]["kind"] == "capstone":
                    continue
            elif other in additions and additions[other]["kind"] == "capstone" \
                    and additions[other]["domain"] == addition["domain"]:
                continue
            score = cosine(vectors[cid], vectors[other])
            if score >= SIMILARITY_REVIEW and frozenset((cid, other)) not in reviewed:
                report.problem("duplication", "%s (%s) and %s (%s) overlap (similarity %.2f) and "
                               "the pair is not in REVIEWED_OVERLAPS; read both and either "
                               "remove the duplicate or record why they differ"
                               % (cid, addition["title"], other, union[other]["title"], score))


# --- 8. the import map ----------------------------------------------------------------

def map_text(mapping):
    """The map as JSON with one newer-app concept per line."""
    lines = ["%s: %s" % (json.dumps(new_id), json.dumps(entry, ensure_ascii=False))
             for new_id, entry in mapping.items()]
    return "{\n" + ",\n".join(lines) + "\n}\n"


def check_map_file(add_dir, mapping, write, report):
    path = os.path.join(add_dir, MAP_FILE)
    if write:
        if report.problems:
            return "not written (fix the problems first)"
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(map_text(mapping))
        return "written"
    try:
        current = read_json(path)
    except OSError:
        report.problem(MAP_FILE, "is missing; run with --write-map")
        return "missing"
    except ValueError as exc:
        report.problem(MAP_FILE, "is not valid JSON (%s)" % exc)
        return "unreadable"
    if current != mapping or list(current) != list(mapping):
        report.problem(MAP_FILE, "does not match the mapping rows; run with --write-map")
        return "out of date"
    return "up to date"


# --- main -------------------------------------------------------------------------

def run(old_dir, new_dir, add_dir, write_map=False):
    """Returns (report, summary dict)."""
    report = Report()
    older_domains, older = load_older(old_dir)
    newer = load_newer(new_dir)
    if len(older) != OLDER_TOTAL:
        report.problem("older curriculum", "has %d concepts, expected %d" % (len(older), OLDER_TOTAL))
    if older_fingerprint(older) != OLDER_FINGERPRINT:
        report.problem("older curriculum", "its concepts differ from the text the additions were "
                       "written against (fingerprint %s); re-verify the staged files, then "
                       "update OLDER_FINGERPRINT" % older_fingerprint(older))
    newer_ids = [nid for rows in newer.values() for nid, _ in rows]
    if len(newer_ids) != NEWER_TOTAL or len(set(newer_ids)) != len(newer_ids):
        report.problem("newer curriculum", "has %d concepts (%d distinct ids), expected %d"
                       % (len(newer_ids), len(set(newer_ids)), NEWER_TOTAL))
    older_verbs = set(objective.split()[0].rstrip(",:;") for concept in older.values()
                      for objective in concept["learning_objectives"]) - NOT_VERBS

    staged = load_staging(add_dir, report)                                   # 1
    additions = check_ids(staged, older_domains, older, report)              # 2
    check_fields(staged, older_verbs, report)                                # 4
    merged = merge_order(staged, older_domains, report)                      # 4 (placement)
    union = check_graph(older, additions, merged, report)                    # 3
    check_capstones(staged, older_domains, newer, additions, merged, union, report)   # 5
    mapping = check_mapping(staged, newer, older, additions, report)         # 6
    if len(mapping) != NEWER_TOTAL:
        report.problem("mapping", "covers %d of the %d newer-app concepts" % (len(mapping), NEWER_TOTAL))
    check_duplication(older, additions, report)                              # 7
    map_state = check_map_file(add_dir, mapping, write_map, report)          # 8

    by_kind = Counter(a["kind"] for a in additions.values() if a["kind"] in KINDS)
    summary = {
        "subjects_present": len(staged),
        "additions_total": len(additions),
        "by_kind": {kind: by_kind.get(kind, 0) for kind in KINDS},
        "by_subject": {domain: len(staged[domain]["additions"]) for domain, _, _ in SUBJECTS
                       if domain in staged},
        "newer_app_concepts_mapped": len(mapping),
        "by_match": dict(Counter(entry["match"] for entry in mapping.values())),
        "union_total_concepts": len(older) + len(additions),
        "map_file": map_state,
    }
    return report, summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--old", default=os.environ.get("ETTA_OLD_CURRICULUM", DEFAULT_OLD),
                        help="the older app's src-tauri/resources/curriculum folder "
                             "(default: %(default)s)")
    parser.add_argument("--new", default=DEFAULT_NEW,
                        help="the newer app's curriculum data folder (default: %(default)s)")
    parser.add_argument("--write-map", action="store_true",
                        help="regenerate %s from the mapping rows if nothing is wrong" % MAP_FILE)
    args = parser.parse_args(argv)
    try:
        report, summary = run(args.old, args.new, HERE, args.write_map)
    except CannotRun as exc:
        print("check_additions: %s" % exc, file=sys.stderr)
        return 2
    print("%d of %d subjects staged; %d additions (%s); union of %d concepts"
          % (summary["subjects_present"], len(SUBJECTS), summary["additions_total"],
             ", ".join("%d %s" % (count, kind) for kind, count in summary["by_kind"].items()),
             summary["union_total_concepts"]))
    print("%d of %d newer-app concepts mapped (%s); %s %s"
          % (summary["newer_app_concepts_mapped"], NEWER_TOTAL,
             ", ".join("%d %s" % (summary["by_match"].get(match, 0), match) for match in MATCHES),
             MAP_FILE, summary["map_file"]))
    for warning in report.warnings:
        print("warning: " + warning)
    if report.problems:
        print("%d problem(s):" % len(report.problems), file=sys.stderr)
        for problem in report.problems:
            print("  - " + problem, file=sys.stderr)
        return 1
    print("no problems")
    return 0


if __name__ == "__main__":
    sys.exit(main())
