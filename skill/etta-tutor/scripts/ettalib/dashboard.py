"""The learner's progress pages: dashboard.html and its text twin PROGRESS.md.

Both are snapshots written into the learner's folder from the saved state;
nothing here changes the state. `progress_summary` gives the same numbers in
compact form for the tutor to quote in chat.

dashboard.html is one self-contained file: inline CSS and one inline SVG
chart, no script, no links, nothing fetched. It follows the reader's light or
dark setting and folds to a single column on a phone. A status is always
shown as a mark AND a word, never by colour alone. Every piece of text that
came from the learner, the tutor or the curriculum is escaped before it goes
into the page.
"""

import html
import math
from datetime import date, datetime

from . import clock, session, store
from . import constants as C
from . import projects as projects_mod

HTML_FILE = "dashboard.html"
MARKDOWN_FILE = "PROGRESS.md"

# --- the projected finish date ---------------------------------------------------
PACE_WINDOW_DAYS = 28       # pace = concepts completed in this many recent days
PACE_MIN_HISTORY_DAYS = 14  # no projection before this much history exists

# --- what is shown -----------------------------------------------------------------
SUMMARY_FORECAST_DAYS = 7
PAGE_FORECAST_DAYS = 14
PATTERNS_SHOWN = 5
PATTERN_CONCEPTS_SHOWN = 3
MD_PLAN_ITEMS = 8           # PROGRESS.md stays under 150 lines, so its lists are capped
MD_ACTIVE_CONCEPTS = 12
MD_PROJECTS = 10

# mark and word for each status; "placed" = counted as known by the placement check, never quizzed
STATUS_MARKS = {
    "completed": ("✓", "Completed"),
    "placed": ("✓", "Placed (unverified)"),
    "in_progress": ("•", "In progress"),
    "available": ("○", "Available"),
    "locked": ("🔒", "Locked"),
}
PROJECT_MARKS = {
    "passed": ("✓", "Passed"),
    "submitted": ("•", "Submitted"),
    "available": ("○", "Available"),
    "locked": ("🔒", "Locked"),
}
PLAN_KIND_WORDS = {"review": "Review", "continue": "Continue", "new": "New"}
REVIEW_DUE = "review due"
NO_PATTERNS = "No mistake patterns recorded yet."
PROJECTS_OPEN_WHEN = "a project opens when the concepts it draws on are completed"

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")

# --- the forecast chart (SVG user units) ---------------------------------------------
CHART_W, CHART_H = 640, 190
CHART_TOP, CHART_BOTTOM, CHART_SIDE = 26, 42, 8
COLUMN_MAX_WIDTH = 24
COLUMN_CORNER = 4

# Colours: one accent for every bar and meter (blue, checked for both themes),
# a paler step of the same blue for the unfilled track, grey inks for text.
CSS = """
:root{color-scheme:light dark;--page:#f9f9f9;--surface:#ffffff;--ink:#191919;--ink2:#666666;
--line:rgba(11,11,11,.10);--axis:#c2c2c2;--accent:#257de0;--track:#cce3fd;--good:#006c10}
@media (prefers-color-scheme:dark){:root{--page:#0b0b0b;--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;
--line:rgba(255,255,255,.10);--axis:#474747;--accent:#338ced;--track:#0e3d7e;--good:#53c556}}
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
.tile p{margin:0}
.tile .label,.tile .note{font-size:.8125rem;color:var(--ink2)}
.tile .value{font-size:1.75rem;font-weight:600;line-height:1.25}
.bar{display:block;height:.5rem;border-radius:.25rem;background:var(--track);margin:.5rem 0}
.bar span{display:block;height:100%;border-radius:.25rem;background:var(--accent)}
.tag{display:inline-block;font-size:.75rem;font-weight:600;line-height:1.5;border:1px solid var(--axis);
border-radius:.25rem;padding:0 .375rem;white-space:nowrap}
.plan{margin:0;padding-left:1.5rem}
.plan li,.plain li{margin:.375rem 0}
.plain{list-style:none;margin:0;padding:0}
.mark{display:inline-block;width:1.25rem;text-align:center}
.done{color:var(--good)}
.chart{overflow-x:auto}
.chart svg{display:block;width:100%;height:auto;min-width:32rem;max-width:44rem}
.chart .col{fill:var(--accent)}
.chart .base{stroke:var(--axis);stroke-width:1}
.chart text{fill:var(--ink2);font-size:13px;text-anchor:middle}
.chart .num,.chart .now{fill:var(--ink);font-weight:600}
table{border-collapse:collapse;width:100%;font-size:.875rem;margin-top:.5rem}
th,td{text-align:left;vertical-align:top;padding:.25rem .5rem .25rem 0;border-bottom:1px solid var(--line)}
td.n{font-variant-numeric:tabular-nums}
summary{cursor:pointer}
.domain summary{font-weight:600}
.domain .count{font-weight:400;color:var(--ink2);font-size:.875rem;margin-left:.5rem}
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
@media (max-width:40rem){.concepts{columns:1}.concepts .state{margin-left:1.625rem}h1{font-size:1.5rem}}
"""


# =============================================================================
# Public API
# =============================================================================

def progress_summary(state, cur, today, profile=None):
    """Compact progress numbers for chat."""
    today = _as_date(today)
    return _summary(state, cur, today, profile, _statuses(state, cur, today, profile))


def generate(home, state, cur, today, profile=None):
    """Write dashboard.html and PROGRESS.md into the learner's folder."""
    view = _gather(state, cur, _as_date(today), profile)
    paths = [store.write_text(home, HTML_FILE, render_html(view)),
             store.write_text(home, MARKDOWN_FILE, render_markdown(view))]
    return {"paths": paths, "dirty": list(paths)}


# =============================================================================
# Gathering the numbers
# =============================================================================

def _statuses(state, cur, today, profile):
    return {cid: session.status(state, cur, cid, today, profile) for cid in cur.ids()}


def _summary(state, cur, today, profile, statuses):
    from . import gamify   # written alongside this module; imported when first needed

    domains = []
    for entry in cur.domains():
        ids = cur.domain_concepts(entry["domain"])
        domains.append({"domain": entry["domain"], "display_name": entry["display_name"],
                        "completed": _n_completed(ids, statuses), "total": len(ids)})
    return {
        "date": today.isoformat(),
        "counts": session.counts(state, cur, today, profile),
        "domains": domains,
        "target": _target(state, cur, today, profile, statuses),
        "gamification": gamify.summary(state, today),
        "forecast": session.forecast(state, cur, today, SUMMARY_FORECAST_DAYS, profile),
        "patterns_to_watch": _patterns(state, cur),
    }


def _target(state, cur, today, profile, statuses):
    """Progress along the path to the learner's target domain (or the whole curriculum)."""
    domain = _as_dict(state.get("learner")).get("target")
    if domain and cur.domain_rank(domain) > 0:
        on_path = cur.closure(domain)
        ids = [cid for cid in cur.ids() if cid in on_path]
        name = _domain_names(cur)[domain]
    else:
        domain, ids, name = None, cur.ids(), "the whole curriculum"
    completed = _n_completed(ids, statuses)
    finish, note = _projection(state, ids, statuses, completed, today)
    return {"domain": domain, "display_name": name,
            "held": sum(1 for cid in ids if session.held(state, cur, cid, today, profile)),
            "completed": completed, "total": len(ids),
            "projected_finish": finish, "projection_note": note}


def _projection(state, ids, statuses, completed, today):
    """(finish date or None, an honest sentence about it).

    Pace is the number of path concepts the learner both started and completed
    in the last PACE_WINDOW_DAYS days. The state keeps no "completed on" date,
    so a concept started earlier and only finished recently is not counted:
    the projection errs on the late side rather than the early one.
    """
    remaining = len(ids) - completed
    if remaining <= 0:
        return None, "Every concept on this path is completed."
    started = clock.parse_iso(state.get("created_at"))
    history_days = clock.days_between(clock.today(state.get("settings"), started), today) if started else 0
    if history_days is None or history_days < PACE_MIN_HISTORY_DAYS:
        return None, ("Not enough data yet: a projected finish date appears after %d days of study history."
                      % PACE_MIN_HISTORY_DAYS)
    window = min(PACE_WINDOW_DAYS, history_days)
    recent = 0
    for cid in ids:
        row = _as_dict(_as_dict(state.get("concepts")).get(cid))
        if statuses[cid]["status"] != "completed" or not row.get("attempts"):
            continue
        began = _first_worked(row)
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
    dates = [d for d in (row.get("lesson_started"), row.get("lesson_done")) if clock.parse_date(d)]
    if dates:
        return min(dates)
    if row.get("attempts") == 1:
        return row.get("last_attempt")   # tested out or quizzed without a lesson
    return None


def _patterns(state, cur):
    """The mistake patterns seen most often across all concepts, most frequent first."""
    tally = {}
    for cid, row in _as_dict(state.get("concepts")).items():
        if not cur.has(cid) or not isinstance(row, dict):
            continue
        for mistake in row.get("mistakes") or []:
            label = mistake.get("pattern") if isinstance(mistake, dict) else None
            if not isinstance(label, str):
                continue
            label = " ".join(label.replace("_", " ").lower().split())
            if not label:
                continue
            entry = tally.setdefault(label, {"pattern": label, "count": 0, "last_seen": "", "ids": []})
            entry["count"] += 1
            entry["last_seen"] = max(entry["last_seen"], str(mistake.get("date") or ""))
            if cid not in entry["ids"]:
                entry["ids"].append(cid)
    ranked = sorted(tally.values(), key=lambda e: e["pattern"])
    ranked.sort(key=lambda e: (e["count"], e["last_seen"]), reverse=True)
    return [{"pattern": e["pattern"], "count": e["count"], "last_seen": e["last_seen"] or None,
             "concepts": [cur.meta(cid)["title"] for cid in e["ids"][:PATTERN_CONCEPTS_SHOWN]]}
            for e in ranked[:PATTERNS_SHOWN]]


def _gather(state, cur, today, profile):
    """Everything both pages show, worked out once."""
    statuses = _statuses(state, cur, today, profile)
    concepts = _as_dict(state.get("concepts"))
    domains = []
    for entry in cur.domains():
        modules = []
        for module in entry["modules"]:
            rows = []
            for cid in cur.module_concepts(module["id"]):
                info = statuses[cid]
                row = _as_dict(concepts.get(cid))
                placed = info["status"] == "completed" and info["unverified"]
                rows.append({"id": cid, "title": cur.meta(cid)["title"],
                             "status": "placed" if placed else info["status"],
                             "review_due": info["review_due"],
                             "mastery": row.get("mastery", 0.0) if row.get("attempts") else None})
            modules.append({"title": module["title"], "concepts": rows})
        ids = cur.domain_concepts(entry["domain"])
        domains.append({"domain": entry["domain"], "display_name": entry["display_name"],
                        "completed": _n_completed(ids, statuses), "total": len(ids), "modules": modules})
    return {
        "today": today,
        "learner": _as_dict(state.get("learner")),
        "summary": _summary(state, cur, today, profile, statuses),
        "plan": session.build(state, cur, today, profile),
        "forecast": session.forecast(state, cur, today, PAGE_FORECAST_DAYS, profile),
        "projects": projects_mod.listing(state, cur, today, profile),
        "domains": domains,
        "names": _domain_names(cur),
        "titles": {cid: cur.meta(cid)["title"] for cid in cur.ids()},
    }


# =============================================================================
# dashboard.html
# =============================================================================

def render_html(view):
    name = _text(view["learner"].get("name"))
    title = "Etta progress - %s" % name if name else "Etta progress"
    parts = [
        "<!DOCTYPE html>", '<html lang="en">', "<head>", '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        "<title>%s</title>" % _e(title), "<style>%s</style>" % CSS, "</head>", "<body>", '<main class="page">',
        _html_header(view), _html_tiles(view), _html_plan(view), _html_path(view), _html_forecast(view),
        _html_patterns(view), _html_projects(view), _html_curriculum(view),
        "<footer><p>A snapshot written by Etta on %s. Study minutes are estimates, worked out from the "
        "activity in your sessions. Ask Etta for your dashboard to refresh this page.</p></footer>"
        % _e(_long_date(view["today"])),
        "</main>", "</body>", "</html>", ""]
    return "\n".join(parts)


def _html_header(view):
    learner = view["learner"]
    name = _text(learner.get("name"))
    facts = []
    if _text(learner.get("goal")):
        facts.append("Goal: %s" % _e(_text(learner["goal"])))
    target = view["summary"]["target"]
    if target["domain"]:
        facts.append("Working towards %s" % _e(target["display_name"]))
    out = ["<header>", '<p class="eyebrow">Etta · %s</p>' % _e(_long_date(view["today"])),
           "<h1>%s</h1>" % (_e(name) if name else "Your progress")]
    if facts:
        out.append('<p class="muted">%s</p>' % " · ".join(facts))
    out.append("</header>")
    return "\n".join(out)


def _html_tiles(view):
    game = _as_dict(view["summary"]["gamification"])
    level = _as_dict(game.get("level"))
    streak = _as_dict(game.get("streak"))
    week = _as_dict(game.get("week"))
    into, cost = _whole(level.get("xp_into_level")), _whole(level.get("xp_for_next"))
    minutes, goal = _whole(game.get("minutes_today")), _whole(game.get("goal_minutes"))
    days, days_goal = _whole(week.get("active_days_this_week")), _whole(week.get("days_per_week"))

    level_note = "%s · %s XP" % (_e(_text(level.get("title"))), _thousands(_whole(game.get("xp"))))
    week_note = "study days · %d min" % _whole(week.get("minutes_this_week"))
    if _whole(week.get("week_streak")) > 0:
        week_note += " · %s on target" % _count(_whole(week["week_streak"]), "week")
    tiles = [
        _tile("Level", str(_whole(level.get("level")) or 1), level_note,
              _bar(into, cost, "%d of %d XP towards the next level" % (into, cost)) if cost > 0 else ""),
        _tile("Day streak", str(_whole(streak.get("current"))),
              "longest %s" % _count(_whole(streak.get("longest")), "day")),
        _tile("This week", "%d of %d" % (days, days_goal), week_note,
              _bar(days, days_goal, "%d of %d study days this week" % (days, days_goal))),
        _tile("Today (estimated)", "%d of %d" % (minutes, goal), "minutes, estimated from your activity",
              _bar(minutes, goal, "%d of %d minutes today, estimated" % (minutes, goal))),
    ]
    return '<section class="tiles" aria-label="At a glance">\n%s\n</section>' % "\n".join(tiles)


def _tile(label, value, note, bar=""):
    """One figure at the top of the page. `note` and `bar` are HTML already."""
    return ('<div class="tile"><p class="label">%s</p><p class="value">%s</p>%s<p class="note">%s</p></div>'
            % (_e(label), _e(value), bar, note))


def _bar(part, whole, label):
    """A thin meter. `label` says the same thing in words for screen readers."""
    share = 0.0 if whole <= 0 else max(0.0, min(1.0, part / float(whole)))
    return ('<span class="bar" role="img" aria-label="%s"><span style="width:%.1f%%"></span></span>'
            % (_e(label), 100 * share))


def _html_plan(view):
    plan = view["plan"]
    out = ['<section class="card">', "<h2>Today's plan</h2>", "<p>%s</p>" % _e(_plan_sentence(plan))]
    if plan["queue"]:
        out.append('<ol class="plan">')
        for item in plan["queue"]:
            out.append('<li><span class="tag">%s</span> <strong>%s</strong> <span class="muted small">'
                       "%s · about %d min · %s</span></li>"
                       % (_e(PLAN_KIND_WORDS.get(item["kind"], item["kind"])), _e(item["title"]),
                          _e(view["names"].get(item["domain"], item["domain"])),
                          item["est_minutes"], _e(item["why"])))
        out.append("</ol>")
    out.append("</section>")
    return "\n".join(out)


def _plan_sentence(plan):
    mode = plan["mode"]
    if mode == "first_run":
        return ("The placement check has not been done yet. Ask Etta to start: it takes about ten minutes "
                "and decides where you begin (you can also skip it).")
    if not plan["queue"]:
        text = "Every concept is completed." if mode == "finished" else "Nothing is due today."
        if plan.get("next_due"):
            text += " Next review: %s." % _long_date(clock.parse_date(plan["next_due"]))
        return text
    parts = [_count(n, noun) for n, noun in ((plan["n_review"], "review"), (plan["n_new"], "new concept")) if n]
    text = "%s, about %d minutes." % (" and ".join(parts), plan["estimated_minutes"])
    if mode == "catch_up":
        text = ("Catch-up session: %s due in all, so reviews come first and nothing new is added today. "
                % _count(plan["n_due_total"], "review")) + text
    elif mode == "finished":
        text = "Every concept is completed; these are due for review. " + text
    elif plan["n_due_total"] > plan["n_review"]:
        text += " %s more are due and will follow in later sessions." % _count(
            plan["n_due_total"] - plan["n_review"], "review")
    return text


def _html_path(view):
    target = view["summary"]["target"]
    done, total = target["completed"], target["total"]
    heading = "Path to %s" % target["display_name"] if target["domain"] else "Path through the whole curriculum"
    sentence = "%d of %d concepts completed (%d%%)." % (done, total, _percent(done, total))
    return "\n".join(['<section class="card">', "<h2>%s</h2>" % _e(heading),
                      _bar(done, total, sentence), "<p>%s</p>" % _e(sentence),
                      '<p class="muted">Projected finish: %s</p>' % _e(target["projection_note"]),
                      "</section>"])


def _html_forecast(view):
    days = view["forecast"]
    out = ['<section class="card">', "<h2>Reviews coming up</h2>"]
    if not any(day["due"] for day in days):
        out.append('<p class="muted">No reviews are scheduled in the next %d days.</p>' % len(days))
    else:
        out.append('<p class="muted small">Reviews falling due on each of the next %d days. '
                   "Today includes anything overdue.</p>" % len(days))
        out.append('<div class="chart">%s</div>' % _forecast_svg(days))
        out.append("<details><summary>Show as a table</summary><table>")
        out.append('<tr><th scope="col">Day</th><th scope="col">Reviews</th><th scope="col">Including</th></tr>')
        for n, day in enumerate(days):
            names = ", ".join(view["titles"].get(cid, cid) for cid in day["ids"])
            out.append('<tr><td>%s</td><td class="n">%d</td><td>%s</td></tr>'
                       % (_e(_day_label(day["date"], n)), day["due"], _e(names)))
        out.append("</table></details>")
    out.append("</section>")
    return "\n".join(out)


def _forecast_svg(days):
    """A column per day, each labelled with its count, so no value axis is needed."""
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
        date = clock.parse_date(day["date"])
        centre = CHART_SIDE + band * (n + 0.5)
        if day["due"]:
            height = max(2.0, (base - CHART_TOP) * day["due"] / float(tallest))
            left, top, r = centre - width / 2, base - height, min(COLUMN_CORNER, height)
            path = ("M%.1f,%.1f V%.1f Q%.1f,%.1f %.1f,%.1f H%.1f Q%.1f,%.1f %.1f,%.1f V%.1f Z"
                    % (left, base, top + r, left, top, left + r, top,
                       left + width - r, left + width, top, left + width, top + r, base))
            out.append('<g><title>%s</title><path class="col" d="%s"/><text class="num" x="%.1f" y="%.1f">%d</text></g>'
                       % (_e("%s: %s" % (_day_label(day["date"], n), _count(day["due"], "review"))),
                          path, centre, top - 6, day["due"]))
        number = str(date.day)
        if previous_month is not None and date.month != previous_month:
            number += " " + MONTHS[date.month - 1][:3]
        previous_month = date.month
        weekday = "Today" if n == 0 else WEEKDAYS[date.weekday()]
        out.append('<text%s x="%.1f" y="%d">%s</text><text x="%.1f" y="%d">%s</text>'
                   % (' class="now"' if n == 0 else "", centre, base + 17, weekday, centre, base + 33, number))
    out.append('<line class="base" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>'
               % (CHART_SIDE, base + 0.5, CHART_W - CHART_SIDE, base + 0.5))
    out.append("</svg>")
    return "".join(out)


def _html_patterns(view):
    patterns = view["summary"]["patterns_to_watch"]
    out = ['<section class="card">', "<h2>Patterns to watch</h2>"]
    if not patterns:
        out.append('<p class="muted">%s</p>' % NO_PATTERNS)
    else:
        out.append('<ul class="plain">')
        for entry in patterns:
            out.append('<li><strong>%s</strong> <span class="muted small">seen %s · in %s</span></li>'
                       % (_e(entry["pattern"]), _e(_times(entry["count"])), _e(", ".join(entry["concepts"]))))
        out.append("</ul>")
    out.append("</section>")
    return "\n".join(out)


def _html_projects(view):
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
    out.append("</section>")
    return "\n".join(out)


def _html_project(project, view):
    mark, word = PROJECT_MARKS[project["status"]]
    return ('<li><span class="mark%s" aria-hidden="true">%s</span><span class="tag">%s</span> %s '
            '<span class="muted small">%s</span></li>'
            % (" done" if project["status"] == "passed" else "", mark, _e(word), _e(project["title"]),
               _e(" · ".join([view["names"].get(project["domain"], project["domain"])] + _project_notes(project)))))


def _project_notes(project):
    notes = []
    if project["status"] == "passed":
        notes.append("best score %s of 100" % project.get("score"))
    elif project["status"] == "submitted":
        notes.append("score %s of 100, pass mark %d: revise and resubmit"
                     % (project.get("score"), C.PROJECT_PASS_SCORE))
    if project["status"] != "passed" and project["missing"]:
        needs = ", ".join(project["missing"])
        more = project["n_missing"] - len(project["missing"])
        notes.append("needs %s%s" % (needs, " and %d more" % more if more > 0 else ""))
    return notes


def _html_curriculum(view):
    key = " ".join('<span><span class="mark" aria-hidden="true">%s</span>%s</span>' % (mark, _e(word))
                   for mark, word in STATUS_MARKS.values())
    out = ["<section>", "<h2>Curriculum</h2>", '<p class="key">%s</p>' % key,
           '<p class="key">A percentage is your mastery of that concept. "%s" means its scheduled '
           "review has come round.</p>" % REVIEW_DUE]
    for domain in view["domains"]:
        active = any(c["status"] in ("in_progress", "available") or c["review_due"]
                     for module in domain["modules"] for c in module["concepts"])
        sentence = "%d of %d completed" % (domain["completed"], domain["total"])
        out.append('<details class="card domain"%s>' % (" open" if active else ""))
        out.append('<summary>%s<span class="count">%s</span>%s</summary>'
                   % (_e(domain["display_name"]), sentence,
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
    mark, word = STATUS_MARKS[concept["status"]]
    if concept["mastery"] is not None:
        word += " · %d%%" % _percent(concept["mastery"], 1)
    due = ' <span class="tag">%s</span>' % REVIEW_DUE if concept["review_due"] else ""
    return ('<li><span class="mark%s" aria-hidden="true">%s</span><span class="name">%s</span>'
            '<span class="state">%s%s</span></li>'
            % (" done" if concept["status"] in ("completed", "placed") else "", mark,
               _e(concept["title"]), _e(word), due))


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
    for section in (_md_glance, _md_plan, _md_path, _md_domains, _md_active,
                    _md_forecast, _md_patterns, _md_projects):
        lines += [""] + section(view)
    lines += ["", "_Study minutes are estimates. dashboard.html has every concept and its status._", ""]
    return "\n".join(lines)


def _md_glance(view):
    game = _as_dict(view["summary"]["gamification"])
    level, streak, week = (_as_dict(game.get(key)) for key in ("level", "streak", "week"))
    counts = view["summary"]["counts"]
    return ["## At a glance", "",
            "- Level %d (%s), %s XP" % (_whole(level.get("level")) or 1, _m(_text(level.get("title"))),
                                        _thousands(_whole(game.get("xp")))),
            "- Day streak: %d (longest %d)" % (_whole(streak.get("current")), _whole(streak.get("longest"))),
            "- This week: %d of %d study days, %d minutes (estimated)"
            % (_whole(week.get("active_days_this_week")), _whole(week.get("days_per_week")),
               _whole(week.get("minutes_this_week"))),
            "- Today: %d of %d minutes (estimated)" % (_whole(game.get("minutes_today")),
                                                      _whole(game.get("goal_minutes"))),
            "- Concepts: %d completed (%d of them placed, unverified), %d in progress, %d available, "
            "%d locked, of %d" % (counts["completed"], counts["unverified"], counts["in_progress"],
                                  counts["available"], counts["locked"], counts["total"])]


def _md_plan(view):
    queue = view["plan"]["queue"]
    lines = ["## Today's plan", "", _plan_sentence(view["plan"])]
    if queue:
        lines.append("")
    for n, item in enumerate(queue[:MD_PLAN_ITEMS], 1):
        lines.append("%d. %s: %s (%s, about %d min) - %s"
                     % (n, PLAN_KIND_WORDS.get(item["kind"], item["kind"]), _m(item["title"]),
                        _m(view["names"].get(item["domain"], item["domain"])), item["est_minutes"], _m(item["why"])))
    if len(queue) > MD_PLAN_ITEMS:
        lines.append("%d. ... and %d more" % (MD_PLAN_ITEMS + 1, len(queue) - MD_PLAN_ITEMS))
    return lines


def _md_path(view):
    target = view["summary"]["target"]
    heading = "Path to %s" % target["display_name"] if target["domain"] else "Path through the whole curriculum"
    return ["## " + heading, "",
            "%d of %d concepts completed (%d%%)." % (target["completed"], target["total"],
                                                     _percent(target["completed"], target["total"])),
            "Projected finish: " + target["projection_note"]]


def _md_domains(view):
    lines = ["## Domains", "", "| Domain | Completed | Share |", "|---|---|---|"]
    for domain in view["summary"]["domains"]:
        lines.append("| %s | %d of %d | %d%% |" % (_m(domain["display_name"]), domain["completed"],
                                                   domain["total"], _percent(domain["completed"], domain["total"])))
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
        if concept["review_due"]:
            word += ", " + REVIEW_DUE
        lines.append("- %s %s: %s (%s)" % (mark, word, _m(concept["title"]), _m(domain_name)))
    if len(active) > MD_ACTIVE_CONCEPTS:
        lines.append("- ... and %d more (see dashboard.html)" % (len(active) - MD_ACTIVE_CONCEPTS))
    return lines


def _md_forecast(view):
    lines = ["## Reviews coming up (%d days)" % len(view["forecast"]), ""]
    due_days = [(n, day) for n, day in enumerate(view["forecast"]) if day["due"]]
    if not due_days:
        lines.append("No reviews are scheduled.")
    for n, day in due_days:
        lines.append("- %s: %d%s" % (_day_label(day["date"], n), day["due"],
                                     " (includes anything overdue)" if n == 0 else ""))
    return lines


def _md_patterns(view):
    patterns = view["summary"]["patterns_to_watch"]
    lines = ["## Patterns to watch", ""]
    if not patterns:
        lines.append(NO_PATTERNS)
    for entry in patterns:
        lines.append("- %s - seen %s (%s)" % (_m(entry["pattern"]), _times(entry["count"]),
                                              _m(", ".join(entry["concepts"]))))
    return lines


def _md_projects(view):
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
    return lines


# =============================================================================
# Small helpers
# =============================================================================

def _e(text):
    """Escape text for HTML, both between tags and inside attribute values."""
    return html.escape(str(text), quote=True)


def _m(text):
    """One line of text made safe for Markdown: no raw HTML, no table breaks."""
    line = " ".join(str(text).split())
    return line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|")


def _text(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def _whole(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return 0
    return int(value)


def _percent(part, whole):
    """Whole-number percentage, rounded half up and never above 100."""
    if not whole or whole <= 0:
        return 0
    return int(max(0, min(100, math.floor(100.0 * part / whole + 0.5))))


def _thousands(n):
    return "{:,}".format(n)


def _count(n, noun):
    return "%d %s%s" % (n, noun, "" if n == 1 else "s")


def _times(n):
    return "once" if n == 1 else "%d times" % n


def _long_date(d):
    return "%d %s %d" % (d.day, MONTHS[d.month - 1], d.year)


def _day_label(date_text, offset):
    if offset == 0:
        return "Today"
    d = clock.parse_date(date_text)
    return "%s %d %s" % (WEEKDAYS[d.weekday()], d.day, MONTHS[d.month - 1][:3])


def _n_completed(ids, statuses):
    return sum(1 for cid in ids if statuses[cid]["status"] == "completed")


def _domain_names(cur):
    return {entry["domain"]: entry["display_name"] for entry in cur.domains()}


def _as_date(value):
    if isinstance(value, datetime):
        return value.date()
    parsed = clock.parse_date(value) if isinstance(value, str) else value
    if not isinstance(parsed, date):
        raise ValueError("today must be a date or 'YYYY-MM-DD', got %r" % (value,))
    return parsed


def _as_dict(value):
    return value if isinstance(value, dict) else {}
