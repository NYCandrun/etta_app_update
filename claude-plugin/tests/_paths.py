"""Where things live. Every test (and tool) finds the skill through this module.

Nothing else in the tests spells out a repository path, so moving the skill into the
plugin folder needs no edit here: the defaults below find either layout. Each value can
also be set with an environment variable of the same name prefixed ETTA_.
"""

import os

_HERE = os.path.dirname(os.path.abspath(__file__))
_BASE = os.path.dirname(_HERE)            # .../claude-plugin (or .../skill in the layout before packaging)


def _first_dir(*candidates):
    for path in candidates:
        if os.path.isdir(path):
            return path
    return candidates[0]


def _setting(name, default):
    return os.path.abspath(os.environ.get("ETTA_" + name) or default)


PLUGIN_DIR = _setting("PLUGIN_DIR", _first_dir(
    os.path.join(_BASE, "etta"),
    os.path.join(os.path.dirname(_BASE), "claude-plugin", "etta")))
SKILL_DIR = _setting("SKILL_DIR", _first_dir(
    os.path.join(_BASE, "etta-tutor"),
    os.path.join(PLUGIN_DIR, "skills", "etta-tutor")))
SCRIPTS_DIR = _setting("SCRIPTS_DIR", os.path.join(SKILL_DIR, "scripts"))
DATA_DIR = _setting("DATA_DIR", os.path.join(SKILL_DIR, "data"))
TOOLS_DIR = _setting("TOOLS_DIR", os.path.join(_BASE, "tools"))
CURRICULUM_SRC_DIR = _setting("CURRICULUM_SRC_DIR", os.path.join(TOOLS_DIR, "curriculum_src"))
DESIGN_DIR = _setting("DESIGN_DIR", os.path.join(_BASE, "docs", "design"))   # design documents, not shipped
FIXTURES_DIR = os.path.join(_HERE, "fixtures")
# {"concepts": {id: subject}, "projects": {id: subject}}: every id the curriculum has ever
# shipped. Learner records are keyed by these ids, so none may disappear or change subject.
# A new id is added to the file in the change that adds it (test_curriculum_build.py fails
# until it is); a line already there is never removed or edited.
LEGACY_IDS = os.path.join(FIXTURES_DIR, "legacy_ids.json")
# {"versions": {curriculum version: course hash}}: the built course of each curriculum
# version (course_hash in tools/build_curriculum.py). test_curriculum_build.py fails when the
# course changes under a version already listed; the line of a published version is never
# edited or removed.
CURRICULUM_RELEASE = os.path.join(FIXTURES_DIR, "curriculum_release.json")
