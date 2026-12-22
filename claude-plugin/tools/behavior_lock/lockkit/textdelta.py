"""Keeping the text of a file that changes a little at a time, without storing it whole each time.

A learner's state.json is rewritten by almost every command, and a day's history file grows
by a line each time. Storing every version whole would make a recording of several thousand
commands hundreds of megabytes large. So a version is stored as the lines that changed since
the version before it:

    delta(old_lines, new_lines) -> [[start, end, [lines]], ...]
    apply(old_lines, delta)     -> new_lines

Each entry replaces old_lines[start:end] with its lines; the entries are in order and do not
overlap. The delta does not have to be the smallest one, only correct and quick to make: it
is found from the lines that appear exactly once in both versions (as "patience" diffs do),
which in a JSON file written one key per line is nearly every line that names a key.
"""

import bisect


def delta(old, new):
    """The changes that turn the list of lines `old` into `new`."""
    out = []
    _between(old, new, 0, len(old), 0, len(new), out, anchors=True)
    return out


def apply(old, changes):
    """`old` with the changes of `delta` made."""
    out, position = [], 0
    for start, end, lines in changes:
        out.extend(old[position:start])
        out.extend(lines)
        position = end
    out.extend(old[position:])
    return out


def _between(old, new, a0, a1, b0, b1, out, anchors):
    """Add to `out` the changes that turn old[a0:a1] into new[b0:b1]."""
    while a0 < a1 and b0 < b1 and old[a0] == new[b0]:
        a0 += 1
        b0 += 1
    while a0 < a1 and b0 < b1 and old[a1 - 1] == new[b1 - 1]:
        a1 -= 1
        b1 -= 1
    if a0 == a1 and b0 == b1:
        return
    if a0 == a1 or b0 == b1 or not anchors:
        out.append([a0, a1, new[b0:b1]])
        return
    pairs = _anchors(old, new, a0, a1, b0, b1)
    if not pairs:
        out.append([a0, a1, new[b0:b1]])
        return
    at_a, at_b = a0, b0
    for i, j in pairs:
        _between(old, new, at_a, i, at_b, j, out, anchors=False)
        at_a, at_b = i + 1, j + 1
    _between(old, new, at_a, a1, at_b, b1, out, anchors=False)


def _anchors(old, new, a0, a1, b0, b1):
    """Pairs (i, j) of equal lines, rising in both, taken from the lines that appear exactly
    once in old[a0:a1] and exactly once in new[b0:b1]."""
    seen = {}
    for i in range(a0, a1):
        line = old[i]
        seen[line] = i if line not in seen else -1
    found = {}
    for j in range(b0, b1):
        line = new[j]
        if seen.get(line, -1) >= 0:
            found[line] = j if line not in found else -1
    pairs = sorted((seen[line], j) for line, j in found.items() if j >= 0)
    # The longest run of pairs whose second numbers rise too.
    tails, tail_at, before = [], [], [None] * len(pairs)
    for index, (_i, j) in enumerate(pairs):
        place = bisect.bisect_left(tails, j)
        if place == len(tails):
            tails.append(j)
            tail_at.append(index)
        else:
            tails[place] = j
            tail_at[place] = index
        before[index] = tail_at[place - 1] if place else None
    chosen = []
    index = tail_at[-1] if tail_at else None
    while index is not None:
        chosen.append(pairs[index])
        index = before[index]
    chosen.reverse()
    return chosen
