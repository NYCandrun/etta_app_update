"""Shared fakes for the engine tests (this file holds no tests itself).

FakeCurriculum is the smallest object session.py accepts in place of the real
curriculum; make_state builds a learner state dict in the shape of spec
section 2, with only the parts the engine reads.
"""

import os
import sys
from datetime import date, timedelta

SCRIPTS = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "etta-tutor", "scripts"))
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from ettalib import constants as C  # noqa: E402

TODAY = date(2026, 12, 20)


def days_ago(n):
    """ISO date n days before TODAY (negative n is in the future)."""
    return (TODAY - timedelta(days=n)).isoformat()


class FakeCurriculum:
    """concepts: list of (id, domain, [prerequisite ids]) in canonical order."""

    def __init__(self, concepts):
        self._order = [cid for cid, _, _ in concepts]
        self._domain = {cid: domain for cid, domain, _ in concepts}
        self._prereqs = {cid: list(prereqs) for cid, _, prereqs in concepts}

    def ids(self):
        return list(self._order)

    def prereqs(self, cid):
        return list(self._prereqs.get(cid, []))

    def dependents(self, cid):
        return [other for other in self._order if cid in self._prereqs[other]]

    def domain(self, cid):
        return self._domain[cid]

    def domain_rank(self, cid_or_domain):
        domain = self._domain.get(cid_or_domain, cid_or_domain)
        if domain in C.DOMAIN_ORDER:
            return C.DOMAIN_ORDER.index(domain) + 1
        return 0

    def ancestors(self, cid):
        seen, todo = set(), list(self.prereqs(cid))
        while todo:
            pid = todo.pop()
            if pid not in seen:
                seen.add(pid)
                todo.extend(self.prereqs(pid))
        return [other for other in self._order if other in seen]

    def closure(self, domain):
        out = set()
        for cid in self._order:
            if self._domain[cid] == domain:
                out.add(cid)
                out.update(self.ancestors(cid))
        return out

    def meta(self, cid):
        return {"id": cid, "title": "Title of " + cid, "domain": self._domain[cid],
                "module": "m1", "module_title": "Module", "tier": 1,
                "prerequisites": self.prereqs(cid)}


def make_state(concepts=None, profile="etta2", goal=30, new_per_session=3,
               target=None, last_active=None, onboarded=True):
    return {
        "settings": {"engine_profile": profile, "daily_goal_minutes": goal,
                     "new_concepts_per_session": new_per_session},
        "learner": {"target": target},
        "onboarding": {"complete": onboarded},
        "concepts": dict(concepts or {}),
        "streak": {"current": 0, "longest": 0, "last_active": last_active},
    }
