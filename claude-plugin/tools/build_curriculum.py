#!/usr/bin/env python3
"""Build the skill's curriculum data from the plugin's curriculum source.

    python3 -B tools/build_curriculum.py [--src DIR] [--out DIR]

The sources of truth are tools/curriculum_src/<domain>.json and the PLACEMENT table
below. The first is one pretty-printed file per subject in constants.DOMAIN_ORDER, in
the older desktop app's format plus an optional per-concept "kind" ("bridge" or
"capstone"; left out for an ordinary concept) and the per-subject "prerequisites"
list (the subjects it builds on). docs/CURRICULUM-AUTHORING.md says how a concept is
written, changed and reviewed. The build writes, under the skill's data folder:

    curriculum/<domain>.json   the authored text, minified, known fields only
    curriculum/index.json      the compact graph index the scripts load first
    placement.json             the placement ladder (PLACEMENT below)

Canonical order is DOMAIN_ORDER, then the modules (listed in increasing "order"),
then the concepts as written. Ids are kept exactly as authored. Nothing is written
unless the whole curriculum passes ettalib.curriculum.check (the rules the skill
applies at run time with `curriculum validate`), every concept keeps the authoring
conventions (convention_problems: three objectives, named error patterns, nothing
listed twice, no title used twice in a subject), the placement table fits it and
every subject's "prerequisites" list reaches every subject its concepts build on
(so "builds on", the subject map and the hints that name a subject are true). A
field name the format does not know stops the build too, except the source-only
names (SOURCE_ONLY_FIELDS: "notes"), which are left out of the data and noted. The
build is deterministic: the same source always gives the same bytes, and a test
compares the shipped data with a fresh build, so the data is never edited by hand.
"""

import argparse
import hashlib
import json
import os
import re
import sys

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))


def _find_skill():
    """The skill folder: beside the tools (while it is being built) or inside the
    plugin (once packaged); ETTA_SKILL_DIR overrides both, as in tests/_paths.py."""
    base = os.path.dirname(TOOLS_DIR)
    candidates = [os.path.join(base, "etta-tutor"),
                  os.path.join(base, "etta", "skills", "etta-tutor")]
    if os.environ.get("ETTA_SKILL_DIR"):
        return os.path.abspath(os.environ["ETTA_SKILL_DIR"])
    for path in candidates:
        if os.path.isdir(path):
            return path
    return candidates[0]


SKILL_DIR = _find_skill()
sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))

from ettalib import constants, curriculum  # noqa: E402

DEFAULT_SRC = os.path.join(TOOLS_DIR, "curriculum_src")
DEFAULT_OUT = os.path.join(SKILL_DIR, "data", "curriculum")
PLACEMENT_FILE = "placement.json"

DOMAIN_FIELDS = ("domain", "display_name", "phase", "description", "prerequisites")
MODULE_FIELDS = ("id", "title", "order")
CONCEPT_FIELDS = ("id", "title", "prerequisites", "learning_objectives",
                  "error_patterns", "difficulty_tier")
CONCEPT_OPTIONAL = ("kind",)
PROJECT_FIELDS = ("id", "title", "description", "required_concepts", "learning_objectives")
# Names a subject, module, concept or project may carry in the source that the data does
# not: an author's remark. The build leaves them out and says so. Any other name the format
# does not know stops the build, so a misspelled "kind" cannot quietly turn a capstone into
# an ordinary concept.
SOURCE_ONLY_FIELDS = ("notes",)

# The authoring conventions the build holds every concept to (convention_problems below;
# docs/CURRICULUM-AUTHORING.md gives the reasons).
OBJECTIVES_PER_CONCEPT = 3
MIN_ERROR_PATTERNS = 3
ERROR_PATTERN_NAME = re.compile(r"^[a-z0-9]+(_[a-z0-9]+)*$")

# The placement quiz asks one question per probe. Passing a ladder step (and every
# step before it) seeds its modules, the probe and everything the probe depends
# on. A side probe counts once the ladder reached its min_rung, and seeds the same
# way. A step may carry "except": [ids] - concepts inside its modules that the probe
# gives no evidence for (allowed only when no seeded concept depends on them).
# Every seed set must be closed under prerequisites, and no step may seed a capstone:
# build() fails otherwise and names the concept and the step. Module ids only here:
# the content is revised over time, so name a concept id only in "except".
PLACEMENT = {
    "ladder": [
        {"probe": "alg_010", "seed_modules": ["alg_m01", "alg_m02"]},
        {"probe": "alg_025", "seed_modules": ["alg_m03", "alg_m04", "alg_m05"]},
        # Solving quadratics by factoring sits in the Factoring module, but a rational
        # equation is no evidence for it: it waits for the quadratics probe.
        {"probe": "alg_042", "seed_modules": ["alg_m06", "alg_m07", "alg_m08", "alg_m09"],
         "except": ["alg_047"]},
        # Applications of quadratics vouch for radicals, the quadratic methods and,
        # through graphing, the parts of Functions it rests on - not for complex numbers.
        # The Pythagorean theorem module (alg_m15) is tested by no ladder probe.
        {"probe": "alg_051", "seed_modules": ["alg_m10", "alg_m11"], "except": ["alg_057"]},
    ],
    "side": [
        # Piecewise functions sit on top of algebra's Functions module: a learner who
        # answers this one (and reached rung 3) starts past algebra's functions.
        {"probe": "precalc_001", "min_rung": 3, "seed_modules": ["alg_m12"]},
        # Special angles come from the 45-45-90 and 30-60-90 triangles, so this probe
        # also vouches for the Pythagorean theorem (its prerequisites), not distance.
        {"probe": "trig_007", "min_rung": 2},
    ],
}


class BuildError(Exception):
    """The source cannot be converted. `problems` lists every reason."""

    def __init__(self, problems):
        super().__init__("; ".join(problems))
        self.problems = list(problems)


# --- reading the source --------------------------------------------------------

def _pick(record, fields, where, optional=(), dropped=None):
    """A copy of `record` holding exactly `fields` (then any `optional` ones present
    and not null), in that order. The source-only names are left out and named in
    `dropped`; any other name is refused."""
    if not isinstance(record, dict):
        raise BuildError(["%s is not an object" % where])
    missing = [field for field in fields if field not in record]
    if missing:
        raise BuildError(["%s is missing %s" % (where, ", ".join(missing))])
    out = {field: record[field] for field in fields}
    for field in optional:
        if record.get(field) is not None:
            out[field] = record[field]
    left_out = [key for key in record if key not in out and key not in optional]
    unknown = [key for key in left_out if key not in SOURCE_ONLY_FIELDS]
    if unknown:
        named = "%s %s" % (where, record["id"]) if isinstance(record.get("id"), str) else where
        raise BuildError(["%s: the format has no field %s; correct the name (the fields are %s), "
                          "or keep a remark under %s, which the build leaves out"
                          % (named, ", ".join(repr(key) for key in unknown),
                             ", ".join(tuple(fields) + tuple(optional)),
                             " or ".join(SOURCE_ONLY_FIELDS))])
    if dropped is not None:
        dropped.update(left_out)
    return out


def convert_domain(source, where, dropped=None):
    """Turn one source domain record into the record written to <domain>.json. Modules and
    concepts keep the order of the file."""
    if dropped is None:
        dropped = set()
    out = _pick(source, DOMAIN_FIELDS + ("modules", "projects"), where, dropped=dropped)
    for field in ("modules", "projects"):
        if not isinstance(out[field], list):
            raise BuildError(["%s: %s must be a list" % (where, field)])
    modules = []
    for module in out["modules"]:
        picked = _pick(module, MODULE_FIELDS + ("concepts",), where + " module", dropped=dropped)
        if not isinstance(picked["concepts"], list):
            raise BuildError(["%s module %s: concepts must be a list" % (where, picked["id"])])
        picked["concepts"] = [_pick(concept, CONCEPT_FIELDS, "%s concept" % picked["id"],
                                    CONCEPT_OPTIONAL, dropped)
                              for concept in picked["concepts"]]
        modules.append(picked)
    out["modules"] = modules
    out["projects"] = [_pick(project, PROJECT_FIELDS, where + " project", dropped=dropped)
                       for project in out["projects"]]
    # field order of the written file: the domain fields, then modules, then projects
    return {key: out[key] for key in DOMAIN_FIELDS + ("modules", "projects")}


def read_source(src_dir, dropped=None):
    """The 12 converted domain records, in canonical (DOMAIN_ORDER) order. Field
    names the format does not carry are collected in `dropped` (a set)."""
    domain_files = []
    for name in constants.DOMAIN_ORDER:
        path = os.path.join(src_dir, name + ".json")
        try:
            with open(path, encoding="utf-8") as handle:
                source = json.load(handle)
        except (OSError, ValueError) as exc:
            raise BuildError(["cannot read %s (%s)" % (path, exc)])
        data = convert_domain(source, name + ".json", dropped)
        if data["domain"] != name:
            raise BuildError(["%s.json says its domain is %r" % (name, data["domain"])])
        domain_files.append(data)
    return domain_files


# --- the authoring conventions ------------------------------------------------------

def convention_problems(domain_files):
    """Reasons a concept breaks the authoring conventions (empty = none does).

    ettalib.curriculum.check is the integrity check the skill also runs on a learner's
    device, and it asks only what the engine needs: a title, some objectives, some error
    patterns, a tier in range. Every shipped concept keeps tighter habits, and the tutor's
    instructions lean on them, so the build asks for those too: exactly three learning
    objectives; at least three error patterns, each lowercase words joined by single
    underscores; nothing listed twice in a concept's prerequisites, objectives or error
    patterns; and no title used twice in one subject (asking for a concept by such a title
    would only be answered with "which one?"). Call it after check() has passed.
    """
    problems = []
    for data in domain_files:
        titles = {}
        for module in data["modules"]:
            for concept in module["concepts"]:
                cid = concept["id"]
                objectives, patterns = concept["learning_objectives"], concept["error_patterns"]
                if len(objectives) != OBJECTIVES_PER_CONCEPT:
                    problems.append("%s: %d learning objectives; a concept has exactly %d"
                                    % (cid, len(objectives), OBJECTIVES_PER_CONCEPT))
                if len(patterns) < MIN_ERROR_PATTERNS:
                    problems.append("%s: %d error patterns; a concept has at least %d"
                                    % (cid, len(patterns), MIN_ERROR_PATTERNS))
                for pattern in dict.fromkeys(patterns):
                    if not ERROR_PATTERN_NAME.match(pattern):
                        problems.append("%s: error pattern %r is not lowercase words joined by "
                                        "single underscores" % (cid, pattern))
                for said, items in (("prerequisites", concept["prerequisites"]),
                                    ("learning objectives", objectives),
                                    ("error patterns", patterns)):
                    twice = sorted({item for item in items if items.count(item) > 1},
                                   key=items.index)
                    if twice:
                        problems.append("%s: its %s list %s more than once"
                                        % (cid, said, ", ".join(repr(item) for item in twice)))
                titles.setdefault(" ".join(concept["title"].split()).lower(), []).append(concept)
        for same in titles.values():
            if len(same) > 1:
                problems.append('%s: the title "%s" is used by %s; a title is used once in a subject'
                                % (data["domain"], same[0]["title"],
                                   " and ".join(concept["id"] for concept in same)))
    return problems


# --- the placement table ----------------------------------------------------------

class _Graph:
    """What the placement checks need from an index."""

    def __init__(self, index):
        self.concepts = index["concepts"]
        self.modules = {}
        for domain in index["domains"]:
            for module in domain["modules"]:
                self.modules[module["id"]] = {"title": module["title"], "concepts": []}
        for cid, entry in self.concepts.items():
            if entry["mod"] in self.modules:
                self.modules[entry["mod"]]["concepts"].append(cid)

    def has(self, cid):
        return isinstance(cid, str) and cid in self.concepts

    def ancestors(self, cid):
        found, todo = set(), list(self.concepts[cid]["pre"])
        while todo:
            pre = todo.pop()
            if pre not in found and pre in self.concepts:
                found.add(pre)
                todo.extend(self.concepts[pre]["pre"])
        return found

    def label(self, cid):
        entry = self.concepts[cid]
        return '%s "%s" (module %s)' % (cid, entry["t"], entry["mod"])

    def is_capstone(self, cid):
        return self.concepts[cid].get("k") == curriculum.CAPSTONE


def _ladder_up_to(rung):
    return "ladder step 1" if rung == 1 else "ladder steps 1-%d" % rung


def _step_label(kind, n, step):
    if kind == "ladder":
        return "ladder step %d (probe %s)" % (n, step.get("probe"))
    return "side probe %s" % step.get("probe")


def _step_shape_problems(label, step, graph, ladder_length, side):
    """Problems with one step's own fields (ids exist, lists are lists)."""
    problems = []
    probe = step.get("probe")
    if not graph.has(probe):
        problems.append("placement: probe %s is not a concept" % (probe,))
    elif graph.is_capstone(probe):
        problems.append("placement: %s: the probe is a capstone; a capstone is never placed" % label)
    modules = step.get("seed_modules", [])
    if not isinstance(modules, list) or not all(isinstance(m, str) for m in modules):
        problems.append("placement: %s: seed_modules must be a list of module ids" % label)
    else:
        for module_id in modules:
            if module_id not in graph.modules:
                problems.append("placement: seed module %s does not exist (%s)" % (module_id, label))
            else:
                caps = [cid for cid in graph.modules[module_id]["concepts"] if graph.is_capstone(cid)]
                if caps:
                    problems.append('placement: %s lists the Capstone module %s, which holds the '
                                    'capstone %s; a capstone is never placed, so take the module '
                                    'out of seed_modules' % (label, module_id, ", ".join(caps)))
    excepted = step.get("except", [])
    if not isinstance(excepted, list) or not all(isinstance(c, str) for c in excepted):
        problems.append("placement: %s: except must be a list of concept ids" % label)
    if side:
        rung = step.get("min_rung")
        if not isinstance(rung, int) or isinstance(rung, bool) or not 1 <= rung <= ladder_length:
            problems.append("placement: min_rung of %s is outside the ladder" % (probe,))
    return problems


def _own_seeds(step, graph):
    """(seeds, reason) for one step on its own: its modules' concepts except the
    listed ones, the probe, and everything the probe depends on. `reason` says why
    each concept is seeded, for the error messages."""
    reason = {}
    excepted = set(step.get("except") or [])
    for module_id in step.get("seed_modules") or []:
        for cid in graph.modules[module_id]["concepts"]:
            if cid not in excepted:
                reason[cid] = "in seed module %s" % module_id
    probe = step["probe"]
    for cid in graph.ancestors(probe):
        reason[cid] = "a prerequisite of the probe"
    reason[probe] = "the probe"
    return set(reason), reason


def _except_problems(label, step, graph, seeded):
    """The "except" rules: each id is a concept inside the step's modules, and no
    concept the step (with everything seeded alongside it) places depends on it."""
    problems = []
    probe = step["probe"]
    in_modules = set()
    for module_id in step.get("seed_modules") or []:
        in_modules.update(graph.modules[module_id]["concepts"])
    for cid in step.get("except") or []:
        if not graph.has(cid):
            problems.append("placement: %s: except lists %s, which is not a concept" % (label, cid))
        elif cid not in in_modules:
            problems.append("placement: %s: except lists %s, which is not in its seed modules (%s)"
                            % (label, graph.label(cid), ", ".join(step.get("seed_modules") or [])))
        elif cid == probe or cid in graph.ancestors(probe):
            problems.append("placement: %s: except lists %s, but the probe %s"
                            % (label, graph.label(cid),
                               "is that concept" if cid == probe else "depends on it"))
        elif cid not in seeded:
            # reported here, once; the closure check skips the same pair
            for other in graph.concepts:
                if other in seeded and cid in graph.concepts[other]["pre"]:
                    problems.append("placement: %s: except lists %s, but the seeded concept %s "
                                    "depends on it; an excepted concept may have no seeded "
                                    "dependent" % (label, graph.label(cid), graph.label(other)))
    return problems


def _closure_problems(label, own, reason, seeded, neither, graph, skip_missing=()):
    """Concepts this step seeds whose prerequisite is seeded neither by this step
    nor by the steps that always come with it (`neither` says which those are)."""
    problems = []
    order = list(graph.concepts)
    for cid in sorted(own, key=order.index):
        for pre in graph.concepts[cid]["pre"]:
            if pre in seeded or pre in skip_missing or not graph.has(pre):
                continue
            problems.append(
                'placement: %s seeds %s "%s" (%s) but not its prerequisite %s, which %s seed. '
                "Seed %s in this or an earlier step, or list %s in this step's except"
                % (label, cid, graph.concepts[cid]["t"], reason[cid], graph.label(pre), neither,
                   graph.concepts[pre]["mod"], cid))
    return problems


def placement_problems(placement, index):
    """Reasons the placement table does not fit this curriculum (empty = fits).

    Each passed ladder step seeds its own set on top of the steps before it; a
    side probe seeds its set on top of the ladder steps up to its min_rung. Every
    one of those unions must be closed under prerequisites (no seeded concept rests
    on an unseeded one), so every possible placement outcome is.
    """
    graph = _Graph(index)
    problems = []
    try:
        ladder, sides = list(placement["ladder"]), list(placement["side"])
    except (KeyError, TypeError):
        return ["placement: the table needs a \"ladder\" and a \"side\" list"]
    steps = [("ladder", n + 1, step) for n, step in enumerate(ladder)]
    steps += [("side", n + 1, step) for n, step in enumerate(sides)]
    for kind, n, step in steps:
        if not isinstance(step, dict):
            return ["placement: %s step %d is not an object" % (kind, n)]
        problems.extend(_step_shape_problems(_step_label(kind, n, step), step, graph,
                                             len(ladder), kind == "side"))
    probes = [step.get("probe") for _, _, step in steps]
    if len(set(map(str, probes))) != len(probes):
        problems.append("placement: a probe is listed twice")
    expected = constants.QUIZ_KINDS["placement"][0]
    if len(probes) != expected:
        problems.append("placement: %d probes, but a placement quiz has %d questions"
                        % (len(probes), expected))
    if problems:
        return problems     # the closure checks need sound ids

    seeded_by_rung = [set()]        # what ladder steps 1..k seed together
    for n, step in enumerate(ladder, 1):
        label = _step_label("ladder", n, step)
        own, reason = _own_seeds(step, graph)
        seeded = seeded_by_rung[-1] | own
        neither = ("this step does not" if n == 1
                   else "neither this step nor %s" % _ladder_up_to(n - 1))
        excepted = set(step.get("except") or [])
        problems.extend(_except_problems(label, step, graph, seeded))
        problems.extend(_closure_problems(label, own, reason, seeded, neither, graph,
                                          skip_missing=excepted))
        seeded_by_rung.append(seeded)
    for n, step in enumerate(sides, 1):
        label = _step_label("side", n, step) + " (counts from rung %d)" % step["min_rung"]
        own, reason = _own_seeds(step, graph)
        seeded = seeded_by_rung[step["min_rung"]] | own
        excepted = set(step.get("except") or [])
        problems.extend(_except_problems(label, step, graph, seeded))
        neither = "neither this probe nor %s" % _ladder_up_to(step["min_rung"])
        problems.extend(_closure_problems(label, own, reason, seeded, neither, graph,
                                          skip_missing=excepted))
    return problems


# --- subject links ------------------------------------------------------------------

def _subjects_used(index, name):
    """The other subjects whose concepts `name`'s concepts list as prerequisites."""
    used = []
    for entry in index["concepts"].values():
        if entry["d"] != name:
            continue
        for pre in entry["pre"]:
            other = index["concepts"].get(pre, {}).get("d")
            if other and other != name and other not in used:
                used.append(other)
    return used


def subject_problems(index):
    """Subjects whose concepts build on an EARLIER subject that their "prerequisites"
    list does not reach, even through the subjects it names (a transitively reduced
    list is fine). "Builds on" in outline, the dashboard's subject map and the hint
    that a subject's next concept needs another subject first all read the declared
    list, so it must be true. A later subject cannot be listed (subjects come in
    order); those links are deliberate and reported by subject_notes."""
    declared = {d["domain"]: list(d.get("prerequisites") or []) for d in index["domains"]}

    def reach(name):
        found, todo = set(), list(declared.get(name, []))
        while todo:
            other = todo.pop()
            if other not in found:
                found.add(other)
                todo.extend(declared.get(other, []))
        return found

    problems = []
    order = list(constants.DOMAIN_ORDER)
    for name in declared:
        used = _subjects_used(index, name)
        missing = [other for other in order[:order.index(name)]
                   if other in used and other not in reach(name)]
        if missing:
            problems.append('%s: its concepts build on %s, which its "prerequisites" (%s) do not '
                            "reach; add the subject to that list in the source"
                            % (name, ", ".join(missing), ", ".join(declared[name]) or "none"))
    return problems


def subject_notes(index):
    """Subjects whose concepts build on a LATER subject: those concepts stay locked
    until the learner gets there. Allowed (the curriculum author chose it), noted."""
    order = list(constants.DOMAIN_ORDER)
    notes = []
    for name in order:
        later = [other for other in order[order.index(name) + 1:]
                 if other in _subjects_used(index, name)]
        if later:
            notes.append("%s has concepts that build on %s, a later subject; they stay locked "
                         "until then" % (name, ", ".join(later)))
    return notes


# --- writing ------------------------------------------------------------------------

def _dump(obj, minified=True):
    if minified:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(obj, ensure_ascii=False, indent=2)
    return (text + "\n").encode("utf-8")


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)
    return len(data)


def course_hash(out_dir=DEFAULT_OUT):
    """One sha256 that changes exactly when the built course does.

    It is the sha256 of the lines "<sha256 of the file>  <name>" (each ended by a newline)
    for curriculum/<subject>.json in DOMAIN_ORDER and then placement.json: what `sha256sum`
    prints for those thirteen files, hashed again. index.json is left out, because it is
    worked out from the subject files and carries the curriculum version itself.
    tests/fixtures/curriculum_release.json records the hash of each curriculum version, and
    a test fails when the course changes under a version number that is already recorded.
    """
    out_dir = os.path.abspath(out_dir)
    paths = [("curriculum/%s.json" % name, os.path.join(out_dir, name + ".json"))
             for name in constants.DOMAIN_ORDER]
    paths.append((PLACEMENT_FILE, os.path.join(os.path.dirname(out_dir), PLACEMENT_FILE)))
    lines = []
    for name, path in paths:
        with open(path, "rb") as handle:
            lines.append("%s  %s\n" % (hashlib.sha256(handle.read()).hexdigest(), name))
    return hashlib.sha256("".join(lines).encode("utf-8")).hexdigest()


def build(src_dir=DEFAULT_SRC, out_dir=DEFAULT_OUT, notes=None):
    """Convert, validate, then write. Returns {path written: size in bytes}.

    `out_dir` is the curriculum folder; placement.json goes beside it. Notes
    worth reading (fields the format drops) are appended to `notes` when a list
    is given.
    """
    out_dir = os.path.abspath(out_dir)
    data_dir = os.path.dirname(out_dir)
    dropped = set()
    domain_files = read_source(src_dir, dropped)
    try:
        index = curriculum.build_index(domain_files)
        problems = curriculum.check(index, domain_files)
        if not problems:
            problems = (convention_problems(domain_files) + subject_problems(index)
                        + placement_problems(PLACEMENT, index))
    except (KeyError, TypeError, AttributeError) as exc:
        # e.g. a list where an id or a prerequisites list should be
        raise BuildError(["the source has a value of the wrong kind (%r)" % (exc,)])
    if problems:
        raise BuildError(problems)
    if notes is not None:
        notes.extend("the format does not carry field %r; it was left out" % field
                     for field in sorted(dropped))
        notes.extend(subject_notes(index))

    outputs = [(os.path.join(out_dir, data["domain"] + ".json"), _dump(data))
               for data in domain_files]
    outputs.append((os.path.join(out_dir, curriculum.INDEX_FILE), _dump(index)))
    outputs.append((os.path.join(data_dir, PLACEMENT_FILE), _dump(PLACEMENT, minified=False)))
    written = {}
    for path, data in outputs:
        written[path] = _write(path, data)
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--src", default=DEFAULT_SRC,
                        help="the curriculum source folder (default: %(default)s)")
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help="where the curriculum files go; placement.json "
                             "goes beside it (default: %(default)s)")
    args = parser.parse_args(argv)
    notes = []
    try:
        written = build(args.src, args.out, notes)
    except BuildError as exc:
        print("Build failed; nothing was written:", file=sys.stderr)
        for problem in exc.problems:
            print("  - " + problem, file=sys.stderr)
        return 1
    cur = curriculum.Curriculum(os.path.abspath(args.out))
    for path, size in written.items():
        print("%8d  %s" % (size, path))
    kinds = [cur.kind(cid) for cid in cur.ids()]
    print("%d concepts (%d bridges, %d capstones), %d projects, %d domains; %d bytes in total"
          % (len(kinds), kinds.count("bridge"), kinds.count("capstone"),
             len(cur.projects()), len(cur.domains()), sum(written.values())))
    print("curriculum version %d, course sha256 %s" % (cur.version, course_hash(args.out)))
    for note in notes:
        print("note: " + note)
    return 0


if __name__ == "__main__":
    sys.exit(main())
