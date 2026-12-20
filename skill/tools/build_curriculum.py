#!/usr/bin/env python3
"""Convert the older desktop app's curriculum into the skill's data files.

    python3 -B tools/build_curriculum.py --src <old app>/src-tauri/resources/curriculum

Reads <src>/<domain>.json for the 12 domains in constants.DOMAIN_ORDER (the old
curriculum.json summary is ignored) and writes, under <skill>/etta-tutor/data/:

    curriculum/<domain>.json   the authored text, minified, known fields only
    curriculum/index.json      the compact graph index the scripts load first
    placement.json             the placement ladder (PLACEMENT below)

Concept, module and project ids are kept exactly as authored. Nothing is written
unless the whole curriculum passes ettalib.curriculum.check - the same rules the
skill applies at run time with `curriculum validate`.
"""

import argparse
import json
import os
import sys

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.join(os.path.dirname(TOOLS_DIR), "etta-tutor")
sys.path.insert(0, os.path.join(SKILL_DIR, "scripts"))

from ettalib import constants, curriculum  # noqa: E402

DEFAULT_OUT = os.path.join(SKILL_DIR, "data", "curriculum")

DOMAIN_FIELDS = ("domain", "display_name", "phase", "description")
MODULE_FIELDS = ("id", "title", "order")
CONCEPT_FIELDS = ("id", "title", "prerequisites", "learning_objectives",
                  "error_patterns", "difficulty_tier")
PROJECT_FIELDS = ("id", "title", "description", "required_concepts", "learning_objectives")

# The placement quiz asks one question per probe. Passing a ladder step seeds its
# modules; the two side probes check for knowledge beyond algebra.
PLACEMENT = {
    "ladder": [
        {"probe": "alg_010", "seed_modules": ["alg_m01", "alg_m02"]},
        {"probe": "alg_025", "seed_modules": ["alg_m03", "alg_m04", "alg_m05"]},
        {"probe": "alg_042", "seed_modules": ["alg_m06", "alg_m07", "alg_m08", "alg_m09"]},
        {"probe": "alg_051", "seed_modules": ["alg_m10", "alg_m11"]},
    ],
    "side": [
        {"probe": "precalc_001", "min_rung": 3},
        {"probe": "trig_007", "min_rung": 2},
    ],
}


class BuildError(Exception):
    """The source cannot be converted. `problems` lists every reason."""

    def __init__(self, problems):
        super().__init__("; ".join(problems))
        self.problems = list(problems)


def _pick(record, fields, where):
    """A copy of `record` holding exactly `fields`, in that order."""
    if not isinstance(record, dict):
        raise BuildError(["%s is not an object" % where])
    missing = [field for field in fields if field not in record]
    if missing:
        raise BuildError(["%s is missing %s" % (where, ", ".join(missing))])
    return {field: record[field] for field in fields}


def convert_domain(source, where):
    """One source domain record -> the record written to <domain>.json."""
    out = _pick(source, DOMAIN_FIELDS + ("modules", "projects"), where)
    modules = []
    for module in out["modules"]:
        picked = _pick(module, MODULE_FIELDS + ("concepts",), where + " module")
        picked["concepts"] = [_pick(concept, CONCEPT_FIELDS, "%s concept" % picked["id"])
                              for concept in picked["concepts"]]
        modules.append(picked)
    try:
        out["modules"] = sorted(modules, key=lambda module: module["order"])
    except TypeError:
        raise BuildError(["%s: every module order must be a number" % where])
    out["projects"] = [_pick(project, PROJECT_FIELDS, where + " project")
                       for project in out["projects"]]
    return out


def read_source(src_dir):
    """The 12 converted domain records, in canonical (DOMAIN_ORDER) order."""
    domain_files = []
    for name in constants.DOMAIN_ORDER:
        path = os.path.join(src_dir, name + ".json")
        try:
            with open(path, encoding="utf-8") as handle:
                source = json.load(handle)
        except (OSError, ValueError) as exc:
            raise BuildError(["cannot read %s (%s)" % (path, exc)])
        data = convert_domain(source, name + ".json")
        if data["domain"] != name:
            raise BuildError(["%s.json says its domain is %r" % (name, data["domain"])])
        domain_files.append(data)
    return domain_files


def placement_problems(placement, index):
    """Reasons the placement ladder does not fit this curriculum (empty = fits)."""
    problems = []
    module_ids = set(m["id"] for d in index["domains"] for m in d["modules"])
    probes = [step["probe"] for step in placement["ladder"] + placement["side"]]
    for probe in probes:
        if probe not in index["concepts"]:
            problems.append("placement: probe %s is not a concept" % probe)
    if len(set(probes)) != len(probes):
        problems.append("placement: a probe is listed twice")
    expected = constants.QUIZ_KINDS["placement"][0]
    if len(probes) != expected:
        problems.append("placement: %d probes, but a placement quiz has %d questions"
                        % (len(probes), expected))
    for step in placement["ladder"]:
        for module_id in step["seed_modules"]:
            if module_id not in module_ids:
                problems.append("placement: seed module %s does not exist" % module_id)
    for side in placement["side"]:
        if not 1 <= side["min_rung"] <= len(placement["ladder"]):
            problems.append("placement: min_rung of %s is outside the ladder" % side["probe"])
    return problems


def _write_json(path, obj, minified=True):
    if minified:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    else:
        text = json.dumps(obj, ensure_ascii=False, indent=2)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text + "\n")
    return os.path.getsize(path)


def build(src_dir, out_dir=DEFAULT_OUT):
    """Convert, validate, then write. Returns {path written: size in bytes}."""
    out_dir = os.path.abspath(out_dir)
    domain_files = read_source(src_dir)
    try:
        index = curriculum.build_index(domain_files)
        problems = curriculum.check(index, domain_files) + placement_problems(PLACEMENT, index)
    except (KeyError, TypeError, AttributeError) as exc:
        # e.g. a list where an id or a prerequisites list should be
        raise BuildError(["the source has a value of the wrong kind (%r)" % (exc,)])
    if problems:
        raise BuildError(problems)

    os.makedirs(out_dir, exist_ok=True)
    written = {}
    for data in domain_files:
        path = os.path.join(out_dir, data["domain"] + ".json")
        written[path] = _write_json(path, data)
    path = os.path.join(out_dir, curriculum.INDEX_FILE)
    written[path] = _write_json(path, index)
    path = os.path.join(os.path.dirname(out_dir), "placement.json")
    written[path] = _write_json(path, PLACEMENT, minified=False)
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--src", required=True,
                        help="the older app's src-tauri/resources/curriculum folder")
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help="where the curriculum files go (default: %(default)s)")
    args = parser.parse_args(argv)
    try:
        written = build(args.src, args.out)
    except BuildError as exc:
        print("Build failed; nothing was written:", file=sys.stderr)
        for problem in exc.problems:
            print("  - " + problem, file=sys.stderr)
        return 1
    index = curriculum.Curriculum(os.path.abspath(args.out))
    for path, size in written.items():
        print("%8d  %s" % (size, path))
    print("%d concepts, %d projects, %d domains; %d bytes in total"
          % (len(index.ids()), len(index.projects()), len(index.domains()),
             sum(written.values())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
