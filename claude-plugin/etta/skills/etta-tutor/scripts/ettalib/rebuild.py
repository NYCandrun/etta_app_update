"""The `rebuild` command: work the state out again from the history, and compare.

  run(home, state, cur, apply, now)   the command's reply; with `apply`, the one save it makes

The state is rebuilt by store.rebuild; this module owns the comparison with the snapshot, the
rule for when the rebuilt state may replace it, and the mending of a history with a hole in
it. Without `apply` nothing is written.

What a reviewer should hold this module to:
  - the history is only the better copy when it holds everything the snapshot does: a log
    that is short (a working copy carries one day of it, or a line was never copied back) is
    never applied over a snapshot that differs (E_LOG_INCOMPLETE), since replaying it would
    throw the learner's progress away;
  - a history with a hole in it is never rebuilt from: with `apply` the record is kept as it
    stands and written to the history as one whole-state event. A hole is a change skipped
    between two entries, or an entry that has lost its patch (store._tells_its_change): such
    an entry is never folded in as a change of nothing, so it is counted as missing here too;
  - one `rebuild --apply` is at most one store.commit, of the type "rebuild".

Reading order: `run`, then `_holes_to_mend` and `_mend_history`.
"""

from . import store, transfer
from .errors import EttaError

ROWS_SHOWN = 20                       # differing concept ids, and runs of lost changes, that the reply lists


def run(home, state, cur, apply, now):
    """Work the state out again from the history log and compare it with the snapshot `state`.

    With `apply` the snapshot is replaced by what the log gives, when the log holds everything
    the snapshot does. A log with a hole in it (doctor's history_holes) is mended instead: the
    record is kept as it stands and saved to the log as one whole-state event (_mend_history).
    The reply's "applied" says whether anything was saved."""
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

    # The log is only the better copy when it holds everything the snapshot does. A sandbox
    # copy carries one day of it, and a change whose history line was never copied back
    # leaves it short: replaying such a log would throw the learner's progress away.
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
    """The holes in this folder's history that `rebuild --apply` mends (store.history_holes),
    or an empty list: there are none, or the folder's link marks a week of the history as not
    held, which explains them, and bringing that week in is what fills them."""
    holes = store.history_holes(home)
    if holes and transfer.record_check(home, state)["history_not_held"]:
        return []
    return holes


def _mend_history(home, state, out, holes, now):
    """`rebuild --apply` in a folder whose history has holes: the reply `out` with what was done.

    Nothing can bring the lost entries back, and rebuilding from such a log would lose what
    they changed. So the record is kept as it stands and saved once more, as a "rebuild" event
    that holds the whole state: from that entry on the history can rebuild the record again,
    and doctor finds no hole. "history_mended" says which changes' entries are lost
    ("lost_changes", and "numbers": each run as [first, last], the first ROWS_SHOWN of them)
    and, under "say", what that means for the record, in words to relay."""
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
    # The event is the one a rebuild that replaces nothing would write: no section of the record changed.
    saved = store.commit(home, state, "rebuild", {"sections": [], "concepts": 0}, now)
    out["dirty"], out["removed"] = saved["dirty"], saved["removed"]
    out["applied"] = True
    out["history_mended"] = {"lost_changes": lost, "numbers": holes[:ROWS_SHOWN], "say": say}
    return out
