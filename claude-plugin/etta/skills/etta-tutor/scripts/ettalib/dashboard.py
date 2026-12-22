"""The learner's progress pages: dashboard.html and its text twin PROGRESS.md.

Both are snapshots written into the learner's folder from the saved state and,
for progress over time, from the history files (read here by the script; the
tutor never reads them). Nothing here changes the state. `progress_summary`
gives the same numbers in compact form for the tutor to quote in chat.

dashboard.html is one self-contained file: inline CSS and inline SVG, no
script, no links, nothing fetched. It follows the reader's light or dark
setting, folds to a single column on a phone and prints on white. A status is
always shown as a mark or shape AND a word, never by color alone. Every piece
of text that came from the learner, the tutor or the curriculum is escaped
before it goes into the page. Lists that grow with time are bounded (weeks of
progress shown, project submissions kept), so the page stays a sensible size
after years of study.

Optional parts of the state (badges, XP by day, project submissions, a quiz in
progress) are read defensively: when they are absent there is simply nothing
to show for them, so a state written by an older version still renders.

What this module must never do: change the state or the history, decide a status, a score
or a schedule (session, mastery and gamify decide; this module words and draws their
answers), or let text from the learner, the tutor or the curriculum into a page unescaped.

Invariants a reviewer should hold it to:
  - both pages are rendered from one `view` (_gather), so they cannot disagree;
  - text from the learner, the tutor or the curriculum goes through _e (HTML) or _m
    (Markdown) before it enters a page;
  - a mastery below the gate is never shown as the gate's percentage, and a mastery reads
    the same here as in a quiz result (mastery_percent, which rounds by mastery.percent_shown);
  - progress over time ends with this week as the saved state has it, so its last point
    matches the rest of the page (progress_series);
  - a missing or damaged optional part of the state shows as nothing, never as an error
    (_as_dict, _whole, _text).

Reading order: the public functions (progress_summary, generate, mastery_percent,
concept_label, progress_series); then _gather and what it calls, where every number is
worked out; then render_html and its _html_ sections in page order; then render_markdown
and its _md_ sections; the small helpers at the end are used throughout.
"""

import html
import math
from datetime import date, datetime, timedelta

from . import clock, session, store
from . import constants as C
from . import mastery as mastery_calc
from . import projects as projects_mod
from .errors import EttaError

HTML_FILE = "dashboard.html"
MARKDOWN_FILE = "PROGRESS.md"

# --- the projected finish date ---------------------------------------------------

# --- what is shown -----------------------------------------------------------------
PATTERNS_SHOWN = 8           # the rest are counted ("... and N more") and, on the page, folded away
PATTERN_CONCEPTS_SHOWN = 3
PROGRESS_WEEKS = 52         # weeks of progress over time on the page (older weeks are not drawn)
SUMMARY_TREND_WEEKS = 5     # weeks of progress over time in progress_summary
MD_PLAN_ITEMS = 8           # PROGRESS.md stays under 150 lines, so its lists are capped
MD_ACTIVE_CONCEPTS = 10
MD_PROJECTS = 8
MD_WEEKS = 6
MD_JOURNAL = 4
MD_BADGES_EARNED = 4
MD_BADGES_NEXT = 3
BADGES_NEXT = 6             # locked badges listed openly on the page; the rest fold away
DAYS_IN_WEEK = 7

# mark and word for each status; "placed" = counted as known by the placement check, never quizzed
STATUS_MARKS = {
    "completed": ("✓", "Completed"),
    "placed": ("✓", "Placed (unverified)"),
    "in_progress": ("•", "In progress"),
    "available": ("○", "Available"),
    "locked": ("🔒", "Locked"),
}
# the same four words for a whole subject (a subject is "completed" when every concept in it is)
SUBJECT_STATUSES = ("completed", "in_progress", "available", "locked")
PROJECT_MARKS = {
    "passed": ("✓", "Passed"),
    "submitted": ("•", "Submitted"),
    "available": ("○", "Available"),
    "locked": ("🔒", "Locked"),
}
KIND_WORDS = {"bridge": "Bridge", "capstone": "Capstone"}
PLAN_KIND_WORDS = {"review": "Review", "relearn": "Relearn", "check": "Check",
                   "continue": "Continue", "new": "New", "testout": "Test-out"}
# How the plan sentence counts each kind of queue item: (one, more than one), in this order.
PLAN_COUNT_WORDS = (("review", ("review", "reviews")), ("check", ("check", "checks")),
                    ("new", ("new concept", "new concepts")),
                    ("continue", ("lesson to finish", "lessons to finish")),
                    ("testout", ("test-out", "test-outs")))
RESUME_STEPS = {
    "finish_quiz": "Finish the quiz",
    "grade_quiz": "Quiz to grade",
    "finish_lesson": "Finish the lesson",
    "take_quiz": "Take the quiz",
    "retry": "Short retry",
    "review": "Review",
}
# what a quiz in progress that is not about one concept is called
QUIZ_TITLES = {"placement": "Placement check", "mixed": "Mixed review sheet",
               "milestone": "Monthly milestone review"}
JOURNAL_RESULTS = {"pass": ("✓", "Pass"), "revise": ("↻", "Revise")}
REVIEW_DUE = "review due"
PLACED_NOT_CHECKED = "placed, not yet checked"
NO_PATTERNS = "No mistake patterns recorded yet."
PROJECTS_OPEN_WHEN = "a project opens when the concepts it draws on are completed"
STARTING_POINT = "nothing earlier: a starting point"

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")

# --- the forecast chart (SVG user units) ---------------------------------------------
CHART_W, CHART_H = 640, 190
CHART_TOP, CHART_BOTTOM, CHART_SIDE = 26, 42, 8
COLUMN_MAX_WIDTH = 24
COLUMN_CORNER = 4

# --- the progress chart ----------------------------------------------------------------
TREND_W, TREND_H = 640, 220
TREND_LEFT, TREND_RIGHT, TREND_TOP, TREND_BOTTOM = 40, 44, 18, 34
TREND_TICKS = 4
TREND_LABEL_GAP = 40        # least room between two month labels on the time axis
SPARK_W, SPARK_H, SPARK_PAD = 104, 28, 4

# --- the subject map --------------------------------------------------------------------
MAP_MIN_W = 640
MAP_NODE_W, MAP_NODE_H = 144, 64
MAP_GAP_X, MAP_GAP_Y = 14, 34
MAP_SIDE, MAP_TOP = 16, 8
MAP_NAME_CHARS = 21         # characters per line of a subject name inside its box
MAP_NAME_LINES = 2
MAP_PORT_STEP = 16          # spacing of arrow ends along a box edge
MAP_LANE_MARGIN = 10        # room kept between a detouring arrow and a box
MAP_ARROW = 7               # arrowhead length

# Every table is written between these two, so that one too wide for a phone scrolls sideways
# inside its own box (.tablewrap) and the page does not.
TABLE_OPEN = '<div class="tablewrap"><table>'
TABLE_CLOSE = "</table></div>"

# Colors: one accent for every bar, meter and line (blue, checked for both themes),
# a paler step of the same blue for the unfilled track, gray inks for text, and a
# mid gray for the subject map's arrows. Print uses the light values on white.
CSS = """
:root{color-scheme:light dark;--page:#f9f9f9;--surface:#ffffff;--ink:#191919;--ink2:#666666;
--line:rgba(11,11,11,.10);--axis:#c2c2c2;--accent:#257de0;--track:#cce3fd;--good:#006c10;--edge:#8a8a8a}
@media (prefers-color-scheme:dark){:root{--page:#0b0b0b;--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;
--line:rgba(255,255,255,.10);--axis:#474747;--accent:#338ced;--track:#0e3d7e;--good:#53c556;--edge:#707070}}
*{box-sizing:border-box}
body{margin:0;background:var(--page);color:var(--ink);font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
.page{max-width:60rem;margin:0 auto;padding:1.5rem 1rem 3rem}
h1{font-size:1.75rem;line-height:1.2;margin:0 0 .25rem}
h2{font-size:1.125rem;line-height:1.3;margin:0 0 .75rem}
h3{font-size:.875rem;margin:0 0 .25rem}
p{margin:0 0 .5rem}
.muted,.eyebrow{color:var(--ink2)}
.eyebrow{font-size:.8125rem;margin:0 0 .25rem}
.small{font-size:.8125rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(9.5rem,1fr));gap:.75rem;margin:1.25rem 0 1rem}
.card,.tile{background:var(--surface);border:1px solid var(--line);border-radius:.75rem;padding:1rem 1.125rem}
.card{margin:0 0 1rem}
.resume{border-left:4px solid var(--accent)}
.resume p:last-child{margin:0}
.tile p{margin:0}
.tile .label,.tile .note{font-size:.8125rem;color:var(--ink2)}
.tile .value{font-size:1.75rem;font-weight:600;line-height:1.25}
.tile .value .about{font-size:1rem;font-weight:400;color:var(--ink2)}
.card h3{margin-top:1rem}
.bar{display:block;height:.5rem;border-radius:.25rem;background:var(--track);margin:.5rem 0}
.bar span{display:block;height:100%;border-radius:.25rem;background:var(--accent)}
.tag{display:inline-block;font-size:.75rem;font-weight:600;line-height:1.5;border:1px solid var(--axis);
border-radius:.25rem;padding:0 .375rem;white-space:nowrap}
.plan{margin:0;padding-left:1.5rem}
.plan li,.plain li{margin:.375rem 0}
.plain{list-style:none;margin:0;padding:0}
.notes{margin:.5rem 0 0;padding-left:1.25rem;font-size:.875rem}
.mark{display:inline-block;width:1.25rem;text-align:center}
.done{color:var(--good)}
.chart{overflow-x:auto}
.chart svg{display:block;width:100%;height:auto;min-width:32rem;max-width:44rem}
.chart .col{fill:var(--accent)}
.chart .base{stroke:var(--axis);stroke-width:1}
.chart text{fill:var(--ink2);font-size:13px;text-anchor:middle}
.chart .num,.chart .now{fill:var(--ink);font-weight:600}
.trend .grid{stroke:var(--line);stroke-width:1}
.trend .line{fill:none;stroke:var(--accent);stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.trend .area{fill:var(--accent);fill-opacity:.1}
.trend .dot{fill:var(--accent);stroke:var(--surface);stroke-width:2}
.trend .hit{fill:transparent}
.trend text.tick{text-anchor:end;font-size:12px}
.trend text.num{text-anchor:start}
.spark{display:inline-block;vertical-align:middle;width:6.5rem;height:1.75rem}
.spark .line{fill:none;stroke:var(--ink2);stroke-width:1.5;stroke-linejoin:round;stroke-linecap:round}
.spark .gate{stroke:var(--axis);stroke-width:1;stroke-dasharray:3 3}
.spark .dot{fill:var(--accent)}
.map svg{min-width:30rem}
.map .edge{fill:none;stroke:var(--edge);stroke-width:1.5}
.map .head{fill:var(--edge)}
.map .box{fill:var(--surface);stroke:var(--ink2);stroke-width:1.25}
.map .s-completed .box{fill:var(--track);stroke:var(--accent);stroke-width:2.5}
.map .s-in_progress .box{stroke:var(--accent);stroke-width:2}
.map .s-locked .box{stroke:var(--axis);stroke-width:1.5;stroke-dasharray:5 4}
.map .meter{fill:var(--track)}
.map .s-completed .meter{fill:var(--surface)}
.map .fill{fill:var(--accent)}
.map text.name{fill:var(--ink);font-size:12px;font-weight:600}
.map text.meta{fill:var(--ink2);font-size:11px}
.map .s-locked text.name{fill:var(--ink2);font-weight:400}
.badges{list-style:none;margin:0;padding:0;columns:2;column-gap:2rem}
.badges li{break-inside:avoid;padding:.1875rem 0;font-size:.875rem}
.tablewrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.875rem;margin-top:.5rem}
th,td{text-align:left;vertical-align:top;padding:.25rem .5rem .25rem 0;border-bottom:1px solid var(--line)}
td.n{font-variant-numeric:tabular-nums}
summary{cursor:pointer}
.domain summary{font-weight:600}
.domain .count{font-weight:400;color:var(--ink2);font-size:.875rem;margin-left:.5rem}
.domain .builds{display:block;font-weight:400;color:var(--ink2);font-size:.8125rem}
.module{margin:1rem 0 0}
.concepts{list-style:none;margin:0;padding:0;columns:2;column-gap:2rem}
.concepts li{break-inside:avoid;display:flex;flex-wrap:wrap;gap:0 .375rem;align-items:baseline;
padding:.1875rem 0;font-size:.875rem}
.concepts .mark{flex:none}
.concepts .name{flex:1 1 9rem;min-width:0}
.concepts .state{flex:none;color:var(--ink2);font-size:.8125rem}
.key{font-size:.8125rem;color:var(--ink2)}
.key>span{display:inline-block;white-space:nowrap;margin-right:.75rem}
footer{color:var(--ink2);font-size:.8125rem;margin-top:1.5rem}
@media (max-width:40rem){.concepts,.badges{columns:1}.concepts .state{margin-left:1.625rem}h1{font-size:1.5rem}}
@media print{:root{color-scheme:light;--page:#ffffff;--surface:#ffffff;--ink:#000000;--ink2:#444444;
--line:rgba(0,0,0,.15);--axis:#999999;--accent:#1b64be;--track:#cce3fd;--good:#006c10;--edge:#777777}
*{-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{font-size:11pt}.page{max-width:none;padding:0}
.tile,.resume,.module,.chart,tr{break-inside:avoid}h2,h3{break-after:avoid}
.chart,.tablewrap{overflow:visible}.chart svg{min-width:0;max-width:100%}}
"""


# =============================================================================
# Public API
# =============================================================================

def progress_summary(state, cur, today, home=None):
    """Compact progress numbers for chat.

    With `home`, also "weekly": the last SUMMARY_TREND_WEEKS weeks of progress
    over time ({"week_of", "completed", "average_mastery"}), rebuilt from the history.
    """
    today = _as_date(today)
    statuses = session.statuses(state, cur, today)
    out = _summary(state, cur, today, statuses)
    if home is not None:
        series = progress_series(home, state, cur, today, SUMMARY_TREND_WEEKS)
        out["weekly"] = [{"week_of": week, "completed": done,
                          "average_mastery": None if level is None else mastery_calc.round_mastery(level)}
                         for week, done, level in zip(series["weeks"], series["completed"],
                                                      series["mastery"])]
    return out


def generate(home, state, cur, today, now=None):
    """Write dashboard.html and PROGRESS.md into the learner's folder.

    `now` (default: the clock) is only used to tell whether a quiz in progress
    has expired, for the "pick up where you left off" line.
    """
    view = _gather(home, state, cur, _as_date(today), now or clock.now())
    paths = [store.write_text(home, HTML_FILE, render_html(view)),
             store.write_text(home, MARKDOWN_FILE, render_markdown(view))]
    return {"paths": paths, "dirty": list(paths)}


def mastery_percent(value):
    """A mastery score as a whole-number percentage, rounded half up.

    A score under the gate never shows as the gate's percentage or more (79.96%
    is shown as 79%, not 80%), so the number never claims a completion the
    engine has not granted. The rounding is mastery.percent_shown's, the one the
    quiz result uses, so a score reads the same wherever it is shown; this
    wrapper only adds the guard for a value that is not a number, and takes
    "at the gate" for "completed" (a subject's average has no such flag).
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 0
    held = mastery_calc.round_mastery(max(0.0, min(1.0, float(value))))
    return mastery_calc.percent_shown(held, mastery_calc.at_gate(held))


def concept_label(info, row=None):
    """(mark, words) for one concept's status, e.g. ("✓", "Completed · 85%").

    `info` is session.status(); `row` the learner's row for the concept. The
    mastery percentage is added once the concept has been quizzed.
    """
    placed = info["status"] == "completed" and info.get("unverified")
    mark, word = STATUS_MARKS["placed" if placed else info["status"]]
    row = row if isinstance(row, dict) else {}
    if _whole(row.get("attempts")) > 0:
        word += " · %d%%" % mastery_percent(row.get("mastery"))
    return mark, word


def progress_series(home, state, cur, today, weeks=PROGRESS_WEEKS):
    """Progress over time, week by week (weeks start on Monday), rebuilt from the history.

    For each of the last `weeks` weeks (fewer when the history is shorter), as it
    stood at the end of that week (this week: today, from the saved state):
      completed - concepts quizzed with mastery at or above the gate
                  (placed concepts count once a quiz has checked them);
      mastery   - the average mastery of the concepts started (quizzed at least once),
                  or None when nothing had been started.
    Returns {"weeks": [Monday dates], "completed": [...], "mastery": [...],
    "domains": {domain: {"completed": [...], "mastery": [...]}}}.
    """
    today = _as_date(today)
    this_week = _monday(today)
    domain_of = {cid: cur.domain(cid) for cid in cur.ids()}
    names = [entry["domain"] for entry in cur.domains()]

    snapshots = []          # (Monday, {domain: (completed, mastery sum, started)}), oldest first
    rows, current = {}, None
    for event in store.iter_events(home):
        day = clock.parse_date(event.get("date"))
        if day is not None:
            week = _monday(min(day, today))
            if current is None:
                current = week
            elif week > current:
                snapshots.append((current, _week_totals(rows, domain_of, names)))
                current = week
        _apply_rows(rows, event)
    if current is not None and current < this_week:
        snapshots.append((current, _week_totals(rows, domain_of, names)))
    # This week is read from the saved state, so the last point always matches the rest of the page.
    now_rows = {}
    for cid, row in _as_dict(state.get("concepts")).items():
        if isinstance(row, dict):
            now_rows[cid] = _summary_row(row)
    snapshots.append((this_week, _week_totals(now_rows, domain_of, names)))

    first = max(snapshots[0][0], this_week - timedelta(days=DAYS_IN_WEEK * (max(1, weeks) - 1)))
    out = {"weeks": [], "completed": [], "mastery": [],
           "domains": {name: {"completed": [], "mastery": []} for name in names}}
    week, latest, pointer = first, None, 0
    while week <= this_week:
        while pointer < len(snapshots) and snapshots[pointer][0] <= week:
            latest = snapshots[pointer][1]
            pointer += 1
        totals = latest or {name: (0, 0.0, 0) for name in names}
        done = sum(item[0] for item in totals.values())
        started = sum(item[2] for item in totals.values())
        level = sum(item[1] for item in totals.values()) / started if started else None
        out["weeks"].append(week.isoformat())
        out["completed"].append(done)
        out["mastery"].append(level)
        for name in names:
            d_done, d_sum, d_started = totals.get(name, (0, 0.0, 0))
            out["domains"][name]["completed"].append(d_done)
            out["domains"][name]["mastery"].append(d_sum / d_started if d_started else None)
        week += timedelta(days=DAYS_IN_WEEK)
    return out


# =============================================================================
# Gathering the numbers
# =============================================================================

def _summary(state, cur, today, statuses):
    """The numbers of progress_summary (without "weekly"): concept counts, each subject, the path to
    the target, gamification, the review forecast and the mistake patterns to watch."""
    from . import gamify   # gamify imports session; imported when first needed

    domains = []
    for entry in cur.domains():
        ids = cur.domain_concepts(entry["domain"])
        domains.append({"domain": entry["domain"], "display_name": entry["display_name"],
                        "completed": _n_completed(ids, statuses), "placed": _n_placed(ids, statuses),
                        "total": len(ids)})
    patterns = _pattern_tally(state, cur)
    return {
        "date": today.isoformat(),
        "counts": session.counts(state, cur, today),
        "domains": domains,
        "target": _target(state, cur, today, statuses),
        "gamification": gamify.summary(state, today),
        "forecast": session.forecast(state, cur, today, C.FORECAST_SUMMARY_DAYS),
        "patterns_to_watch": patterns["ranked"][:PATTERNS_SHOWN],
        "patterns_more": max(0, len(patterns["ranked"]) - PATTERNS_SHOWN),   # labels not shown
        "mistakes_total": patterns["mistakes"],      # every recorded mistake, repeats counted
    }


def _target(state, cur, today, statuses):
    """Progress along the path to the learner's target domain (or the whole curriculum).

    The path follows the learner's route, as session.pace counts it: on the direct route
    it is the target and everything it builds on (its closure); on the full route, every
    subject up to and including the target, in course order, and anything the target rests
    on beyond them. `description` says which in words.
    """
    domain = _as_dict(state.get("learner")).get("target")
    names = _domain_names(cur)
    route = _as_dict(state.get("settings")).get("route") or C.ROUTE_DEFAULT
    if isinstance(domain, str) and domain in names:
        name = names[domain]
        if route == "direct":
            on_path = cur.closure(domain)
            ids = [cid for cid in cur.ids() if cid in on_path]
            earlier = len(ids) - len(cur.domain_concepts(domain))
            description = "%s and the %s it builds on" % (name, _count(earlier, "earlier concept"))
            if earlier <= 0:
                description = "%s on its own: it builds on nothing earlier" % name
        else:
            rank = cur.domain_rank(domain)
            on_path = set(cur.closure(domain))
            ids = [cid for cid in cur.ids() if cur.domain_rank(cur.domain(cid)) <= rank or cid in on_path]
            description = "every subject up to and including %s" % name
    else:
        domain, ids, name = None, cur.ids(), "the whole curriculum"
        description = "the whole curriculum"
    completed = _n_completed(ids, statuses)
    finish, note = _projection(state, ids, statuses, completed, today)
    return {"domain": domain, "display_name": name, "description": description,
            "held": sum(1 for cid in ids if session.held(state, cur, cid, today)),
            "completed": completed, "placed": _n_placed(ids, statuses), "total": len(ids),
            "projected_finish": finish, "projection_note": note}


def _path_sentence(target):
    """"N of M concepts completed (P%)", with how many of them are only placed."""
    done, total = target["completed"], target["total"]
    sentence = "%d of %d concepts completed (%d%%" % (done, total, _percent(done, total))
    if target.get("placed"):
        sentence += "; %d of them %s" % (target["placed"], PLACED_NOT_CHECKED)
    return sentence + ")."


def _projection(state, ids, statuses, completed, today):
    """(finish date or None, an honest sentence about it).

    Pace is the number of path concepts completed in the last C.PACE_WINDOW_DAYS
    days: by the row's `completed_on` date when the quiz flow recorded one,
    otherwise only when the concept was also started inside the window (so a
    concept begun earlier and finished recently is not counted, and the
    projection errs on the late side rather than the early one).
    """
    remaining = len(ids) - completed
    if remaining <= 0:
        return None, "Every concept on this path is completed."
    started = clock.parse_iso(state.get("created_at"))
    history_days = clock.days_between(clock.today(state.get("settings"), started), today) if started else 0
    if history_days is None or history_days < C.PACE_MIN_HISTORY_DAYS:
        return None, ("Not enough data yet. A projected finish date appears after %d days of study history, "
                      "once a concept has been completed by quiz in the last %d days."
                      % (C.PACE_MIN_HISTORY_DAYS, C.PACE_WINDOW_DAYS))
    window = min(C.PACE_WINDOW_DAYS, history_days)
    recent = 0
    concepts = _as_dict(state.get("concepts"))
    for cid in ids:
        row = _as_dict(concepts.get(cid))
        if statuses[cid]["status"] != "completed" or not _whole(row.get("attempts")):
            continue
        finished = clock.parse_date(row.get("completed_on"))
        began = finished.isoformat() if finished else _first_worked(row)
        age = clock.days_between(began, today) if began else None
        if age is not None and 0 <= age < window:
            recent += 1
    if recent == 0:
        return None, "No concepts completed in the last %d days, so there is no pace to project from." % window
    days_needed = int(math.ceil(remaining * window / float(recent)))
    finish = clock.add_days(today, days_needed)
    return finish.isoformat(), ("At your recent pace (%s completed in the last %d days), around %s. "
                                "A rough estimate that moves as your pace does."
                                % (_count(recent, "concept"), window, _long_date(finish)))


def _first_worked(row):
    """The day the learner first worked on a concept, when the state can tell."""
    dates = [str(d)[:10] for d in (row.get("lesson_started"), row.get("lesson_done")) if clock.parse_date(d)]
    if dates:
        return min(dates)
    if row.get("attempts") == 1:
        return row.get("last_attempt")   # tested out or quizzed without a lesson
    return None


def _patterns(state, cur):
    """The mistake patterns seen most often across all concepts, most frequent first
    (the first PATTERNS_SHOWN of them)."""
    return _pattern_tally(state, cur)["ranked"][:PATTERNS_SHOWN]


def _pattern_tally(state, cur):
    """{"ranked": every mistake pattern still live, most frequent first, then most recently
    seen; "mistakes": every recorded mistake, repeats counted}. A mistake its concept's
    later quizzes have settled (session.mistake_settled) is counted but is not a pattern
    to watch.

    Each pattern carries its count, the day last seen, the concepts it was seen in
    (the first PATTERN_CONCEPTS_SHOWN in course order) and the note of its newest example.
    """
    tally = {}
    total = 0
    for cid, row in _as_dict(state.get("concepts")).items():
        if not cur.has(cid) or not isinstance(row, dict):
            continue
        for mistake in row.get("mistakes") or []:
            if not isinstance(mistake, dict):
                continue
            seen = mistake.get("count")
            seen = seen if isinstance(seen, int) and not isinstance(seen, bool) and seen > 0 else 1
            total += seen
            label = mistake.get("pattern")
            if not isinstance(label, str) or session.mistake_settled(row, mistake):
                continue
            label = " ".join(label.replace("_", " ").lower().split())
            if not label:
                continue
            entry = tally.setdefault(label, {"pattern": label, "count": 0, "last_seen": "", "ids": [],
                                             "note": None, "_noted": ""})
            entry["count"] += seen
            when = str(mistake.get("date") or "")
            entry["last_seen"] = max(entry["last_seen"], when)
            note = _text(mistake.get("note"))
            if note and (entry["note"] is None or when > entry["_noted"]):
                entry["note"], entry["_noted"] = note, when
            if cid not in entry["ids"]:
                entry["ids"].append(cid)
    ranked = sorted(tally.values(), key=lambda e: e["pattern"])
    ranked.sort(key=lambda e: (e["count"], e["last_seen"]), reverse=True)
    out = []
    for entry in ranked:
        ids = sorted(entry["ids"], key=lambda cid: _position(cur, cid))[:PATTERN_CONCEPTS_SHOWN]
        out.append({"pattern": entry["pattern"], "count": entry["count"],
                    "last_seen": entry["last_seen"] or None,
                    "concepts": [cur.meta(cid)["title"] for cid in ids],
                    "note": entry["note"]})
    return {"ranked": out, "mistakes": total}


def _gather(home, state, cur, today, now):
    """Everything both pages show, worked out once."""
    statuses = session.statuses(state, cur, today)
    concepts = _as_dict(state.get("concepts"))
    names = _domain_names(cur)
    series = progress_series(home, state, cur, today)
    domains = []
    for entry in cur.domains():
        modules = []
        for module in entry["modules"]:
            rows = []
            for cid in cur.module_concepts(module["id"]):
                info = statuses[cid]
                row = _as_dict(concepts.get(cid))
                placed = info["status"] == "completed" and info["unverified"]
                attempted = _whole(row.get("attempts")) > 0
                rows.append({"id": cid, "title": cur.meta(cid)["title"],
                             "status": "placed" if placed else info["status"],
                             "review_due": info["review_due"], "kind": _kind(cur, cid),
                             "mastery": row.get("mastery", 0.0) if attempted else None})
            modules.append({"title": module["title"], "concepts": rows})
        key = entry["domain"]
        ids = cur.domain_concepts(key)
        trend = series["domains"].get(key, {"completed": [], "mastery": []})
        domains.append({"domain": key, "display_name": entry["display_name"],
                        "completed": _n_completed(ids, statuses), "placed": _n_placed(ids, statuses),
                        "total": len(ids), "modules": modules,
                        "status": _subject_status(ids, statuses),
                        "builds_on": [d for d in _domain_prereqs(cur, entry) if d in names],
                        "mastery": trend["mastery"][-1] if trend["mastery"] else None,
                        "trend": trend})
    summary = _summary(state, cur, today, statuses)
    return {
        "patterns_folded": _pattern_tally(state, cur)["ranked"][PATTERNS_SHOWN:],
        "today": today,
        "learner": _as_dict(state.get("learner")),
        "summary": summary,
        "resume": _resume(home, state, cur, today, now),
        "onboarded": bool(_as_dict(state.get("onboarding")).get("complete")),
        "plan": _plan(session.build(state, cur, today), cur),
        "forecast": session.forecast(state, cur, today, C.FORECAST_PAGE_DAYS),
        "projects": projects_mod.listing(state, cur, today),
        "journal": _journal(state, cur),
        "badges": _badges(state),
        "series": series,
        "domains": domains,
        "names": names,
        "titles": {cid: cur.meta(cid)["title"] for cid in cur.ids()},
    }


def _plan(plan, cur):
    """session.build()'s plan, each queue item sure to carry kind, title, domain and minutes.

    An item added after the engine stage (a "check" is {"kind", "id", "for"}) may come
    without them.
    """
    queue = []
    for item in plan.get("queue") or []:
        if not isinstance(item, dict):
            continue
        item = dict(item)
        cid = item.get("id")
        known = isinstance(cid, str) and cur.has(cid)
        if not _text(item.get("title")):
            item["title"] = cur.meta(cid)["title"] if known else _text(cid) or "?"
        if not item.get("domain"):
            item["domain"] = cur.domain(cid) if known else ""
        if not item.get("kind"):
            item["kind"] = "new"
        if not _is_number(item.get("est_minutes")):
            item["est_minutes"] = C.REVIEW_MINUTES if item["kind"] in ("review", "check") else 0
        queue.append(item)
    return dict(plan, queue=queue)


def _subject_status(ids, statuses):
    """completed (every concept), in_progress (anything begun or credited), available, locked."""
    found = [statuses[cid]["status"] for cid in ids]
    if found and all(name == "completed" for name in found):
        return "completed"
    if any(name in ("completed", "in_progress") for name in found):
        return "in_progress"
    if "available" in found:
        return "available"
    return "locked"


def _resume(home, state, cur, today, now):
    """session.resume(), told about the quiz in progress; with the subject's name added."""
    item = session.resume(state, cur, today, pending=_pending_quiz(home, state, now))
    if not isinstance(item, dict):
        return None
    item = dict(item)
    cid = item.get("id")
    item["domain"] = cur.domain(cid) if cid and cur.has(cid) else None
    return item


def _pending_quiz(home, state, now):
    """The quiz in progress in the shape session.resume() reads, or None (none, expired or unreadable,
    or a stray copy of a quiz that is already recorded: nothing of that one is left to pick up).

    A damaged pending file needs no catch here: quizflow.status answers "damaged" for it, with no
    quiz id. Only a refusal the engine words itself, or a file that cannot be opened, is taken as
    "no quiz"; any other exception is a fault in the code and is left to show."""
    from . import quizflow   # only needed here; quizflow pulls in grading and charts
    try:
        live = quizflow.status(home, state, now)
    except (EttaError, OSError):   # must not stop the learner seeing their progress
        return None
    if not isinstance(live, dict) or not live.get("pending") or not live.get("quiz_id"):
        return None
    if live.get("already_recorded"):
        return None
    try:
        raw = _as_dict(store.read_pending(home))
    except (EttaError, OSError):   # read just above by quizflow; a race with a writer leaves only the title unknown
        raw = {}
    ref = _as_dict(live.get("concept"))
    title = (_text(ref.get("title")) or _text(live.get("title")) or _text(raw.get("title"))
             or QUIZ_TITLES.get(live.get("kind")) or "Quiz in progress")
    return {"quiz_id": live["quiz_id"], "phase": live.get("phase"),
            "concept": ref.get("id"), "title": title}


def _badges(state):
    """gamify.badges(state) as the pages show it: [{"name", "earned", "requirement"}] in gamify's order.

    "earned" is the date the badge was earned, None while it is locked, or "" when the state
    says earned without a date that can be read (the one part that comes from the learner's
    state, so the one part read with care). A fault in gamify.badges is not caught here.
    """
    from . import gamify
    out = []
    for badge in gamify.badges(state):
        parsed = clock.parse_date(badge["earned"]) if isinstance(badge["earned"], str) else None
        if parsed is not None:
            earned = parsed.isoformat()
        else:
            earned = "" if badge["earned"] is True else None   # "": earned, date not known
        out.append({"name": _text(badge["name"]), "earned": earned, "requirement": _text(badge["requirement"])})
    return out


def _journal(state, cur):
    """Every recorded project submission, newest first: {"date","project","domain","score","result","headline"}."""
    known = cur.projects()
    entries = []
    for pid, record in _as_dict(state.get("projects")).items():
        submissions = record.get("submissions") if isinstance(record, dict) else None
        if not isinstance(submissions, list):
            continue
        project = _as_dict(known.get(pid))
        title = project.get("t") or str(pid)
        for item in submissions[:C.SUBMISSIONS_KEPT]:
            if not isinstance(item, dict):
                continue
            score = item.get("score")
            score = score if isinstance(score, (int, float)) and not isinstance(score, bool) else None
            entries.append({"date": _date_text(item.get("date")), "project": title,
                            "domain": project.get("d"), "score": score,
                            "result": _submission_result(item.get("status"), score),
                            "headline": _text(item.get("headline"))})
    entries.sort(key=lambda e: e["project"])
    entries.sort(key=lambda e: e["date"], reverse=True)
    return entries


def _submission_result(status, score):
    """"pass" or "revise" for one journal entry: by its stored status when it has one, else by
    whether its score reaches the passing score."""
    if isinstance(status, str) and status.strip().lower() in ("passed", "pass"):
        return "pass"
    if isinstance(status, str) and status.strip():
        return "revise"
    return "pass" if score is not None and score >= C.PROJECT_PASS_SCORE else "revise"


# --- progress over time, from the history ---------------------------------------------

def _apply_rows(rows, event):
    """Fold one history event into {concept id: (attempts, mastery)}.

    A patch carries each changed concept's whole row (null when removed); an event
    marked "full" carries every row. Events an import brought ("compact") carry only
    a summary of each row, which holds the two fields read here.
    """
    patch = event.get("patch")
    if not isinstance(patch, dict):
        return
    if event.get("full"):
        rows.clear()
    changed = patch.get("concepts")
    if not isinstance(changed, dict):
        return
    for cid, row in changed.items():
        if isinstance(row, dict):
            rows[cid] = _summary_row(row)
        else:
            rows.pop(cid, None)


def _summary_row(row):
    """(attempts, mastery held to 0..1) of a concept row: the two fields progress over time reads."""
    mastery = row.get("mastery")
    if isinstance(mastery, bool) or not isinstance(mastery, (int, float)) or not math.isfinite(mastery):
        mastery = 0.0
    return (_whole(row.get("attempts")), max(0.0, min(1.0, float(mastery))))


def _week_totals(rows, domain_of, names):
    """{domain: (completed, sum of mastery over started concepts, started)} for one moment."""
    totals = {name: [0, 0.0, 0] for name in names}
    for cid, (attempts, mastery) in rows.items():
        domain = domain_of.get(cid)
        if domain not in totals or attempts <= 0:
            continue   # an id this curriculum does not know, or a concept not started
        entry = totals[domain]
        entry[2] += 1
        entry[1] += mastery
        if mastery_calc.at_gate(mastery):
            entry[0] += 1
    return {name: tuple(entry) for name, entry in totals.items()}


# =============================================================================
# dashboard.html
# =============================================================================

def render_html(view):
    """The whole of dashboard.html for a gathered `view`. A section with nothing to show is left out."""
    name = _text(view["learner"].get("name"))
    title = "Etta progress - %s" % name if name else "Etta progress"
    parts = [
        "<!DOCTYPE html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>%s</title>" % _e(title), "<style>%s</style>" % CSS, "</head>", "<body>", '<main class="page">',
        _html_header(view), _html_resume(view), _html_tiles(view), _html_plan(view), _html_path(view),
        _html_subjects(view), _html_progress(view), _html_forecast(view), _html_patterns(view),
        _html_badges(view), _html_projects(view), _html_curriculum(view),
        "<footer><p>A snapshot written by Etta on %s. Study minutes are estimates, worked out from the "
        "gaps between your activity in sessions, so they are always \"about\". Ask Etta for your "
        "dashboard to refresh this page.</p></footer>" % _e(_long_date(view["today"])),
        "</main>", "</body>", "</html>", ""]
    return "\n".join(part for part in parts if part)


def _html_header(view):
    """The page's heading: the date, the learner's name, their goal and the subject they work toward."""
    learner = view["learner"]
    name = _text(learner.get("name"))
    facts = []
    if _text(learner.get("goal")):
        facts.append("Goal: %s" % _e(_text(learner["goal"])))
    target = view["summary"]["target"]
    if target["domain"]:
        facts.append("Working toward %s" % _e(target["display_name"]))
    out = ["<header>", '<p class="eyebrow">Etta · %s</p>' % _e(_long_date(view["today"])),
           "<h1>%s</h1>" % (_e(name) if name else "Your progress")]
    if facts:
        out.append('<p class="muted">%s</p>' % " · ".join(facts))
    out.append("</header>")
    return "\n".join(out)


def _html_resume(view):
    """The "Pick up where you left off" card. Before onboarding is complete, and with nothing
    half-finished, there is no card; after it, the card says that nothing is half-finished."""
    item = view["resume"]
    if item is None:
        if not view["onboarded"]:
            return ""
        return ('<section class="card resume" aria-label="Pick up where you left off">'
                '<p class="eyebrow">Pick up where you left off</p>'
                "<p>Nothing is half-finished: today's plan below is the place to start.</p></section>")
    where = view["names"].get(item.get("domain"), "")
    details = " · ".join(part for part in (where, _text(item.get("reason"))) if part)
    return ('<section class="card resume" aria-label="Pick up where you left off">'
            '<p class="eyebrow">Pick up where you left off</p>'
            '<p><span class="tag">%s</span> <strong>%s</strong> <span class="muted small">%s</span></p></section>'
            % (_e(RESUME_STEPS.get(item.get("step"), "Continue")), _e(_text(item.get("title"))), _e(details)))


def _html_tiles(view):
    """The figures at the top: level, day streak, this week, study today and, when gamify reports
    it, XP today against the 7-day average."""
    game = _as_dict(view["summary"]["gamification"])
    level = _as_dict(game.get("level"))
    streak = _as_dict(game.get("streak"))
    week = _as_dict(game.get("week"))
    into, cost = _whole(level.get("xp_into_level")), _whole(level.get("xp_for_next"))
    minutes, goal = _whole(game.get("minutes_today")), _whole(game.get("goal_minutes"))
    days, days_goal = _whole(week.get("active_days_this_week")), _whole(week.get("days_per_week"))

    level_note = "%s · %s XP" % (_e(_text(level.get("title"))), _thousands(_whole(game.get("xp"))))
    week_note = "study days · about %d min" % _whole(week.get("minutes_this_week"))
    if _whole(week.get("week_streak")) > 0:
        week_note += " · %s on target" % _count(_whole(week["week_streak"]), "week")
    study_note = "goal %d min · estimated from your activity" % goal
    if game.get("break_suggested") is True:
        study_note += " · a good moment for a break"
    tiles = [
        _tile("Level", str(_whole(level.get("level")) or 1), level_note,
              _bar(into, cost, "%d of %d XP toward the next level" % (into, cost)) if cost > 0 else ""),
        _tile("Day streak", str(_whole(streak.get("current"))),
              "longest %s" % _count(_whole(streak.get("longest")), "day")),
        _tile("This week", "%d of %d" % (days, days_goal), week_note,
              _bar(days, days_goal, "%d of %d study days this week" % (days, days_goal))),
        _tile("Study today", "%d min" % minutes, study_note,
              _bar(minutes, goal, "about %d of %d minutes today, estimated" % (minutes, goal)), about=True),
    ]
    xp_today = _xp_today(game)
    if xp_today is not None:
        tiles.append(_tile("XP today", str(xp_today[0]), _e(_xp_comparison(*xp_today))))
    return '<section class="tiles" aria-label="At a glance">\n%s\n</section>' % "\n".join(tiles)


def _xp_today(game):
    """(XP today, 7-day average) from gamify.summary(), or None when it does not report them."""
    today, average = game.get("xp_today"), game.get("xp_7day_average")
    if not _is_number(today) or not _is_number(average):
        return None
    return int(today), float(average)


def _xp_comparison(today, average):
    """Today's XP set against the 7-day average, in words ("above your 7-day average of 12.5 a day")."""
    shown = _one_decimal(average)
    if average <= 0:
        return "7-day average: 0 a day"
    if today > average:
        side = "above"
    elif today < average:
        side = "below"
    else:
        return "level with your 7-day average of %s a day" % shown
    return "%s your 7-day average of %s a day" % (side, shown)


def _tile(label, value, note, bar="", about=False):
    """One figure at the top of the page. `note` and `bar` are HTML already.

    `about` marks an estimate: the figure is preceded by a small "about".
    """
    shown = ('<span class="about">about</span> ' if about else "") + _e(value)
    return ('<div class="tile"><p class="label">%s</p><p class="value">%s</p>%s<p class="note">%s</p></div>'
            % (_e(label), shown, bar, note))


def _bar(part, whole, label):
    """A thin meter. `label` says the same thing in words for screen readers."""
    share = 0.0 if whole <= 0 else max(0.0, min(1.0, part / float(whole)))
    return ('<span class="bar" role="img" aria-label="%s"><span style="width:%.1f%%"></span></span>'
            % (_e(label), 100 * share))


def _html_plan(view):
    """Today's plan: the sentence that sums it up, the queue item by item, and any notes."""
    plan = view["plan"]
    out = ['<section class="card">', "<h2>Today's plan</h2>", "<p>%s</p>" % _e(_plan_sentence(plan))]
    if plan["queue"]:
        out.append('<ol class="plan">')
        for item in plan["queue"]:
            out.append('<li><span class="tag">%s</span> <strong>%s</strong> <span class="muted small">'
                       "%s · about %d min · %s</span></li>"
                       % (_e(PLAN_KIND_WORDS.get(item["kind"], item["kind"])), _e(item["title"]),
                          _e(view["names"].get(item["domain"], item["domain"])),
                          _whole(item.get("est_minutes")), _e(_plan_why(item, view))))
        out.append("</ol>")
    notes = _plan_notes(plan)
    if notes:
        out.append('<ul class="notes">%s</ul>' % "".join("<li>%s</li>" % _e(note) for note in notes))
    out.append("</section>")
    return "\n".join(out)


def _plan_why(item, view):
    """Why a queue item is in the plan. A check also names the concept it comes before, unless the
    engine's own words already say so."""
    why = _text(item.get("why"))
    if item.get("kind") == "check" and item.get("for") in view["titles"]:
        before = "a quick check before %s" % view["titles"][item["for"]]
        if before not in why:   # the engine's own `why` usually says it already
            why = "; ".join(part for part in (why, before) if part)
    return why


def _plan_sentence(plan):
    """One or two sentences that sum up today's plan: what it holds and how long it takes, or why
    it is empty, with what the plan's mode adds (a first run, catching up, everything completed)."""
    mode = plan["mode"]
    if mode == "first_run":
        return ("The placement check has not been done yet. Ask Etta to start: it takes about ten minutes "
                "and decides where you begin (you can also skip it).")
    if not plan["queue"]:
        text = "Every concept is completed." if mode == "finished" else "Nothing is due today."
        if plan.get("next_due"):
            text += " Next review: %s." % _long_date(clock.parse_date(plan["next_due"]))
        return text
    # The engine's n_review counts a check with the reviews (other code reads it so); the
    # page counts checks on their own, since a check is a measurement, not a review, and
    # a lesson already begun on its own, since it is not a new concept.
    kinds = {}
    for item in plan["queue"]:
        kind = item.get("kind") if isinstance(item, dict) else None
        kind = "review" if kind == "relearn" else kind
        kinds[kind] = kinds.get(kind, 0) + 1
    reviews = kinds.get("review", 0)
    parts = []
    for kind, (one, many) in PLAN_COUNT_WORDS:
        n = kinds.pop(kind, 0)
        if n:
            parts.append("%d %s" % (n, one if n == 1 else many))
    others = sum(kinds.values())
    if others:
        parts.append(_count(others, "other item"))
    listed = ", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else "".join(parts)
    text = "%s, about %d minutes." % (listed or _count(len(plan["queue"]), "item"),
                                      plan["estimated_minutes"])
    if mode == "catch_up":
        text = ("Catch-up session: %s due in all, so reviews come first and nothing new is added today. "
                % _count(plan["n_due_total"], "review")) + text
    elif mode in ("finished", "maintenance"):
        text = "Every concept is completed; these reviews keep it fresh. " + text
    elif plan["n_due_total"] > reviews:
        later = plan["n_due_total"] - reviews
        text += " %d more %s due and will follow in later sessions." % (
            later, "review is" if later == 1 else "reviews are")
    return text


def _plan_notes(plan):
    """The extra things a plan may say: over the goal, a mixed sheet, the milestone, settling in."""
    notes = []
    over = _whole(plan.get("over_goal_by"))
    if over > 0 and plan["queue"]:
        notes.append("That is about %d minutes over your daily goal of %d, %s."
                     % (over, _whole(plan.get("goal_minutes")), _over_goal_reason(plan["queue"])))
    mixed = _as_dict(plan.get("mixed_option"))
    if isinstance(mixed.get("concepts"), list) and len(mixed["concepts"]) > 1:
        notes.append("%d of the reviews can be taken together as one mixed sheet (about %d min)."
                     % (len(mixed["concepts"]), _whole(mixed.get("est_minutes"))))
    if _as_dict(plan.get("milestone")).get("due"):
        notes.append("The monthly milestone review is due: a short look back across what you have completed.")
    if plan.get("consolidate") and plan.get("weekly_new"):
        notes.append("One new concept today although some recent ones are still settling: nothing new "
                     "has been started for a week and most of your recent quizzes are passing. The ones "
                     "still settling keep their reviews.")
    elif plan.get("consolidate"):
        notes.append("No new concept today: the recent ones need to settle first.")
    return notes


def _over_goal_reason(queue):
    """Why a plan may run over the goal, from what it holds (references/engine.md, the daily plan)."""
    kinds = set(_as_dict(item).get("kind") for item in queue)
    if "continue" in kinds:
        return "so that the lesson already begun is finished"
    if "new" in kinds:
        return "so that a short daily goal still has room for something new"
    return "so that reviews which have waited are not left waiting longer"


def _html_path(view):
    """The path to the target: a meter, how much of it is completed, what the path covers and the
    projected finish."""
    target = view["summary"]["target"]
    done, total = target["completed"], target["total"]
    heading = "Path to %s" % target["display_name"] if target["domain"] else "Path through the whole curriculum"
    sentence = _path_sentence(target)
    placed = view["summary"]["counts"].get("unverified", 0)
    out = ['<section class="card">', "<h2>%s</h2>" % _e(heading), _bar(done, total, sentence),
           "<p>%s</p>" % _e(sentence)]
    if target["domain"]:
        out.append('<p class="muted small">The path: %s.</p>' % _e(target["description"]))
    if placed:
        out.append('<p class="muted small">Across the whole curriculum, %d of the completed concepts are %s: '
                   "credited by placement, and checked with a short quiz before something builds on them.</p>"
                   % (placed, PLACED_NOT_CHECKED))
    out += ['<p class="muted">Projected finish: %s</p>' % _e(target["projection_note"]), "</section>"]
    return "\n".join(out)


# --- the subject map ------------------------------------------------------------------

def _html_subjects(view):
    """The subject map with its key, and the same facts as a table for a reader who cannot use the map."""
    domains = view["domains"]
    out = ['<section class="card">', "<h2>Subjects</h2>",
           '<p class="muted small">How the subjects build on each other: each arrow points from a subject '
           "to the next one that builds on it. The table lists everything a subject builds on. Each box "
           "gives the subject's status in words and how many of its concepts are completed.</p>",
           '<div class="chart map">%s</div>' % _map_svg(view),
           '<p class="key"><span>Filled box, thick edge: completed</span><span>Solid edge: in progress</span>'
           "<span>Thin edge: available</span><span>Dashed edge: locked</span></p>",
           "<details><summary>Show as a table</summary>" + TABLE_OPEN,
           '<tr><th scope="col">Subject</th><th scope="col">Status</th><th scope="col">Completed</th>'
           '<th scope="col">Builds on</th></tr>']
    for domain in domains:
        mark, word = STATUS_MARKS[domain["status"]]
        out.append('<tr><td>%s</td><td>%s %s</td><td class="n">%s</td><td>%s</td></tr>'
                   % (_e(domain["display_name"]), mark, _e(word), _e(_completed_words(domain)),
                      _e(_builds_on(domain, view["names"]))))
    out += [TABLE_CLOSE + "</details>", "</section>"]
    return "\n".join(out)


def _map_layout(domains):
    """{domain: (x, y)} of each box's top-left corner, the canvas size, and the layer of each subject.

    Layers by longest chain of prerequisites (a subject sits below everything it
    builds on); inside a layer, subjects are ordered by where their prerequisites
    sit, then by curriculum order, and centered.
    """
    order = [d["domain"] for d in domains]
    prereqs = {d["domain"]: [p for p in d["builds_on"] if p in order and p != d["domain"]] for d in domains}
    layer = {}

    def depth(name, trail):
        """The subject's layer: one below the deepest subject it builds on (0 for one that builds on
        nothing). `trail` holds the subjects on the way here, to stop at a cycle."""
        if name in layer:
            return layer[name]
        if name in trail:      # a cycle in the data: break it here
            return 0
        trail = trail | {name}
        layer[name] = 1 + max([depth(p, trail) for p in prereqs[name]] or [-1])
        return layer[name]

    for name in order:
        depth(name, frozenset())
    rows = {}
    for name in order:
        rows.setdefault(layer[name], []).append(name)
    widest = max(len(names) for names in rows.values())
    width = max(MAP_MIN_W, 2 * MAP_SIDE + widest * MAP_NODE_W + (widest - 1) * MAP_GAP_X)
    spot, place = {}, {}
    for number in sorted(rows):
        names = rows[number]
        if number > 0:
            def pull(name):
                """Where a subject wants to sit in its row: the mean x of the subjects it builds on (the
                middle of the canvas when none of them is placed)."""
                parents = [spot[p] for p in prereqs[name] if p in spot]
                return sum(parents) / len(parents) if parents else width / 2.0
            names.sort(key=lambda name: (pull(name), order.index(name)))
        span = len(names) * MAP_NODE_W + (len(names) - 1) * MAP_GAP_X
        left = (width - span) / 2.0
        top = MAP_TOP + number * (MAP_NODE_H + MAP_GAP_Y)
        for n, name in enumerate(names):
            x = left + n * (MAP_NODE_W + MAP_GAP_X)
            place[name] = (x, top)
            spot[name] = x + MAP_NODE_W / 2.0
    height = 2 * MAP_TOP + len(rows) * MAP_NODE_H + (len(rows) - 1) * MAP_GAP_Y
    return place, width, height, layer, prereqs


def _direct_steps(prereqs, layer):
    """{subject: the subjects an arrow is drawn from}: `prereqs` without each subject that another
    of the listed ones already builds on, at any number of steps.

    The curriculum lists everything a subject builds on (Calculus lists Algebra, Trigonometry
    and Pre-Calculus), and one arrow for each made the map a tangle: most ran down the same
    few lines past the boxes between. The arrow from Pre-Calculus says the same, since
    Pre-Calculus builds on the other two. Only steps to a higher row are followed, so
    subjects that list one another (faulty data) take no arrow from each other this way.
    """
    above = {}   # subject -> every subject reached from it by steps to a higher row

    def reach(name):
        """Everything `name` builds on, directly or through another subject."""
        if name not in above:
            above[name] = set()
            for source in prereqs[name]:
                if layer[source] < layer[name]:
                    above[name] |= {source} | reach(source)
        return above[name]

    return {target: [source for source in sources
                     if not any(other != source and layer[other] < layer[target] and source in reach(other)
                                for other in sources)]
            for target, sources in prereqs.items()}


def _map_edges(place, width, layer, prereqs):
    """Each arrow as a list of waypoints' x (start, lane or None, end), with ports spread along the box edges."""
    center = {name: x + MAP_NODE_W / 2.0 for name, (x, _) in place.items()}
    by_layer = {}
    for name, number in layer.items():
        by_layer.setdefault(number, []).append(name)
    edges = []
    for target, sources in prereqs.items():
        for source in sources:
            lane = None
            if layer[target] - layer[source] > 1:
                lane = _free_lane(center[source], center[target], width, place,
                                  [by_layer.get(n, []) for n in range(layer[source] + 1, layer[target])])
            edges.append({"from": source, "to": target, "lane": lane})
    # Spread the arrow ends along each edge of a box, in the order they leave or arrive.
    outgoing, incoming = {}, {}
    for edge in edges:
        leave_toward = edge["lane"] if edge["lane"] is not None else center[edge["to"]]
        arrive_from = edge["lane"] if edge["lane"] is not None else center[edge["from"]]
        outgoing.setdefault(edge["from"], []).append((leave_toward, edge))
        incoming.setdefault(edge["to"], []).append((arrive_from, edge))
    for ends, key in ((outgoing, "x0"), (incoming, "x1")):
        for name, items in ends.items():
            items.sort(key=lambda item: item[0])
            step = min(MAP_PORT_STEP, (MAP_NODE_W - 2 * MAP_PORT_STEP) / float(max(1, len(items) - 1)))
            for n, (_, edge) in enumerate(items):
                edge[key] = center[name] + (n - (len(items) - 1) / 2.0) * step
    return edges


def _free_lane(x0, x1, width, place, layers_between):
    """An x where an arrow can pass down through the layers between two subjects without crossing a box."""
    free = [(MAP_SIDE / 2.0, width - MAP_SIDE / 2.0)]
    for names in layers_between:
        for name in names:
            left = place[name][0] - MAP_LANE_MARGIN
            right = place[name][0] + MAP_NODE_W + MAP_LANE_MARGIN
            cut = []
            for a, b in free:
                if b <= left or a >= right:
                    cut.append((a, b))
                    continue
                if a < left:
                    cut.append((a, left))
                if b > right:
                    cut.append((right, b))
            free = cut
    if not free:
        return MAP_SIDE / 2.0
    wanted = (x0 + x1) / 2.0
    best = None
    for a, b in free:
        x = min(max(wanted, a), b)
        if best is None or abs(x - wanted) < abs(best - wanted):
            best = x
    return best


def _map_svg(view):
    """The subject map as one SVG: an arrow for every direct step (_direct_steps) first, then the
    boxes drawn over them. The description for screen readers lists everything a subject builds on."""
    domains = view["domains"]
    names = view["names"]
    place, width, height, layer, prereqs = _map_layout(domains)
    edges = _map_edges(place, width, layer, _direct_steps(prereqs, layer))
    described = " ".join(_map_sentence(d, names) for d in domains)
    out = ['<svg viewBox="0 0 %d %d" role="img" aria-labelledby="map-title map-desc">' % (width, height),
           '<title id="map-title">How the subjects build on each other</title>',
           '<desc id="map-desc">%s</desc>' % _e(described)]
    for edge in edges:
        out.append(_map_edge(edge, place))
    for domain in domains:
        out.append(_map_node(domain, place[domain["domain"]], names))
    out.append("</svg>")
    return "".join(out)


def _map_edge(edge, place):
    """A curved arrow from the bottom of one box to the top of another, detouring round boxes between."""
    x0, x1 = edge["x0"], edge["x1"]
    y0 = place[edge["from"]][1] + MAP_NODE_H      # bottom of the box it leaves
    y1 = place[edge["to"]][1]                     # top of the box it enters
    tip = y1 - MAP_ARROW                          # where the line stops and the head begins
    if edge["lane"] is None:
        bend = (y0 + tip) / 2.0
        path = "M%.1f,%.1f C%.1f,%.1f %.1f,%.1f %.1f,%.1f" % (x0, y0, x0, bend, x1, bend, x1, tip)
    else:
        # Out into the gap below its own layer, sideways to a free lane, straight down
        # past the layers in between, then in to the target from the gap above it.
        lane = edge["lane"]
        down, up = y0 + MAP_GAP_Y, y1 - MAP_GAP_Y
        bend_out, bend_in = (y0 + down) / 2.0, (up + tip) / 2.0
        path = ("M%.1f,%.1f C%.1f,%.1f %.1f,%.1f %.1f,%.1f L%.1f,%.1f C%.1f,%.1f %.1f,%.1f %.1f,%.1f"
                % (x0, y0, x0, bend_out, lane, bend_out, lane, down,
                   lane, up, lane, bend_in, x1, bend_in, x1, tip))
    half_head = MAP_ARROW / 2.0
    head = "M%.1f,%.1f L%.1f,%.1f L%.1f,%.1f Z" % (x1, y1, x1 - half_head, tip, x1 + half_head, tip)
    return '<path class="edge" d="%s"/><path class="head" d="%s"/>' % (path, head)


def _map_node(domain, corner, names):
    """One subject's box: its name on one or two lines, its status in words with its count, and a
    thin meter of how much is completed."""
    x, y = corner
    mid = x + MAP_NODE_W / 2.0
    lines = _wrap(domain["display_name"], MAP_NAME_CHARS, MAP_NAME_LINES)
    _, word = STATUS_MARKS[domain["status"]]
    out = ['<g class="s-%s"><title>%s</title>' % (domain["status"], _e(_map_sentence(domain, names))),
           '<rect class="box" x="%.1f" y="%.1f" width="%d" height="%d" rx="8"/>' % (x, y, MAP_NODE_W, MAP_NODE_H)]
    tops = (y + 25,) if len(lines) == 1 else (y + 18, y + 32)
    for line, top in zip(lines, tops):
        out.append('<text class="name" x="%.1f" y="%.1f">%s</text>' % (mid, top, _e(line)))
    out.append('<text class="meta" x="%.1f" y="%.1f">%s · %d of %d</text>'
               % (mid, y + 48, _e(word), domain["completed"], domain["total"]))
    inner = MAP_NODE_W - 20
    share = 0.0 if not domain["total"] else domain["completed"] / float(domain["total"])
    out.append('<rect class="meter" x="%.1f" y="%.1f" width="%d" height="3" rx="1.5"/>' % (x + 10, y + 54, inner))
    if share > 0:
        out.append('<rect class="fill" x="%.1f" y="%.1f" width="%.1f" height="3" rx="1.5"/>'
                   % (x + 10, y + 54, max(3.0, inner * share)))
    out.append("</g>")
    return "".join(out)


def _map_sentence(domain, names):
    """One subject in a sentence, for a screen reader: its status, what is completed, what it builds on."""
    _, word = STATUS_MARKS[domain["status"]]
    return "%s: %s, %s; builds on %s." % (domain["display_name"], word.lower(), _completed_words(domain),
                                          _builds_on(domain, names))


# --- progress over time -------------------------------------------------------------------

def _html_progress(view):
    """Progress over time: the chart of concepts completed week by week with its table, then each
    subject's average mastery as a small line. Before the second week there is only a sentence."""
    series = view["series"]
    weeks = series["weeks"]
    out = ['<section class="card">', "<h2>Progress over time</h2>"]
    if len(weeks) < 2:
        level = series["mastery"][-1] if series["mastery"] else None
        out.append('<p class="muted">Progress over time appears here after your first week. This week: %s%s.</p>'
                   % (_e(_count(series["completed"][-1] if series["completed"] else 0, "concept") + " completed"),
                      "" if level is None else ", average mastery %d%%" % mastery_percent(level)))
        out.append("</section>")
        return "\n".join(out)
    out.append('<p class="muted small">Concepts completed by quiz at the end of each week (mastery at '
               "or above %d%%; placed concepts count once a quiz has checked them)%s.</p>"
               % (_percent(C.GATE, 1), ", over the last %d weeks" % len(weeks)
                  if len(weeks) >= PROGRESS_WEEKS else ""))
    out.append('<div class="chart trend">%s</div>' % _trend_svg(series))
    out.append("<details><summary>Show as a table</summary>" + TABLE_OPEN)
    out.append('<tr><th scope="col">Week of</th><th scope="col">Completed</th>'
               '<th scope="col">Average mastery of started concepts</th></tr>')
    for week, done, level in zip(weeks, series["completed"], series["mastery"]):
        out.append('<tr><td>%s</td><td class="n">%d</td><td class="n">%s</td></tr>'
                   % (_e(_short_date(week, with_year=True)), done, _level_text(level)))
    out.append(TABLE_CLOSE + "</details>")
    out.append("<h3>By subject</h3>")
    out.append('<p class="muted small">The average mastery of the concepts started in each subject, week '
               "by week; the dashed line is the %d%% needed to complete a concept.</p>" % _percent(C.GATE, 1))
    out.append(TABLE_OPEN + '<tr><th scope="col">Subject</th><th scope="col">Completed by quiz</th>'
               '<th scope="col">Average mastery</th><th scope="col">Now</th></tr>')
    for domain in view["domains"]:
        trend = domain["trend"]
        done = trend["completed"]
        change = done[-1] - done[0] if done else 0
        moved = " (+%d since %s)" % (change, _short_date(weeks[0])) if change > 0 else ""
        out.append('<tr><td>%s</td><td class="n">%d%s</td><td>%s</td><td class="n">%s</td></tr>'
                   % (_e(domain["display_name"]), done[-1] if done else 0, _e(moved),
                      _spark_svg(trend["mastery"], weeks, domain["display_name"]),
                      _level_text(domain["mastery"], "not started")))
    out.append(TABLE_CLOSE)
    out.append("</section>")
    return "\n".join(out)


def _trend_svg(series):
    """A line of concepts completed, week by week, labeled at its end."""
    weeks, values, levels = series["weeks"], series["completed"], series["mastery"]
    n = len(weeks)
    ticks = _nice_ticks(max(values))
    top_value = ticks[-1]
    plot_w = TREND_W - TREND_LEFT - TREND_RIGHT
    plot_h = TREND_H - TREND_TOP - TREND_BOTTOM
    base = TREND_TOP + plot_h

    def x(i):
        """The x of week number `i` (0 is the oldest week shown)."""
        return TREND_LEFT + plot_w * i / float(n - 1)

    def y(value):
        """The y of a count of concepts."""
        return base - plot_h * value / float(top_value)

    described = "From %s in the week of %s to %s in the week of %s." % (
        _count(values[0], "concept"), _short_date(weeks[0], True), _count(values[-1], "concept"),
        _short_date(weeks[-1], True))
    out = ['<svg viewBox="0 0 %d %d" role="img" aria-labelledby="pt-title pt-desc">' % (TREND_W, TREND_H),
           '<title id="pt-title">Concepts completed, week by week</title>',
           '<desc id="pt-desc">%s</desc>' % _e(described)]
    for value in ticks:
        out.append('<line class="%s" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>'
                   % ("base" if value == 0 else "grid", TREND_LEFT, y(value) + 0.5, TREND_W - TREND_RIGHT,
                      y(value) + 0.5))
        out.append('<text class="tick" x="%d" y="%.1f">%s</text>' % (TREND_LEFT - 6, y(value) + 4,
                                                                    _thousands(int(value))))
    points = " ".join("%.1f,%.1f" % (x(i), y(v)) for i, v in enumerate(values))
    out.append('<path class="area" d="M%.1f,%.1f L%s L%.1f,%.1f Z"/>' % (x(0), base, points, x(n - 1), base))
    out.append('<path class="line" d="M%s"/>' % points.replace(" ", " L"))
    last_month = None
    shown_at = None
    for i, week in enumerate(weeks):
        day = clock.parse_date(week)
        if day.month == last_month:
            continue
        last_month = day.month
        if i == 0 and n > 1 and clock.parse_date(weeks[1]).month != day.month:
            continue   # a month with one week showing: its label would crowd the next
        if shown_at is not None and x(i) - shown_at < TREND_LABEL_GAP:
            continue
        shown_at = x(i)
        label = MONTHS[day.month - 1][:3]
        if day.month == 1 or i == 0:
            label += " %d" % day.year
        out.append('<text x="%.1f" y="%d">%s</text>' % (x(i), TREND_H - TREND_BOTTOM + 20, label))
    for i, (week, value, level) in enumerate(zip(weeks, values, levels)):
        note = "Week of %s: %s completed" % (_short_date(week, True), _count(value, "concept"))
        if level is not None:
            note += ", average mastery %d%%" % mastery_percent(level)
        out.append('<circle class="hit" cx="%.1f" cy="%.1f" r="7"><title>%s</title></circle>'
                   % (x(i), y(value), _e(note)))
    out.append('<circle class="dot" cx="%.1f" cy="%.1f" r="4"/>' % (x(n - 1), y(values[-1])))
    out.append('<text class="num" x="%.1f" y="%.1f">%d</text>' % (x(n - 1) + 8, y(values[-1]) + 4, values[-1]))
    out.append("</svg>")
    return "".join(out)


def _spark_svg(levels, weeks, name):
    """A tiny line of average mastery (0 to 100%) with the gate dashed across it; '' when nothing was started."""
    marked = [(i, v) for i, v in enumerate(levels) if v is not None]
    if not marked:
        return ""
    n = len(levels)
    inner_w, inner_h = SPARK_W - 2 * SPARK_PAD, SPARK_H - 2 * SPARK_PAD

    def x(i):
        """The x of week number `i` (the middle when there is only one week)."""
        return SPARK_PAD + (inner_w * i / float(n - 1) if n > 1 else inner_w / 2.0)

    def y(value):
        """The y of a mastery value, held to 0..1."""
        return SPARK_PAD + inner_h * (1 - max(0.0, min(1.0, value)))

    first_i, first_v = marked[0]
    last_i, last_v = marked[-1]
    label = "%s, average mastery: %d%% in the week of %s, %d%% now" % (
        name, mastery_percent(first_v), _short_date(weeks[first_i], True), mastery_percent(last_v))
    if first_i == last_i:
        label = "%s, average mastery: %d%% now" % (name, mastery_percent(last_v))
    runs, run = [], []
    for i, value in enumerate(levels):
        if value is None:
            if run:
                runs.append(run)
            run = []
        else:
            run.append("%.1f,%.1f" % (x(i), y(value)))
    if run:
        runs.append(run)
    path = " ".join("M" + " L".join(points) for points in runs if len(points) > 1)
    out = ['<svg class="spark" viewBox="0 0 %d %d" role="img" aria-label="%s">' % (SPARK_W, SPARK_H, _e(label)),
           '<line class="gate" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>'
           % (SPARK_PAD, y(C.GATE), SPARK_W - SPARK_PAD, y(C.GATE))]
    if path:
        out.append('<path class="line" d="%s"/>' % path)
    out.append('<circle class="dot" cx="%.1f" cy="%.1f" r="3"/>' % (x(last_i), y(last_v)))
    out.append("</svg>")
    return "".join(out)


def _nice_ticks(top):
    """0 and about TREND_TICKS round steps up to at least `top` (whole numbers, at least 1 apart)."""
    top = max(1, top)
    raw = top / float(TREND_TICKS)
    magnitude = 10 ** int(math.floor(math.log10(raw))) if raw >= 1 else 1
    step = magnitude
    for multiple in (1, 2, 5, 10):
        step = multiple * magnitude
        if step >= raw:
            break
    step = max(1, int(step))
    count = int(math.ceil(top / float(step)))
    return [step * i for i in range(count + 1)]


# --- the rest of the page ------------------------------------------------------------------

def _html_forecast(view):
    """Reviews falling due over the coming days: a column chart and the same as a table, or one
    sentence when nothing is scheduled."""
    days = view["forecast"]
    out = ['<section class="card">', "<h2>Reviews coming up</h2>"]
    if not any(day["due"] for day in days):
        out.append('<p class="muted">No reviews are scheduled in the next %d days.</p>' % len(days))
    else:
        out.append('<p class="muted small">Reviews falling due on each of the next %d days. '
                   "Today includes anything overdue.</p>" % len(days))
        out.append('<div class="chart">%s</div>' % _forecast_svg(days))
        out.append("<details><summary>Show as a table</summary>" + TABLE_OPEN)
        out.append('<tr><th scope="col">Day</th><th scope="col">Reviews</th><th scope="col">Including</th></tr>')
        for n, day in enumerate(days):
            names = ", ".join(view["titles"].get(cid, cid) for cid in day["ids"])
            out.append('<tr><td>%s</td><td class="n">%d</td><td>%s</td></tr>'
                       % (_e(_day_label(day["date"], n)), day["due"], _e(names)))
        out.append(TABLE_CLOSE + "</details>")
    out.append("</section>")
    return "\n".join(out)


def _forecast_svg(days):
    """A column per day, each labeled with its count, so no value axis is needed."""
    band = (CHART_W - 2 * CHART_SIDE) / float(len(days))
    width = min(COLUMN_MAX_WIDTH, band * 0.6)
    base = CHART_H - CHART_BOTTOM
    tallest = max(day["due"] for day in days)
    described = "; ".join("%s: %d" % (_day_label(day["date"], n), day["due"])
                          for n, day in enumerate(days) if day["due"])
    out = ['<svg viewBox="0 0 %d %d" role="img" aria-labelledby="fc-title fc-desc">' % (CHART_W, CHART_H),
           '<title id="fc-title">Reviews due over the next %d days</title>' % len(days),
           '<desc id="fc-desc">%s</desc>' % _e(described)]
    previous_month = None
    for n, day in enumerate(days):
        when = clock.parse_date(day["date"])
        center = CHART_SIDE + band * (n + 0.5)
        if day["due"]:
            height = max(2.0, (base - CHART_TOP) * day["due"] / float(tallest))
            left, top, r = center - width / 2, base - height, min(COLUMN_CORNER, height)
            path = ("M%.1f,%.1f V%.1f Q%.1f,%.1f %.1f,%.1f H%.1f Q%.1f,%.1f %.1f,%.1f V%.1f Z"
                    % (left, base, top + r, left, top, left + r, top,
                       left + width - r, left + width, top, left + width, top + r, base))
            out.append('<g><title>%s</title><path class="col" d="%s"/><text class="num" x="%.1f" y="%.1f">%d</text></g>'
                       % (_e("%s: %s" % (_day_label(day["date"], n), _count(day["due"], "review"))),
                          path, center, top - 6, day["due"]))
        number = str(when.day)
        if previous_month is not None and when.month != previous_month:
            number = MONTHS[when.month - 1][:3] + " " + number
        previous_month = when.month
        weekday = "Today" if n == 0 else WEEKDAYS[when.weekday()]
        out.append('<text%s x="%.1f" y="%d">%s</text><text x="%.1f" y="%d">%s</text>'
                   % (' class="now"' if n == 0 else "", center, base + 17, weekday, center, base + 33, number))
    out.append('<line class="base" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>'
               % (CHART_SIDE, base + 0.5, CHART_W - CHART_SIDE, base + 0.5))
    out.append("</svg>")
    return "".join(out)


def _html_patterns(view):
    """The mistake patterns seen most often; the ones past the first PATTERNS_SHOWN fold away."""
    patterns = view["summary"]["patterns_to_watch"]
    out = ['<section class="card">', "<h2>Patterns to watch</h2>"]
    if not patterns:
        out.append('<p class="muted">%s</p>' % NO_PATTERNS)
    else:
        out.append('<p class="muted small">%s recorded in all.</p>'
                   % _e(_count(view["summary"].get("mistakes_total", 0), "mistake")))
        out.append('<ul class="plain">%s</ul>' % "".join(_html_pattern(entry) for entry in patterns))
        folded = view.get("patterns_folded") or []
        if folded:
            # Every pattern is on this page: the ones past the first few fold away.
            out.append("<details><summary>... and %d more</summary>" % len(folded))
            out.append('<ul class="plain">%s</ul></details>' % "".join(_html_pattern(entry) for entry in folded))
    out.append("</section>")
    return "\n".join(out)


def _html_pattern(entry):
    """One mistake pattern as a list item: how often it was seen, in which concepts, and its note."""
    note = ('<br><span class="small">%s</span>' % _e(entry["note"])) if entry.get("note") else ""
    return ('<li><strong>%s</strong> <span class="muted small">seen %s · in %s</span>%s</li>'
            % (_e(entry["pattern"]), _e(_times(entry["count"])), _e(", ".join(entry["concepts"])), note))


def _html_badges(view):
    """The badges: the earned ones, newest first, then the locked ones (the first BADGES_NEXT
    openly, the rest folded away)."""
    badges = view["badges"]
    earned = _earned_badges(badges)
    locked = [b for b in badges if b["earned"] is None]
    out = ['<section class="card">', "<h2>Badges</h2>",
           '<p class="muted small">%d of %d earned.</p>' % (len(earned), len(badges))]
    if earned:
        out.append('<ul class="badges">')
        for badge in earned:
            when = " · earned %s" % _long_date(clock.parse_date(badge["earned"])) if badge["earned"] else " · earned"
            out.append('<li><span class="mark done" aria-hidden="true">★</span><strong>%s</strong>'
                       '<span class="muted small">%s</span></li>' % (_e(badge["name"]), _e(when)))
        out.append("</ul>")
    if locked:
        out.append("<h3>Still to earn</h3>")
        out.append('<ul class="badges">%s</ul>' % "".join(_html_locked_badge(b) for b in locked[:BADGES_NEXT]))
        if len(locked) > BADGES_NEXT:
            out.append("<details><summary>%s</summary>" % _e(_count(len(locked) - BADGES_NEXT, "more badge")))
            out.append('<ul class="badges">%s</ul></details>'
                       % "".join(_html_locked_badge(b) for b in locked[BADGES_NEXT:]))
    out.append("</section>")
    return "\n".join(out)


def _html_locked_badge(badge):
    """One locked badge as a list item, with what earns it."""
    need = ": %s" % badge["requirement"] if badge["requirement"] else ""
    return ('<li><span class="mark" aria-hidden="true">🔒</span>%s <span class="muted small">Locked%s</span></li>'
            % (_e(badge["name"]), _e(need)))


def _earned_badges(badges):
    """The earned badges, newest first (one earned on an unknown date sorts last)."""
    earned = [b for b in badges if b["earned"] is not None]
    earned.sort(key=lambda b: b["earned"], reverse=True)
    return earned


def _html_projects(view):
    """The projects: the open ones, the locked ones folded away, and the journal of submissions."""
    listed = view["projects"]
    open_ones = [p for p in listed if p["status"] != "locked"]
    locked = [p for p in listed if p["status"] == "locked"]
    out = ['<section class="card">', "<h2>Projects</h2>"]
    if not open_ones:
        out.append('<p class="muted">No projects are open yet: %s.</p>' % PROJECTS_OPEN_WHEN)
    else:
        out.append('<ul class="plain">%s</ul>' % "".join(_html_project(p, view) for p in open_ones))
    if locked:
        out.append("<details><summary>%s</summary>" % _e(_count(len(locked), "locked project")))
        out.append('<ul class="plain">%s</ul></details>' % "".join(_html_project(p, view) for p in locked))
    journal = view["journal"]
    if journal:
        out.append("<h3>Project journal</h3>")
        out.append(TABLE_OPEN + '<tr><th scope="col">Date</th><th scope="col">Project</th><th scope="col">Score</th>'
                   '<th scope="col">Result</th><th scope="col">Headline</th></tr>')
        for entry in journal:
            mark, word = JOURNAL_RESULTS[entry["result"]]
            out.append('<tr><td>%s</td><td>%s</td><td class="n">%s</td><td>%s %s</td><td>%s</td></tr>'
                       % (_e(_journal_date(entry)), _e(entry["project"]), _e(_score_text(entry["score"])),
                          mark, _e(word), _e(entry["headline"])))
        out.append(TABLE_CLOSE)
    out.append("</section>")
    return "\n".join(out)


def _html_project(project, view):
    """One project as a list item: its status as a mark and a word, its title, subject and notes."""
    mark, word = PROJECT_MARKS[project["status"]]
    return ('<li><span class="mark%s" aria-hidden="true">%s</span><span class="tag">%s</span> %s '
            '<span class="muted small">%s</span></li>'
            % (" done" if project["status"] == "passed" else "", mark, _e(word), _e(project["title"]),
               _e(" · ".join([view["names"].get(project["domain"], project["domain"])] + _project_notes(project)))))


def _project_notes(project):
    """What to say beside a project: its score once submitted or passed, and what it still needs
    while required concepts are not completed."""
    notes = []
    if project["status"] == "passed":
        notes.append("best score %s of 100" % project.get("score"))
    elif project["status"] == "submitted":
        notes.append("score %s of 100, passing score %d: revise and resubmit"
                     % (project.get("score"), C.PROJECT_PASS_SCORE))
    if project["status"] != "passed" and project["missing"]:
        needs = ", ".join(project["missing"])
        more = project["n_missing"] - len(project["missing"])
        notes.append("needs %s%s" % (needs, " and %d more" % more if more > 0 else ""))
    return notes


def _html_curriculum(view):
    """Every subject, module and concept with its status. A subject is shown open when it has a
    concept in progress, available or due for review; the others start folded."""
    key = " ".join('<span><span class="mark" aria-hidden="true">%s</span>%s</span>' % (mark, _e(word))
                   for mark, word in STATUS_MARKS.values())
    out = ["<section>", "<h2>Curriculum</h2>", '<p class="key">%s</p>' % key,
           '<p class="key">A percentage is your mastery of a concept you have been quizzed on (%d%% completes '
           'it). "%s" means its scheduled review has come round. Placed (unverified) means credited by '
           "the placement check and not yet checked by a quiz. A Bridge carries a method from one subject "
           "into another; a Capstone brings a whole subject together.</p>" % (_percent(C.GATE, 1), REVIEW_DUE)]
    for domain in view["domains"]:
        active = any(c["status"] in ("in_progress", "available") or c["review_due"]
                     for module in domain["modules"] for c in module["concepts"])
        sentence = _completed_words(domain)
        out.append('<details class="card domain"%s>' % (" open" if active else ""))
        out.append('<summary>%s<span class="count">%s</span><span class="builds">Builds on %s</span>%s</summary>'
                   % (_e(domain["display_name"]), _e(sentence), _e(_builds_on(domain, view["names"])),
                      _bar(domain["completed"], domain["total"], sentence)))
        for module in domain["modules"]:
            done = sum(1 for c in module["concepts"] if c["status"] in ("completed", "placed"))
            out.append('<div class="module"><h3>%s<span class="count">%d of %d</span></h3><ul class="concepts">'
                       % (_e(module["title"]), done, len(module["concepts"])))
            out.extend(_html_concept(concept) for concept in module["concepts"])
            out.append("</ul></div>")
        out.append("</details>")
    out.append("</section>")
    return "\n".join(out)


def _html_concept(concept):
    """One concept as a list item: its status as a mark and a word, its mastery once quizzed, and
    tags for a review that is due and for a bridge or capstone."""
    mark, word = STATUS_MARKS[concept["status"]]
    if concept["mastery"] is not None:
        word += " · %d%%" % mastery_percent(concept["mastery"])
    due = ' <span class="tag">%s</span>' % REVIEW_DUE if concept["review_due"] else ""
    kind = KIND_WORDS.get(concept["kind"])
    tag = ' <span class="tag">%s</span>' % kind if kind else ""
    return ('<li><span class="mark%s" aria-hidden="true">%s</span><span class="name">%s%s</span>'
            '<span class="state">%s%s</span></li>'
            % (" done" if concept["status"] in ("completed", "placed") else "", mark,
               _e(concept["title"]), tag, _e(word), due))


# =============================================================================
# PROGRESS.md
# =============================================================================

def render_markdown(view):
    """The same snapshot as plain text, short enough to read in one go."""
    learner = view["learner"]
    name = _text(learner.get("name"))
    dated = "_Snapshot of %s._" % _long_date(view["today"])
    if _text(learner.get("goal")):
        dated += " Goal: %s" % _m(_text(learner["goal"]))
    lines = ["# Etta progress" + (" - " + _m(name) if name else ""), "", dated]
    resume = _md_resume(view)
    if resume:
        lines += ["", resume]
    for section in (_md_glance, _md_plan, _md_path, _md_subjects, _md_progress, _md_active,
                    _md_forecast, _md_patterns, _md_badges, _md_projects):
        part = section(view)
        if part:
            lines += [""] + part
    lines += ["", "_Study minutes are estimates (about). dashboard.html has every concept and its status, "
                  "the subject map and the charts._", ""]
    return "\n".join(lines)


def _md_resume(view):
    """The "Pick up where you left off" line, or "" when nothing is half-finished."""
    item = view["resume"]
    if item is None:
        return ""
    where = view["names"].get(item.get("domain"))
    title = _m(_text(item.get("title"))) + (" (%s)" % _m(where) if where else "")
    return "**Pick up where you left off:** %s - %s: %s." % (
        RESUME_STEPS.get(item.get("step"), "Continue"), title, _m(_text(item.get("reason"))).rstrip("."))


def _md_glance(view):
    """The "At a glance" lines: level, streak, this week, study today, XP today and concept counts."""
    game = _as_dict(view["summary"]["gamification"])
    level, streak, week = (_as_dict(game.get(key)) for key in ("level", "streak", "week"))
    counts = view["summary"]["counts"]
    lines = ["## At a glance", "",
             "- Level %d (%s), %s XP" % (_whole(level.get("level")) or 1, _m(_text(level.get("title"))),
                                         _thousands(_whole(game.get("xp")))),
             "- Day streak: %d (longest %d)" % (_whole(streak.get("current")), _whole(streak.get("longest"))),
             "- This week: %d of %d study days, about %d minutes (estimated)"
             % (_whole(week.get("active_days_this_week")), _whole(week.get("days_per_week")),
                _whole(week.get("minutes_this_week"))),
             "- Study today: about %d of %d minutes (estimated)%s"
             % (_whole(game.get("minutes_today")), _whole(game.get("goal_minutes")),
                "; a good moment for a break" if game.get("break_suggested") is True else "")]
    xp_today = _xp_today(game)
    if xp_today is not None:
        lines.append("- XP today: %d (%s)" % (xp_today[0], _xp_comparison(*xp_today)))
    lines.append("- Concepts: %d completed (%d of them %s), %d in progress, %d available, "
                 "%d locked, of %d" % (counts["completed"], counts["unverified"], PLACED_NOT_CHECKED,
                                       counts["in_progress"], counts["available"], counts["locked"],
                                       counts["total"]))
    return lines


def _md_plan(view):
    """Today's plan as a numbered list of at most MD_PLAN_ITEMS items, then any notes."""
    plan = view["plan"]
    queue = plan["queue"]
    lines = ["## Today's plan", "", _plan_sentence(plan)]
    if queue:
        lines.append("")
    for n, item in enumerate(queue[:MD_PLAN_ITEMS], 1):
        lines.append("%d. %s: %s (%s, about %d min) - %s"
                     % (n, PLAN_KIND_WORDS.get(item["kind"], item["kind"]), _m(item["title"]),
                        _m(view["names"].get(item["domain"], item["domain"])), _whole(item.get("est_minutes")),
                        _m(_plan_why(item, view))))
    if len(queue) > MD_PLAN_ITEMS:
        lines.append("%d. ... and %d more" % (MD_PLAN_ITEMS + 1, len(queue) - MD_PLAN_ITEMS))
    notes = _plan_notes(plan)
    if notes:
        lines += [""] + ["- " + note for note in notes]
    return lines


def _md_path(view):
    """The path to the target: how much is completed, what the path covers and the projected finish."""
    target = view["summary"]["target"]
    heading = "Path to %s" % target["display_name"] if target["domain"] else "Path through the whole curriculum"
    lines = ["## " + heading, "", _path_sentence(target)]
    if target["domain"]:
        lines.append("The path: %s." % _m(target["description"]))
    return lines + ["Projected finish: " + target["projection_note"]]


def _md_subjects(view):
    """A table of the subjects: status, completed, average mastery and what each builds on."""
    lines = ["## Subjects", "", "| Subject | Status | Completed | Average mastery | Builds on |",
             "|---|---|---|---|---|"]
    for domain in view["domains"]:
        mark, word = STATUS_MARKS[domain["status"]]
        lines.append("| %s | %s %s | %s | %s | %s |"
                     % (_m(domain["display_name"]), mark, word, _m(_completed_words(domain)),
                        _level_text(domain["mastery"], "not started"), _m(_builds_on(domain, view["names"]))))
    return lines


def _md_progress(view):
    """A table of the last MD_WEEKS weeks of progress over time ([] before the second week)."""
    series = view["series"]
    if len(series["weeks"]) < 2:
        return []
    lines = ["## Progress over time", "",
             "Concepts completed by quiz, and the average mastery of the concepts you have started, "
             "at the end of each week:", "", "| Week of | Completed | Average mastery |", "|---|---|---|"]
    rows = list(zip(series["weeks"], series["completed"], series["mastery"]))[-MD_WEEKS:]
    for week, done, level in rows:
        lines.append("| %s | %d | %s |" % (_short_date(week, True), done, _level_text(level)))
    return lines


def _md_active(view):
    """The concepts the learner is in the middle of, or owes a review on (capped)."""
    active = [(domain["display_name"], concept) for domain in view["domains"]
              for module in domain["modules"] for concept in module["concepts"]
              if concept["status"] == "in_progress" or concept["review_due"]]
    lines = ["## In progress or due for review", ""]
    if not active:
        lines.append("Nothing at the moment.")
    for domain_name, concept in active[:MD_ACTIVE_CONCEPTS]:
        mark, word = STATUS_MARKS[concept["status"]]
        if concept["mastery"] is not None:
            word += ", %d%%" % mastery_percent(concept["mastery"])
        if concept["review_due"]:
            word += ", " + REVIEW_DUE
        kind = KIND_WORDS.get(concept["kind"])
        lines.append("- %s %s: %s%s (%s)" % (mark, word, _m(concept["title"]),
                                             " [%s]" % kind if kind else "", _m(domain_name)))
    if len(active) > MD_ACTIVE_CONCEPTS:
        lines.append("- ... and %d more (see dashboard.html)" % (len(active) - MD_ACTIVE_CONCEPTS))
    return lines


def _md_forecast(view):
    """The days ahead on which reviews fall due, one line each."""
    lines = ["## Reviews coming up (%d days)" % len(view["forecast"]), ""]
    due_days = [(n, day) for n, day in enumerate(view["forecast"]) if day["due"]]
    if not due_days:
        lines.append("No reviews are scheduled.")
    for n, day in due_days:
        lines.append("- %s: %d%s" % (_day_label(day["date"], n), day["due"],
                                     " (includes anything overdue)" if n == 0 else ""))
    return lines


def _md_patterns(view):
    """The mistake patterns to watch, one line each, and how many more the page holds."""
    patterns = view["summary"]["patterns_to_watch"]
    lines = ["## Patterns to watch", ""]
    if not patterns:
        lines.append(NO_PATTERNS)
    for entry in patterns:
        line = "- %s - seen %s (%s)" % (_m(entry["pattern"]), _times(entry["count"]),
                                        _m(", ".join(entry["concepts"])))
        if entry.get("note"):
            line += ": " + _m(entry["note"])
        lines.append(line)
    more = view["summary"].get("patterns_more", 0)
    if more:
        lines.append("- ... and %d more (see dashboard.html)" % more)
    return lines


def _md_badges(view):
    """The newest earned badges and the next locked ones, each list capped."""
    badges = view["badges"]
    earned = _earned_badges(badges)
    locked = [b for b in badges if b["earned"] is None]
    lines = ["## Badges", "", "%d of %d earned." % (len(earned), len(badges))]
    if earned or locked:
        lines.append("")
    for badge in earned[:MD_BADGES_EARNED]:
        when = " (earned %s)" % _long_date(clock.parse_date(badge["earned"])) if badge["earned"] else ""
        lines.append("- ★ %s%s" % (_m(badge["name"]), when))
    if len(earned) > MD_BADGES_EARNED:
        lines.append("- ... and %d more earned" % (len(earned) - MD_BADGES_EARNED))
    for badge in locked[:MD_BADGES_NEXT]:
        lines.append("- 🔒 %s: %s" % (_m(badge["name"]), _m(badge["requirement"] or "locked")))
    if len(locked) > MD_BADGES_NEXT:
        lines.append("- ... and %d more to earn" % (len(locked) - MD_BADGES_NEXT))
    return lines


def _md_projects(view):
    """The open projects (capped), a count of the locked ones, and the newest journal entries."""
    open_ones = [p for p in view["projects"] if p["status"] != "locked"]
    lines = ["## Projects", ""]
    for project in open_ones[:MD_PROJECTS]:
        mark, word = PROJECT_MARKS[project["status"]]
        notes = [view["names"].get(project["domain"], project["domain"])] + _project_notes(project)
        lines.append("- %s %s: %s (%s)" % (mark, word, _m(project["title"]), _m("; ".join(notes))))
    if len(open_ones) > MD_PROJECTS:
        lines.append("- ... and %d more open" % (len(open_ones) - MD_PROJECTS))
    mark, word = PROJECT_MARKS["locked"]
    lines.append("- %s %s: %s%s" % (mark, word, _count(len(view["projects"]) - len(open_ones), "project"),
                                    "" if open_ones else " (%s)" % PROJECTS_OPEN_WHEN))
    journal = view["journal"]
    if journal:
        lines += ["", "Project journal, newest first:", ""]
        for entry in journal[:MD_JOURNAL]:
            mark, word = JOURNAL_RESULTS[entry["result"]]
            headline = " - %s" % _m(entry["headline"]) if entry["headline"] else ""
            lines.append("- %s: %s, %s, %s %s%s" % (_journal_date(entry), _m(entry["project"]),
                                                    _score_text(entry["score"]), mark, word, headline))
        if len(journal) > MD_JOURNAL:
            lines.append("- ... and %d earlier (see dashboard.html)" % (len(journal) - MD_JOURNAL))
    return lines


# =============================================================================
# Small helpers
# =============================================================================

def _e(text):
    """Escape text for HTML, both between tags and inside attribute values."""
    return html.escape(str(text), quote=True)


def _m(text):
    """One line of text made safe for Markdown: no raw HTML, no table breaks, and no emphasis,
    code or link read into a formula (2*x*y, [a,b]). A backslash goes before each of
    \\ * ` [ and |. An underscore is left alone: inside a word (alg_003, v_0) it is not
    emphasis, and the raw file stays readable."""
    line = " ".join(str(text).split())
    line = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for mark in ("\\", "*", "`", "[", "|"):   # the backslash first, so the ones added here stay single
        line = line.replace(mark, "\\" + mark)
    return line


def _text(value):
    """`value` on one line with runs of spaces collapsed ("" when it is not text)."""
    return " ".join(value.split()) if isinstance(value, str) else ""


def _is_number(value):
    """True for a finite int or float (True and False are not numbers)."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _whole(value):
    """`value` as an int, cut toward zero (0 when it is not a finite number)."""
    if not _is_number(value):
        return 0
    return int(value)


def _percent(part, whole):
    """Whole-number percentage, rounded half up and never above 100."""
    if not whole or whole <= 0:
        return 0
    return int(max(0, min(100, math.floor(100.0 * part / whole + 0.5))))


def _one_decimal(value):
    """A number rounded half up to one decimal, written without the decimal when it is whole."""
    shown = math.floor(value * 10 + 0.5) / 10.0
    return ("%d" % shown) if shown == int(shown) else ("%.1f" % shown)


def _level_text(level, missing="-"):
    """A mastery level as a percentage ("85%"), or `missing` when there is none."""
    return missing if level is None else "%d%%" % mastery_percent(level)


def _score_text(score):
    """A project score as "82 of 100" ("no score" when there is none)."""
    if score is None:
        return "no score"
    return "%s of 100" % (_one_decimal(score) if isinstance(score, float) else score)


def _thousands(n):
    """A whole number with commas between the thousands (1,250)."""
    return "{:,}".format(n)


def _count(n, noun):
    """"1 concept", "3 concepts": a number and its noun, with an s unless the number is 1."""
    return "%d %s%s" % (n, noun, "" if n == 1 else "s")


def _times(n):
    """"once" or "N times"."""
    return "once" if n == 1 else "%d times" % n


def _long_date(d):
    """A date as "December 22, 2026"."""
    return "%s %d, %d" % (MONTHS[d.month - 1], d.day, d.year)


def _short_date(date_text, with_year=False):
    """A date string as "Dec 22" ("Dec 22, 2026" with the year); text that is no date is returned as it is."""
    d = clock.parse_date(date_text)
    if d is None:
        return str(date_text)
    text = "%s %d" % (MONTHS[d.month - 1][:3], d.day)
    return text + (", %d" % d.year if with_year else "")


def _journal_date(entry):
    """A journal entry's date as "Dec 22, 2026", or "undated"."""
    return _short_date(entry["date"], True) if entry["date"] else "undated"


def _date_text(value):
    """"YYYY-MM-DD" for a value that reads as a date, else ""."""
    parsed = clock.parse_date(value) if isinstance(value, str) else None
    return parsed.isoformat() if parsed else ""


def _day_label(date_text, offset):
    """A forecast day's label: "Today" for the first, else "Tue, Dec 22"."""
    if offset == 0:
        return "Today"
    d = clock.parse_date(date_text)
    return "%s, %s %d" % (WEEKDAYS[d.weekday()], MONTHS[d.month - 1][:3], d.day)


def _monday(day):
    """The Monday of the week `day` is in."""
    return day - timedelta(days=day.weekday())


def _wrap(text, width, lines):
    """Split a name into at most `lines` lines of about `width` characters; the last ends in … if cut."""
    out, line = [], ""
    for word in str(text).split():
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = (line + " " + word) if line else word
    if line:
        out.append(line)
    if len(out) > lines:
        out = out[:lines - 1] + [" ".join(out[lines - 1:])]
    return [_clip(part, width) for part in out] or [""]


def _clip(text, width):
    """`text` cut to `width` characters, ending in an ellipsis when something was cut."""
    return text if len(text) <= width else text[:width - 1].rstrip() + "…"


def _builds_on(domain, names):
    """The subjects a subject builds on, as words ("Algebra and Trigonometry"), or STARTING_POINT."""
    found = [names.get(key, key) for key in domain["builds_on"]]
    if not found:
        return STARTING_POINT
    if len(found) == 1:
        return found[0]
    return "%s and %s" % (", ".join(found[:-1]), found[-1])


def _completed_words(domain):
    """"N of M completed", with how many of them are placed and not yet checked."""
    text = "%d of %d completed" % (domain["completed"], domain["total"])
    if domain["placed"]:
        text += " (%d %s)" % (domain["placed"], PLACED_NOT_CHECKED)
    return text


def _n_completed(ids, statuses):
    """How many of `ids` have the status "completed" (placed ones included)."""
    return sum(1 for cid in ids if statuses[cid]["status"] == "completed")


def _n_placed(ids, statuses):
    """How many of `ids` are completed by placement only: no quiz has checked them yet."""
    return sum(1 for cid in ids if statuses[cid]["status"] == "completed" and statuses[cid]["unverified"])


def _kind(cur, cid):
    """The concept's kind, as the curriculum gives it: "concept", "bridge" or "capstone"."""
    return cur.kind(cid)


def _position(cur, cid):
    """The concept's place in course order (an id the curriculum does not know sorts last)."""
    return cur.position(cid)


def _domain_prereqs(cur, entry):
    """The subjects a subject builds on, as the curriculum lists them."""
    return list(cur.domain_prereqs(entry["domain"]))


def _domain_names(cur):
    """{subject key: display name} for every subject."""
    return {entry["domain"]: entry["display_name"] for entry in cur.domains()}


def _as_date(value):
    """`value` (a date, a datetime or "YYYY-MM-DD") as a date; ValueError for anything else."""
    if isinstance(value, datetime):
        return value.date()
    parsed = clock.parse_date(value) if isinstance(value, str) else value
    if not isinstance(parsed, date):
        raise ValueError("today must be a date or 'YYYY-MM-DD', got %r" % (value,))
    return parsed


def _as_dict(value):
    """`value` when it is a dict, else {}: a part of the state that is missing or damaged reads as empty."""
    return value if isinstance(value, dict) else {}
