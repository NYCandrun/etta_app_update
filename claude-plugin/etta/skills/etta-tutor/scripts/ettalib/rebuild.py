"""The `rebuild` command: work the state out again from the history, and compare it with the snapshot.

Rules that must always hold:
  - a history that is short (a working copy carries one day of it, or a line was never copied back) is
    never applied over a snapshot that differs (E_LOG_INCOMPLETE): replaying it would throw the learner's
    progress away;
  - a history with a hole in it is never rebuilt from: with `apply` the record is kept as it stands and
    written to the history as one whole-state event. A hole is a change skipped between two entries, or an
    entry that has lost its patch (store._tells_its_change).
"""

from . import store, transfer
from .errors import EttaError

ROWS_SHOWN = 20


def run(home, state, cur, apply, now):
    """The command's reply; its "applied" says whether anything was saved. Without `apply` nothing is
    written."""
    current = state
    try:
        rebuilt = store.rebuild(home)
    except EttaError as exc:
        if exc.code != "E_STATE_UNRECOVERABLE":
            raise
        rebuilt = {"seq": -1}     # no log here at all: a sandbox copy before its first save
    skip = ("seq", "updated_at", "concepts")
    sections = sorted(key for key in set(current) | set(rebuilt)
                      if not key.startswith("_") and key not in skip
                      and current.get(key) != rebuilt.get(key))
    old_rows, new_rows = current.get("concepts") or {}, rebuilt.get("concepts") or {}
    # Curriculum order; ids this curriculum does not know (kept from an older one) last.
    rows = sorted((cid for cid in set(old_rows) | set(new_rows) if old_rows.get(cid) != new_rows.get(cid)),
                  key=lambda cid: (not cur.has(cid), cur.position(cid) if cur.has(cid) else 0, cid))
    out = {"identical": not sections and not rows, "sections_that_differ": sections,
           "concepts_that_differ": len(rows), "concept_ids": rows[:ROWS_SHOWN], "applied": False}

    ahead = max(0, int(current.get("seq") or 0) - int(rebuilt.get("seq") or 0))
    missing = int(rebuilt.get("_log_missing") or 0)
    if ahead or missing:
        out["log_incomplete"] = {"snapshot_ahead_by": ahead, "missing_events": missing}
        out["note"] = "The history log here holds less than the snapshot, so the snapshot is the copy to trust."
        if ahead:
            out["note"] += " The next saved change records the whole state in the log."
    holes = _holes_to_mend(home, current)
    if holes:
        if apply:
            return _mend_history(home, current, out, holes, now)
        out["note"] = (out.get("note", "") + " The log has lost changes among the entries it holds. If no fuller "
                       "copy of history/ exists to put back, rebuild --apply keeps the record as it stands and "
                       "writes the whole of it to the log as one entry.").strip()
    if ahead or missing:
        if apply and not out["identical"]:
            raise EttaError("E_LOG_INCOMPLETE",
                            "The history log here is missing %d change(s) the snapshot holds, so "
                            "rebuilding from it would lose progress." % (ahead + missing),
                            "Nothing was changed. Keep the snapshot and continue. If the snapshot "
                            "itself is wrong, restore a file from backups/ or an export instead.")
    if apply and not out["identical"]:
        payload = {"sections": sections, "concepts": len(rows)}
        saved = store.commit(home, rebuilt, "rebuild", payload, now)
        out["dirty"], out["removed"] = saved["dirty"], saved["removed"]
        out["applied"] = True
    return out


def _holes_to_mend(home, state):
    """The holes `rebuild --apply` mends. None when the folder's link marks a week of the history as not
    held: that explains them, and bringing the week in is what fills them."""
    holes = store.history_holes(home)
    if holes and transfer.record_check(home, state)["history_not_held"]:
        return []
    return holes


def _mend_history(home, state, out, holes, now):
    """Save the record once more as it stands, as a "rebuild" event that holds the whole state. Nothing
    can bring the lost entries back, and rebuilding without them would lose what they changed; from the
    new entry on, the history can rebuild the record again."""
    lost = sum(last - first + 1 for first, last in holes)
    say = ("The history has lost its entries for %d change%s, and they cannot be recovered from this folder."
           % (lost, "" if lost == 1 else "s"))
    gap = state.get("_log_gap")
    if gap:
        say += (" The record was recovered at the hole, so what the %d change(s) after it did is not in the "
                "record." % gap["unapplied"])
    elif state.get("_log_missing") or state.get("_recovered_from") == "history":
        say += (" The record was rebuilt from that history, so what those changes did is not in the record, "
                "and it may show less than the learner did.")
    else:
        say += " The record itself was not affected and holds what they did; only the history's account of them is gone."
    say += (" The whole record as it stands is now written to the history as one entry, so the history can "
            "rebuild it from here on.")
    state["_history_behind"] = True         # the save writes a whole-state event
    saved = store.commit(home, state, "rebuild", {"sections": [], "concepts": 0}, now)
    out["dirty"], out["removed"] = saved["dirty"], saved["removed"]
    out["applied"] = True
    out["history_mended"] = {"lost_changes": lost, "numbers": holes[:ROWS_SHOWN], "say": say}
    return out
