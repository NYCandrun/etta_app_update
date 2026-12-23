"""The curriculum: concepts grouped into modules and domains, their prerequisite
graph, and the projects.

The data is in <skill>/data/curriculum/:
  index.json     the whole graph in compact form (ids, titles, tiers, prerequisites).
                 Almost every command needs only this file.
  <domain>.json  the authored text (learning objectives, error patterns, project
                 descriptions). Opened only when one concept's text is asked for.

"Canonical order" is the order of the course: domains in constants.DOMAIN_ORDER, then
modules in their `order`, then concepts as written in the file. index.json lists concepts
in that order, and `position(cid)` is a concept's place in it. A method that returns a list of
concepts keeps to it, with two exceptions: a concept's prerequisites come as the data writes
them, and `search` puts matches in a title first. Ids are names, not positions: a concept added
to a module later gets the next free number, so never sort concepts by their id string.

A concept has a kind: an ordinary "concept", a "bridge" (a short concept that carries a
method from one subject into another) or a "capstone" (the one synthesis concept a subject may
end with; nothing depends on it).

This module knows nothing about a learner and never changes the data. Its public methods
return copies. A data file that cannot be read, or is not built as expected, ends in
E_CURRICULUM_DATA when it is loaded. `build_index` and `check` are plain functions, so that the tool that builds
the data and `Curriculum.validate()` apply the same rules.
"""

import copy
import json
import os
import re
import unicodedata

from . import constants
from .errors import EttaError

CONCEPT_ID = re.compile(r"^[a-z][a-z0-9]{1,7}_[0-9]{3}$")
PROJECT_ID = re.compile(r"^[a-z][a-z0-9]{1,7}_proj_[0-9]{2}$")
MODULE_ID = re.compile(r"^[a-z][a-z0-9]{1,7}_m[0-9]{2}$")
TIER_MIN, TIER_MAX = 1, 5

ORDINARY = "concept"                    # kind() of a concept the data marks with no kind
MARKED_KINDS = ("bridge", "capstone")   # the kinds the data spells out (index key "k")
CAPSTONE = "capstone"

INDEX_FILE = "index.json"
DATA_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "data", "curriculum"))

CANDIDATES_LISTED = 8   # how many matches an "ambiguous" message spells out


# --- index building and validation --------------------------------------------

def build_index(domain_files):
    """The compact index for a list of domain records given in canonical order. A concept's kind
    is key "k", left out for an ordinary concept."""
    index = {"curriculum_id": constants.CURRICULUM_ID,
             "version": constants.CURRICULUM_VERSION,
             "domains": [], "concepts": {}, "projects": {}}
    for data in domain_files:
        name = data["domain"]
        modules = []
        capstone = None
        for module in data["modules"]:
            modules.append({"id": module["id"], "title": module["title"],
                            "order": module["order"], "n": len(module["concepts"])})
            for concept in module["concepts"]:
                entry = {"d": name, "mod": module["id"], "t": concept["title"],
                         "tier": concept["difficulty_tier"],
                         "pre": list(concept["prerequisites"])}
                kind = concept.get("kind")
                if kind is not None:
                    entry["k"] = kind
                if kind == CAPSTONE and capstone is None:
                    capstone = concept["id"]
                index["concepts"][concept["id"]] = entry
        subjects = data.get("prerequisites", [])
        index["domains"].append({
            "domain": name, "display_name": data["display_name"],
            "phase": data["phase"], "rank": _rank(name),
            "n_concepts": sum(m["n"] for m in modules),
            "prerequisites": list(subjects) if isinstance(subjects, list) else subjects,
            "capstone": capstone, "modules": modules})
        for project in data["projects"]:
            index["projects"][project["id"]] = {
                "d": name, "t": project["title"],
                "req": list(project["required_concepts"])}
    return index


def check(index, domain_files):
    """Every problem in the curriculum data, as plain sentences in a fixed order (empty list = sound)."""
    problems = []
    concepts = {}
    module_ids = set()
    capstones = set()
    last_rank = 0
    for data in domain_files:
        name = data["domain"]
        if _rank(name) <= last_rank:
            problems.append("domain %s is unknown, repeated or out of order" % name)
        last_rank = max(last_rank, _rank(name))
        problems.extend(_subject_problems(name, data.get("prerequisites", [])))
        in_domain = _check_modules(data["modules"], module_ids, concepts, problems)
        if len(in_domain) > 1:
            problems.append("%s has %d capstones (%s); a subject has at most one"
                            % (name, len(in_domain), ", ".join(in_domain)))
        capstones.update(in_domain)

    problems.extend(_prerequisite_problems(concepts, capstones))
    stuck = _cycle_members(concepts)
    if stuck:
        problems.append("prerequisite cycle among: " + ", ".join(stuck))

    problems.extend(_project_problems(domain_files, concepts))
    problems.extend(_index_problems(index, domain_files))
    return problems


def _check_modules(modules, module_ids, concepts, problems):
    """Check one subject's modules and their concepts, adding what is wrong to `problems`.

    `module_ids` and `concepts` hold what earlier subjects brought, so that an id used twice
    anywhere in the curriculum is caught; both gain this subject's. Returns the ids of the
    subject's capstones."""
    last = None          # (id, order) of the module before
    in_domain = []
    for module in modules:
        mid = module["id"]
        if not _matches(MODULE_ID, mid):
            problems.append("bad module id: %r" % (mid,))
        if mid in module_ids:
            problems.append("duplicate module id: %s" % mid)
        module_ids.add(mid)
        order = module["order"]
        if not _is_int(order):
            problems.append("%s: module order %r must be a whole number" % (mid, order))
        elif last is not None and order <= last[1]:
            problems.append("%s: module order %d must be larger than %d (%s, listed before it); "
                            "list the modules in increasing order" % (mid, order, last[1], last[0]))
        else:
            last = (mid, order)
        for concept in module["concepts"]:
            cid = concept["id"]
            if not _matches(CONCEPT_ID, cid):
                problems.append("bad concept id: %r" % (cid,))
            if cid in concepts:
                problems.append("duplicate concept id: %s" % cid)
            concepts[cid] = concept
            problems.extend(_concept_problems(cid, concept))
            if concept.get("kind") == CAPSTONE:
                in_domain.append(cid)
    return in_domain


def _concept_problems(cid, concept):
    problems = []
    if not _is_text(concept["title"]):
        problems.append("%s: title is empty" % cid)
    for field in ("learning_objectives", "error_patterns"):
        if not _is_text_list(concept[field]):
            problems.append("%s: %s is empty" % (cid, field))
    tier = concept["difficulty_tier"]
    if not _is_int(tier) or not TIER_MIN <= tier <= TIER_MAX:
        problems.append("%s: difficulty_tier %r is outside %d..%d"
                        % (cid, tier, TIER_MIN, TIER_MAX))
    kind = concept.get("kind")
    if kind is not None and kind not in MARKED_KINDS:
        problems.append('%s: kind %r is not "bridge" or "capstone" '
                        '(leave "kind" out for an ordinary concept)' % (cid, kind))
    return problems


def _prerequisite_problems(concepts, capstones):
    """Prerequisites that name no concept, or name a capstone (nothing may build on one)."""
    problems = []
    for cid, concept in concepts.items():
        for pre in concept["prerequisites"]:
            if pre not in concepts:
                problems.append("%s: prerequisite %s does not exist" % (cid, pre))
            elif pre in capstones:
                problems.append("%s: prerequisite %s is a capstone; nothing may depend on a capstone"
                                % (cid, pre))
    return problems


def _project_problems(domain_files, concepts):
    problems = []
    project_ids = set()
    for data in domain_files:
        for project in data["projects"]:
            pid = project["id"]
            if not _matches(PROJECT_ID, pid):
                problems.append("bad project id: %r" % (pid,))
            if pid in project_ids:
                problems.append("duplicate project id: %s" % pid)
            project_ids.add(pid)
            for field in ("title", "description"):
                if not _is_text(project.get(field)):
                    problems.append("%s: %s is empty" % (pid, field))
            if not _is_text_list(project.get("learning_objectives")):
                problems.append("%s: learning_objectives is empty" % pid)
            if not project["required_concepts"]:
                problems.append("%s: project requires no concepts" % pid)
            for cid in project["required_concepts"]:
                if cid not in concepts:
                    problems.append("%s: required concept %s does not exist" % (pid, cid))
    return problems


def _index_problems(index, domain_files):
    fresh = build_index(domain_files)
    if index != fresh:
        return ["index.json does not match the domain files; "
                "rebuild it with tools/build_curriculum.py"]
    if any(list(index[part]) != list(fresh[part]) for part in ("concepts", "projects")):
        # Equal dictionaries may still list their keys in another order, and the order of the
        # index is the order of the course.
        return ["index.json lists its concepts or projects in another order than the domain files; "
                "rebuild it with tools/build_curriculum.py"]
    return []


def _cycle_members(concepts):
    """Kahn's algorithm. Returns the ids that sit on a prerequisite cycle or behind one."""
    waiting = {}
    dependents = {cid: [] for cid in concepts}
    for cid, concept in concepts.items():
        known = set(pre for pre in concept["prerequisites"] if pre in concepts)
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


def _subject_problems(name, subjects):
    """A subject builds only on known subjects that come before it in DOMAIN_ORDER."""
    if not isinstance(subjects, list) or not all(isinstance(s, str) for s in subjects):
        return ["%s: prerequisites must be a list of subject names" % name]
    problems = []
    for subject in sorted(set(s for s in subjects if subjects.count(s) > 1)):
        problems.append("%s: prerequisite subject %s is listed twice" % (name, subject))
    for subject in subjects:
        if _rank(subject) == 0:
            problems.append("%s: prerequisite subject %r is not a subject" % (name, subject))
        elif _rank(subject) >= _rank(name):
            problems.append("%s: prerequisite subject %s does not come before it in the "
                            "subject order" % (name, subject))
    return problems


def _rank(domain):
    """1-based position in DOMAIN_ORDER, 0 if the name is not a domain."""
    order = constants.DOMAIN_ORDER
    return order.index(domain) + 1 if domain in order else 0


def _matches(pattern, value):
    return isinstance(value, str) and bool(pattern.match(value))


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def _is_text_list(value):
    return isinstance(value, list) and bool(value) and all(_is_text(v) for v in value)


# --- text matching --------------------------------------------------------------

def the(named):
    """`named`, which begins with a concept's title ("Chain Rule quiz of 2027-01-05"), with "the"
    before it, for the middle of a sentence. A title that brings its own article gives it up:
    "The Unit Circle test-out" is "the Unit Circle test-out". Every message that puts "the" before
    a title asks here. No title begins with another article."""
    text = str(named)
    if text[:4].lower() == "the ":
        text = text[4:]
    return "the " + text


def _words(text):
    """Lower-case words of `text` with punctuation and accents ignored, so that
    "Slope-Intercept Form" and "slope intercept form" compare equal."""
    plain = unicodedata.normalize("NFKD", str(text)).lower()
    plain = "".join(ch for ch in plain if not unicodedata.combining(ch))
    return re.findall(r"[^\W_]+", plain)


def _plain(text):
    return " ".join(_words(text))


def _data_error(detail):
    return EttaError("E_CURRICULUM_DATA", "The curriculum data is unusable: %s." % detail,
                     "Reinstall the skill; its data/curriculum folder is missing or damaged.")


# --- the curriculum ---------------------------------------------------------------

class Curriculum:
    """The curriculum as read from one data folder.

    Built from index.json alone; a domain file is opened the first time one of its authored
    records is asked for. A method that takes a concept id raises E_UNKNOWN_CONCEPT for an id that
    is not a concept, unless it says otherwise."""

    def __init__(self, data_dir=None):
        self.data_dir = data_dir or DATA_DIR
        self.files_read = []     # every data file opened so far, in order
        self._domain_data = {}
        self._records = {}       # by concept or project id: its full authored record
        self._ancestors = {}     # filled on demand, as is _closures
        self._closures = {}
        self._index = self._read(INDEX_FILE)
        try:
            self.curriculum_id = self._index.get("curriculum_id")
            self.version = self._index.get("version")
            self._concepts = self._index["concepts"]
            self._order = list(self._concepts)
            self._position = {cid: n for n, cid in enumerate(self._order)}
            self._domains = {d["domain"]: d for d in self._index["domains"]}
            self._modules = {m["id"]: m for d in self._index["domains"] for m in d["modules"]}
            self._in_domain = {name: [] for name in self._domains}
            self._in_module = {mid: [] for mid in self._modules}
            self._dependents = {cid: [] for cid in self._order}
            self._title_plain = {}
            for cid, entry in self._concepts.items():
                self._in_domain[entry["d"]].append(cid)
                self._in_module[entry["mod"]].append(cid)
                self._title_plain[cid] = _plain(entry["t"])
                for pre in entry["pre"]:
                    self._dependents[pre].append(cid)
            self._capstones = {}
            for name, entry in self._domains.items():
                if "capstone" in entry:
                    self._capstones[name] = entry["capstone"]
                else:   # an index that does not name them
                    self._capstones[name] = next(
                        (cid for cid in self._in_domain[name]
                         if self._concepts[cid].get("k") == CAPSTONE), None)
            self._projects = self._index["projects"]
        except (KeyError, TypeError, AttributeError) as exc:
            raise _data_error("%s is malformed (%r)" % (INDEX_FILE, exc))

    # --- lookups that need only the index -------------------------------------------
    # (Only `resolve` may open domain files: when nothing matches, it searches for the closest titles.)

    def ids(self):
        return list(self._order)

    def has(self, cid):
        return isinstance(cid, str) and cid in self._concepts

    def position(self, cid):
        """Place of the concept in canonical order (0 for the first). An id this curriculum does not
        know (a learner record may keep one from another version) sorts after all of them."""
        return self._position[cid] if self.has(cid) else len(self._order)

    def kind(self, cid):
        """"concept" (ordinary), "bridge" or "capstone"."""
        return self._entry(cid).get("k") or ORDINARY

    def capstone(self, domain):
        """Id of the subject's capstone concept, or None."""
        return self._capstones.get(domain) if isinstance(domain, str) else None

    def domain_prereqs(self, domain):
        """The subjects this subject builds on (empty for an unknown subject)."""
        entry = self._domains.get(domain) if isinstance(domain, str) else None
        return list((entry or {}).get("prerequisites") or [])

    def meta(self, cid):
        entry = self._entry(cid)
        return {"id": cid, "title": entry["t"], "domain": entry["d"],
                "module": entry["mod"],
                "module_title": self._modules[entry["mod"]]["title"],
                "tier": entry["tier"], "kind": entry.get("k") or ORDINARY,
                "prerequisites": list(entry["pre"])}

    def prereqs(self, cid):
        return list(self._entry(cid)["pre"])

    def dependents(self, cid):
        """Concepts that list `cid` as a direct prerequisite."""
        self._entry(cid)
        return list(self._dependents[cid])

    def ancestors(self, cid):
        """Every prerequisite, direct or not, in canonical order; `cid` itself excluded."""
        if cid not in self._ancestors:
            found = set()
            todo = list(self._entry(cid)["pre"])
            while todo:
                pre = todo.pop()
                if pre not in found:
                    found.add(pre)
                    todo.extend(self._concepts[pre]["pre"])
            found.discard(cid)
            self._ancestors[cid] = sorted(found, key=self._position.get)
        return list(self._ancestors[cid])

    def domain(self, cid):
        return self._entry(cid)["d"]

    def domain_rank(self, cid_or_domain):
        """1-based position of the domain in DOMAIN_ORDER; 0 if unknown."""
        if self.has(cid_or_domain):
            return _rank(self._concepts[cid_or_domain]["d"])
        return _rank(cid_or_domain)

    def domains(self):
        return copy.deepcopy(self._index["domains"])

    def module_concepts(self, module_id):
        """In canonical order; [] for an unknown module."""
        return list(self._in_module.get(module_id, ()))

    def domain_concepts(self, domain):
        """In canonical order; [] for an unknown subject."""
        return list(self._in_domain.get(domain, ()))

    def closure(self, domain):
        """Every concept in the domain plus everything those concepts depend on."""
        if domain not in self._closures:
            members = set(self._in_domain.get(domain, ()))
            for cid in list(members):
                members.update(self.ancestors(cid))
            self._closures[domain] = members
        return set(self._closures[domain])

    def resolve_domain(self, text):
        """Domain key for a key or display name ("Pre-Calculus" -> "precalculus")."""
        domain = self._domain_named(text)
        if domain is None:
            raise EttaError("E_UNKNOWN_DOMAIN", "There is no domain called %r." % (text,),
                            "Use one of: " + ", ".join(self._domains) + ".")
        return domain

    def outline(self, domain, module=None):
        """Modules of a domain with their concepts. `module` narrows it to one module, given as its
        number within the domain (3) or its id ("alg_m03")."""
        domain = self.resolve_domain(domain)
        wanted = None if module is None else str(module).strip().lower()
        if wanted and wanted.isdigit():
            wanted = str(int(wanted))
        out = []
        for entry in self._domains[domain]["modules"]:
            if wanted is not None and wanted not in (entry["id"], str(entry["order"])):
                continue
            concepts = [{"id": cid, "title": self._concepts[cid]["t"],
                         "tier": self._concepts[cid]["tier"],
                         "kind": self._concepts[cid].get("k") or ORDINARY}
                        for cid in self._in_module[entry["id"]]]
            out.append({"module": entry["id"], "title": entry["title"], "concepts": concepts})
        if not out:
            raise EttaError("E_UNKNOWN_MODULE",
                            "%s has no module %r." % (self._domains[domain]["display_name"], module),
                            "Modules are numbered 1 to %d." % len(self._domains[domain]["modules"]))
        return out

    def resolve(self, text):
        """Concept id for an id or a title. A title may be prefixed with its domain
        ("trigonometry: Applications of Vectors") to pick between look-alikes."""
        raw = str(text if text is not None else "").strip()
        if raw.lower() in self._concepts:
            return raw.lower()
        found = self._title_matches(self._order, raw)
        if not found and ":" in raw:
            prefix, rest = raw.split(":", 1)
            domain = self._domain_named(prefix)
            if domain is not None:
                found = self._title_matches(self._in_domain[domain], rest)
        if len(found) == 1:
            return found[0]
        if found:
            listed = "; ".join(self._label(cid) for cid in found[:CANDIDATES_LISTED])
            if len(found) > CANDIDATES_LISTED:
                listed += "; and %d more" % (len(found) - CANDIDATES_LISTED)
            raise EttaError("E_AMBIGUOUS_CONCEPT",
                            "%r matches %d concepts: %s." % (raw, len(found), listed),
                            "Use the concept id.")
        message = "No concept matches %r." % raw
        near = self.search(raw, limit=5) if raw else []
        if near:
            message += " Closest: " + "; ".join(self._label(hit["id"]) for hit in near) + "."
        raise EttaError("E_UNKNOWN_CONCEPT", message,
                        "Use a concept id; find it with: search TEXT, or outline DOMAIN.")

    def projects(self):
        """{project id: {"d": domain, "t": title, "req": [concept ids]}}"""
        return copy.deepcopy(self._projects)

    # --- lookups that open a domain file ---

    def concept(self, cid):
        """meta() plus the authored text."""
        out = self.meta(cid)
        record = self._record(out["domain"], cid)
        out["learning_objectives"] = list(record["learning_objectives"])
        out["error_patterns"] = list(record["error_patterns"])
        return out

    def project(self, pid):
        entry = self._projects.get(pid) if isinstance(pid, str) else None
        if entry is None:
            raise EttaError("E_UNKNOWN_PROJECT", "There is no project with id %r." % (pid,),
                            "List the projects with: project list.")
        record = self._record(entry["d"], pid)
        return {"id": pid, "title": record["title"], "domain": entry["d"],
                "description": record["description"],
                "required_concepts": list(record["required_concepts"]),
                "learning_objectives": list(record["learning_objectives"])}

    def search(self, text, domain=None, limit=8):
        """Concepts whose title contains every word of `text`, then concepts whose
        learning objectives do. Part of a word is enough ("deriv" finds derivatives)."""
        words = _words(text)
        if not words or limit <= 0:
            return []
        pool = self._order if domain is None else self._in_domain[self.resolve_domain(domain)]
        hits = [cid for cid in pool
                if all(word in self._title_plain[cid] for word in words)]
        if len(hits) < limit:
            in_title = set(hits)
            for cid in pool:
                if len(hits) >= limit:
                    break
                if cid in in_title:
                    continue
                record = self._record(self._concepts[cid]["d"], cid)
                objectives = _plain(" ".join(record["learning_objectives"]))
                if all(word in objectives for word in words):
                    hits.append(cid)
        return [{"id": cid, "title": self._concepts[cid]["t"], "domain": self._concepts[cid]["d"]}
                for cid in hits[:limit]]

    def validate(self):
        """Problems found in the shipped data (empty list = ok). Reads every file."""
        try:
            files = [self._domain_file(name) for name in self._domains]
            problems = check(self._index, files)
        except EttaError as exc:
            return [exc.message]
        except (KeyError, TypeError, AttributeError) as exc:
            return ["a curriculum file is malformed (%r)" % (exc,)]
        return problems

    # --- internals ---

    def _entry(self, cid):
        if not self.has(cid):
            raise EttaError("E_UNKNOWN_CONCEPT", "There is no concept with id %r." % (cid,),
                            "Find the id with: search TEXT, or outline DOMAIN.")
        return self._concepts[cid]

    def _label(self, cid):
        entry = self._concepts[cid]
        return '%s "%s" (%s)' % (cid, entry["t"], self._domains[entry["d"]]["display_name"])

    def _domain_named(self, text):
        wanted = _words(text)
        for name, entry in self._domains.items():
            if wanted in (_words(name), _words(entry["display_name"])):
                return name
        return None

    def _title_matches(self, pool, text):
        """Ids in `pool` whose title matches `text`, strictest reading first: the
        same title, then the same words ignoring punctuation, then a title that
        contains the phrase as whole words."""
        exact = text.strip().lower()
        phrase = _plain(text)
        if not phrase:
            return []
        readings = (
            lambda cid: self._concepts[cid]["t"].lower() == exact,
            lambda cid: self._title_plain[cid] == phrase,
            lambda cid: " %s " % phrase in " %s " % self._title_plain[cid],
        )
        for reading in readings:
            found = [cid for cid in pool if reading(cid)]
            if found:
                return found
        return []

    def _record(self, domain, item_id):
        self._domain_file(domain)
        if item_id not in self._records:
            raise _data_error("%s.json has no record for %s" % (domain, item_id))
        return self._records[item_id]

    def _domain_file(self, domain):
        if domain not in self._domain_data:
            data = self._read(domain + ".json")
            try:
                for module in data["modules"]:
                    for concept in module["concepts"]:
                        self._records[concept["id"]] = concept
                for project in data["projects"]:
                    self._records[project["id"]] = project
            except (KeyError, TypeError) as exc:
                raise _data_error("%s.json is malformed (%r)" % (domain, exc))
            self._domain_data[domain] = data
        return self._domain_data[domain]

    def _read(self, name):
        path = os.path.join(self.data_dir, name)
        try:
            with open(path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            raise _data_error("cannot read %s (%s)" % (name, exc))
        self.files_read.append(name)
        return data


_default = None


def default():
    """The shipped curriculum, loaded once per process."""
    global _default
    if _default is None:
        _default = Curriculum()
    return _default
