"""dashboard.py: progress_summary, dashboard.html and PROGRESS.md.

Exact answers come from the small curriculum of test_surfaces_support (known
shape). Tests on the shipped curriculum, whose content is revised over time,
assert properties only: no counts, no titles.
"""

import copy
import json
import math
import os
import re
import sys
import unittest
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _paths  # noqa: E402

if _paths.SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _paths.SCRIPTS_DIR)

from test_surfaces_support import HomeCase, NOW, SmallHomeCase, TODAY, contrast, day  # noqa: E402

from ettalib import clock, dashboard, gamify, placement, quizflow, session, store  # noqa: E402
from ettalib.errors import EttaError  # noqa: E402
from ettalib import mastery as mastery_calc  # noqa: E402
from ettalib import constants as C  # noqa: E402

NASTY_NAME = 'Ada <script>alert(1)</script> "quoted" & \'co\''
NASTY_PATTERN = "<script>alert('x')</script> drops the sign"
# The keys under which the record holds text someone typed (C171).
FREE_TEXT_KEYS = ("name", "goal", "interests", "text", "q", "a", "correct", "pattern", "note", "headline",
                  "summary", "feedback", "title", "label", "notes", "preferences")

# Elements that never have a closing tag (HTML) or are written self-closed (SVG).
VOID = {"meta", "br", "hr", "img", "input", "link", "path", "line", "rect", "circle"}


class PageCheck(HTMLParser):
    """Parses a page, recording its tags and text and any nesting mistake."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open, self.errors, self.tags, self.attributes, self.text = [], [], [], [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes.extend((tag, name, value) for name, value in attrs)
        if tag not in VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes.extend((tag, name, value) for name, value in attrs)

    def handle_endtag(self, tag):
        if tag in VOID and (not self.open or self.open[-1] != tag):
            return     # </circle> after a <circle> holding a <title>: opened as void above
        if not self.open or self.open[-1] != tag:
            self.errors.append("</%s> closes %r" % (tag, self.open[-1:]))
        else:
            self.open.pop()

    def handle_data(self, data):
        if self.open and self.open[-1] != "style":
            self.text.append(data)


def parse(page):
    check = PageCheck()
    check.feed(page)
    check.close()
    return check


def visible(page):
    """The words a reader sees, with every run of white space as one space."""
    return " ".join(" ".join(parse(page).text).split())


def section(page, heading):
    """The HTML of the card whose <h2> is `heading`."""
    start = page.index("<h2>%s</h2>" % heading)
    return page[start:page.index("</section>", start)]


def assert_tables_wrapped(case, page):
    """Every table of the page sits alone in a box that scrolls sideways by itself."""
    opened = closed = 0
    for match in re.finditer(r"<table\b", page):
        opened += 1
        case.assertTrue(page[:match.start()].endswith('<div class="tablewrap">'), page[match.start() - 60:match.end()])
    for match in re.finditer(r"</table>", page):
        closed += 1
        case.assertTrue(page[match.end():].startswith("</div>"), page[match.start():match.end() + 20])
    case.assertEqual(opened, closed)


def svg_with_title(page, title_id):
    start = page.rindex("<svg", 0, page.index('id="%s"' % title_id))
    return page[start:page.index("</svg>", start) + len("</svg>")]


class DashboardMixin(object):
    def generate(self, now=None):
        out = dashboard.generate(self.home, self.state, self.cur, TODAY, now)
        return out, self.read("dashboard.html"), self.read("PROGRESS.md")


class SmallCase(DashboardMixin, SmallHomeCase):
    def mixed_learner(self):
        """One concept in each status, a review due, mistakes, a submitted project.

        alg_001, alg_002 placed; alg_003 completed; alg_004 quizzed but under the gate;
        alg_009 (a bridge) completed with its review two days late; alg_007 lesson started,
        no quiz yet; trig_001 available; everything else locked (alg_010 is the capstone).
        """
        self.finish_onboarding()
        for cid in ("alg_001", "alg_002"):
            self.place(cid)
        self.complete("alg_003", on=-5, due=20)
        self.update_row("alg_004", attempts=2, mastery=0.55, window=[1, 0, 1, 0, 1, 1], due=day(3),
                        last_attempt=day(-1), lesson_started=day(-4),
                        mistakes=[{"date": day(-1), "q": "Solve", "a": "3", "correct": "-3",
                                   "pattern": NASTY_PATTERN, "note": "n"},
                                  {"date": day(-2), "q": "Solve", "a": "3", "correct": "-3",
                                   "pattern": "sign_error", "note": None}])
        self.complete("alg_009", on=-9, due=-2)
        self.update_row("alg_007", lesson_started=day(0))
        self.state["xp"]["total"] = 1130
        self.state["streak"] = {"current": 5, "longest": 9, "last_active": day(0)}
        self.state["activity"]["seconds"] = {day(0): 1080, day(-2): 1500}
        self.state["projects"]["alg_proj_01"] = {
            "status": "submitted", "score": 55, "date": day(-2), "attempts": 2,
            "submissions": [{"date": day(-2), "score": 55, "status": "revise", "headline": "Clear <i>steps</i>"},
                            {"date": day(-9), "score": 40, "status": "revise"}]}

    def concept_rows(self, page):
        """{concept title: "mark words tags"} read back from the curriculum lists."""
        rows = {}
        for chunk in page.split('<ul class="concepts">')[1:]:
            for item in chunk.split("</ul>")[0].split("</li>")[:-1]:
                check = parse(item + "</li>")
                pieces = [" ".join(piece.split()) for piece in check.text if piece.strip()]
                rows[pieces[1]] = " ".join([pieces[0]] + pieces[2:])
        return rows

    def title(self, cid):
        return self.cur.meta(cid)["title"]


# =============================================================================
# The page as a whole
# =============================================================================

class HtmlTest(SmallCase):
    def test_writes_both_files_and_reports_them(self):
        self.mixed_learner()
        out, page, text = self.generate()
        self.assertEqual(out, {"paths": ["dashboard.html", "PROGRESS.md"],
                               "dirty": ["dashboard.html", "PROGRESS.md"]})
        self.assertTrue(page.startswith("<!DOCTYPE html>"))
        self.assertTrue(text.startswith("# Etta progress"))

    def test_page_parses_cleanly(self):
        self.mixed_learner()
        check = parse(self.generate()[1])
        self.assertEqual(check.errors, [])
        self.assertEqual(check.open, [])
        for tag in ("html", "head", "title", "style", "body", "main", "header", "svg", "details", "footer"):
            self.assertIn(tag, check.tags)

    def test_page_is_self_contained(self):
        self.mixed_learner()
        page = self.generate()[1]
        check = parse(page)
        for forbidden in ("http://", "https://", "<script", "@import", "url(", "javascript:", "@font-face"):
            self.assertNotIn(forbidden, page.lower())
        for tag in ("script", "link", "img", "iframe", "object", "embed", "a", "form", "base", "image", "use",
                    "foreignobject"):
            self.assertNotIn(tag, check.tags)
        for tag, name, value in check.attributes:
            self.assertFalse(name.startswith("on"), (tag, name))
            self.assertNotIn(name, ("src", "href", "xlink:href", "srcset", "action"), (tag, name))
        self.assertEqual(check.tags.count("style"), 1)

    def test_a_wide_table_scrolls_in_its_own_box_not_the_page(self):
        """C122: the 'By subject' table made the whole page slide sideways on a phone."""
        self.mixed_learner()
        page = self.generate()[1]
        assert_tables_wrapped(self, page)
        self.assertGreaterEqual(page.count("<table>"), 2)
        self.assertIn(".tablewrap{overflow-x:auto}", dashboard.CSS)
        printed = dashboard.CSS[dashboard.CSS.index("@media print"):]
        self.assertIn(".chart,.tablewrap{overflow:visible}", printed)

    def test_light_dark_print_and_narrow_screens(self):
        page = self.generate()[1]
        self.assertIn("color-scheme:light dark", page)
        self.assertIn("@media (prefers-color-scheme:dark)", page)
        self.assertIn("@media print", page)
        self.assertIn("@media (max-width:", page)
        self.assertIn(("meta", "name", "viewport"), parse(page).attributes)
        # Print comes after dark, so a dark-mode reader still prints dark text on white.
        self.assertGreater(page.index("@media print"), page.index("@media (prefers-color-scheme:dark)"))
        printed = page[page.index("@media print"):]
        self.assertIn("--page:#ffffff", printed)
        self.assertIn("--ink:#000000", printed)

    def test_every_color_has_a_dark_value(self):
        css = dashboard.CSS
        light = css[css.index(":root{"):css.index("}", css.index(":root{"))]
        dark_start = css.index("@media (prefers-color-scheme:dark)")
        dark = css[dark_start:css.index("}}", dark_start)]
        for name in re.findall(r"(--[a-z0-9]+):", light):
            self.assertIn(name + ":", dark, name)
        # Inside the rules, colors are only ever the variables.
        rules = css[css.index("}}", dark_start):css.index("@media print")]
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,6}\b", rules), [])

    def test_learner_and_tutor_text_is_escaped(self):
        self.mixed_learner()
        self.state["learner"]["name"] = NASTY_NAME
        self.state["learner"]["goal"] = "physics <b>& more</b>"
        _, page, text = self.generate()
        check = parse(page)
        self.assertEqual(check.errors, [])
        self.assertNotIn("<script", page)
        self.assertNotIn("<b>", page)
        self.assertNotIn("<i>", page)
        self.assertNotIn("script", check.tags)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertIn("&quot;quoted&quot;", page)
        # After parsing, the reader sees exactly what was typed.
        seen = visible(page)
        self.assertIn(" ".join(NASTY_NAME.split()), seen)
        self.assertIn(NASTY_PATTERN.lower(), seen)
        self.assertIn("physics <b>& more</b>", seen)
        self.assertIn("Clear <i>steps</i>", seen)
        # The text twin is safe to open in a Markdown viewer that renders HTML.
        self.assertNotIn("<script", text)
        self.assertNotIn("<b>", text)
        self.assertNotIn("<i>", text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", text)

    def test_no_text_of_the_record_or_the_curriculum_reaches_a_page_as_markup(self):
        """C171: escaping is done by hand at each place a text is written, so a forgotten
        one is found here: every text the record holds and every title of the curriculum
        carries a tag, and neither page may hold it as one."""
        marker = '<zz9 onload="x">'

        def marked(value, key=None):
            if isinstance(value, dict):
                return {k: marked(v, k) for k, v in value.items()}
            if isinstance(value, list):
                return [marked(v, key) for v in value]
            if isinstance(value, str) and key in FREE_TEXT_KEYS:
                return value + marker
            return value

        self.mixed_learner()
        self.state["learner"].update(name="Ada", goal="physics", interests=["sailing"])
        self.state["notes"] = [{"date": day(-1), "text": "likes worked examples"}]
        for key in ("learner", "notes", "preferences", "concepts", "projects", "badges", "milestones"):
            if key in self.state:
                self.state[key] = marked(self.state[key], key)
        real_meta = self.cur.meta

        def meta(cid):
            entry = dict(real_meta(cid))
            for key in ("title", "module"):
                if isinstance(entry.get(key), str):
                    entry[key] += marker
            return entry

        with mock.patch.object(self.cur, "meta", side_effect=meta):
            _, page, text = self.generate()
        check = parse(page)
        self.assertEqual(check.errors, [])
        self.assertNotIn("zz9", check.tags)
        self.assertNotIn("<zz9", page)
        self.assertNotIn("<zz9", text)
        self.assertGreater(page.count("&lt;zz9"), 5, "the marked texts are on the page, escaped")

    def test_status_is_always_a_mark_and_a_word(self):
        self.mixed_learner()
        _, page, text = self.generate()
        seen = visible(page)
        for mark, word in dashboard.STATUS_MARKS.values():
            self.assertIn(mark, page)
            self.assertIn(word, seen)
        rows = self.concept_rows(page)
        self.assertEqual(len(rows), len(self.cur.ids()))
        self.assertEqual(rows[self.title("alg_001")], "✓ Placed (unverified)")
        self.assertEqual(rows[self.title("alg_003")], "✓ Completed · 90%")
        self.assertEqual(rows[self.title("alg_004")], "• In progress · 55%")
        self.assertEqual(rows[self.title("alg_009")], "✓ Bridge Completed · 90% review due")
        self.assertEqual(rows[self.title("alg_007")], "• In progress")
        self.assertEqual(rows[self.title("trig_001")], "○ Available")
        self.assertEqual(rows[self.title("alg_005")], "🔒 Locked")
        self.assertEqual(rows[self.title("alg_010")], "🔒 Capstone Locked")
        self.assertIn("review due", text)

    def test_mastery_is_shown_beside_every_started_concept_and_only_those(self):
        self.mixed_learner()
        rows = self.concept_rows(self.generate()[1])
        for cid in self.cur.ids():
            started = store.row(self.state, cid)["attempts"] > 0
            self.assertEqual("%" in rows[self.title(cid)], started, cid)

    def test_header_figures(self):
        self.mixed_learner()
        _, page, _ = self.generate()
        seen = visible(page)
        self.assertIn("Goal: physics", seen)
        self.assertIn("Working toward Pre-Calculus", seen)
        self.assertIn("Eager Learner · 1,130 XP", seen)       # 1130 XP is level 2 (400 for the first level)
        self.assertIn("Day streak 5", seen)
        self.assertIn("Study today about 18 min", seen)
        self.assertIn("estimated from your activity", seen)
        self.assertIn("730 of 800 XP toward the next level",
                      [value for _, name, value in parse(page).attributes if name == "aria-label"])

    def test_study_minutes_are_always_about(self):
        self.mixed_learner()
        _, page, text = self.generate()
        seen = visible(page)
        for match in re.finditer(r"(\S+) (\d+) min\b", seen):
            # Every measured figure says "about"; the daily goal is the learner's own setting.
            self.assertIn(match.group(1), ("about", "goal"), seen[max(0, match.start() - 40):match.end()])
        self.assertIn("This week 2 of 4 study days · about 43 min", seen)     # 18 today, 25 two days ago
        self.assertIn("- Study today: about 18 of 30 minutes (estimated)", text)
        self.assertIn("- This week: 2 of 4 study days, about 43 minutes (estimated)", text)

    def test_todays_plan_lists_the_queue(self):
        self.mixed_learner()
        plan = session.build(self.state, self.cur, TODAY)
        self.assertTrue(plan["queue"])
        _, page, text = self.generate()
        seen = visible(page)
        for item in plan["queue"]:
            self.assertIn(item["title"], seen)
            self.assertIn(item["why"], seen)
            self.assertIn(item["title"], text)
        self.assertIn("about %d minutes" % plan["estimated_minutes"], seen)

    def test_a_check_item_from_the_session_is_shown(self):
        """SPEC-2 3.6: a check comes as {"kind", "id", "for"}; the page names both concepts."""
        self.mixed_learner()
        plan = session.build(self.state, self.cur, TODAY)
        plan["queue"].insert(0, {"kind": "check", "id": "alg_002", "for": "alg_004"})
        with mock.patch.object(session, "build", return_value=plan):
            _, page, text = self.generate()
        seen = visible(section(page, "Today's plan"))
        self.assertIn("Check %s Algebra · about %d min · a quick check before %s"
                      % (self.title("alg_002"), C.REVIEW_MINUTES, self.title("alg_004")), seen)
        self.assertIn("1. Check: %s (Algebra, about %d min) - a quick check before %s"
                      % (self.title("alg_002"), C.REVIEW_MINUTES, self.title("alg_004")), text)

    def test_plan_notes(self):
        plan = {"mode": "normal", "queue": [{"id": "x"}], "goal_minutes": 30, "over_goal_by": 6,
                "mixed_option": {"concepts": ["a", "b", "c"], "est_minutes": 12},
                "milestone": {"due": True, "last": None}, "consolidate": True}
        notes = dashboard._plan_notes(plan)
        self.assertEqual(len(notes), 4)
        self.assertIn("about 6 minutes over your daily goal of 30", notes[0])
        self.assertIn("3 of the reviews can be taken together as one mixed sheet (about 12 min)", notes[1])
        self.assertIn("milestone review is due", notes[2])
        self.assertIn("No new concept today", notes[3])
        self.assertEqual(dashboard._plan_notes({"mode": "normal", "queue": [], "over_goal_by": 0}), [])

    def test_plan_notes_give_the_true_reason_and_honor_the_weekly_new_topic_rule(self):
        """The page says why the plan runs over the goal from what the plan holds, and on a day
        the weekly new-topic rule adds a concept it does not also say "no new concept today"."""
        def notes(queue, **extra):
            plan = {"mode": "normal", "queue": queue, "goal_minutes": 15, "over_goal_by": 11}
            plan.update(extra)
            return dashboard._plan_notes(plan)
        self.assertIn("so that a short daily goal still has room for something new",
                      notes([{"kind": "review"}, {"kind": "new"}])[0])
        self.assertIn("so that the lesson already begun is finished",
                      notes([{"kind": "review"}, {"kind": "continue"}])[0])
        self.assertIn("so that reviews which have waited are not left waiting longer",
                      notes([{"kind": "review"}, {"kind": "review"}])[0])
        # A 20-minute concept after 14 minutes of study is over the goal only because of those 14.
        self.assertEqual(notes([{"kind": "new"}], goal_minutes=30, over_goal_by=4, minutes_today=14),
                         ["With the 14 minutes already studied today, that is about 4 minutes over your "
                          "daily goal of 30."])
        self.assertEqual(notes([{"kind": "continue"}], goal_minutes=15, over_goal_by=6, minutes_today=1),
                         ["With the 1 minute already studied today, that is about 6 minutes over your daily "
                          "goal of 15, so that the lesson already begun is finished."])
        weekly = notes([{"kind": "review"}, {"kind": "new"}], consolidate=True, weekly_new="alg_028")
        self.assertEqual(len(weekly), 2)
        self.assertIn("One new concept today", weekly[1])
        self.assertNotIn("No new concept today", " ".join(weekly))

    def test_a_check_names_what_it_comes_before_once(self):
        """The engine's `why` for a check already says what it comes before; the page does not repeat it."""
        view = {"titles": {"alg_004": "Four"}}
        item = {"kind": "check", "id": "alg_002", "for": "alg_004",
                "why": "placed, not yet checked; a quick check before Four"}
        self.assertEqual(dashboard._plan_why(item, view), "placed, not yet checked; a quick check before Four")
        self.assertEqual(dashboard._plan_why(dict(item, why=""), view), "a quick check before Four")

    def test_plan_sentence_counts_the_reviews_left_for_later(self):
        plan = {"mode": "normal", "queue": [{"kind": "review"}], "n_review": 1, "n_new": 0,
                "estimated_minutes": 6}
        self.assertIn("2 more reviews are due and will follow in later sessions.",
                      dashboard._plan_sentence(dict(plan, n_due_total=3)))
        self.assertIn("1 more review is due and will follow in later sessions.",
                      dashboard._plan_sentence(dict(plan, n_due_total=2)))

    def test_plan_sentence_counts_a_check_on_its_own(self):
        """The engine's n_review counts a check with the reviews; the page names it as a check,
        and a check is not taken for one of the due reviews when counting those left for later."""
        queue = [{"kind": "review"}, {"kind": "review"}, {"kind": "check"}, {"kind": "new"}]
        plan = {"mode": "normal", "queue": queue, "n_review": 3, "n_new": 1, "n_due_total": 2,
                "estimated_minutes": 30}
        self.assertEqual(dashboard._plan_sentence(plan), "2 reviews, 1 check and 1 new concept, about 30 minutes.")
        self.assertIn("1 more review is due", dashboard._plan_sentence(dict(plan, n_due_total=3)))
        alone = {"mode": "normal", "queue": [{"kind": "check"}], "n_review": 1, "n_new": 0, "n_due_total": 0,
                 "estimated_minutes": 6}
        self.assertEqual(dashboard._plan_sentence(alone), "1 check, about 6 minutes.")
        plain = {"mode": "normal", "queue": [{"kind": "review"}, {"kind": "new"}], "n_review": 1, "n_new": 1,
                 "n_due_total": 1, "estimated_minutes": 21}
        self.assertEqual(dashboard._plan_sentence(plain), "1 review and 1 new concept, about 21 minutes.")

    def test_plan_sentence_names_a_lesson_to_finish_and_no_new_concept_while_settling(self):
        plan = {"mode": "normal", "queue": [{"kind": "review"}, {"kind": "continue"}], "n_review": 1,
                "n_new": 1, "n_due_total": 1, "estimated_minutes": 25, "consolidate": True}
        self.assertEqual(dashboard._plan_sentence(plan), "1 review and 1 lesson to finish, about 25 minutes.")
        self.assertIn("No new concept today", " ".join(dashboard._plan_notes(plan)))
        two = dict(plan, queue=[{"kind": "continue"}, {"kind": "continue"}, {"kind": "testout"}], n_due_total=0)
        self.assertEqual(dashboard._plan_sentence(two), "2 lessons to finish and 1 test-out, about 25 minutes.")

    def test_plan_words_for_every_item_kind(self):
        for kind in ("review", "relearn", "check", "continue", "new", "testout"):
            self.assertTrue(dashboard.PLAN_KIND_WORDS[kind][0].isupper(), kind)
        self.assertIn("Every concept is completed; these reviews keep it fresh",
                      dashboard._plan_sentence({"mode": "maintenance", "queue": [{"id": "x"}], "n_review": 1,
                                                "n_new": 0, "n_due_total": 1, "estimated_minutes": 6}))

    def test_first_run_page(self):
        _, page, text = self.generate()
        self.assertEqual(parse(page).errors, [])
        self.assertIn("placement check has not been done yet", page)
        self.assertIn("placement check has not been done yet", text)
        self.assertIn("No reviews are scheduled", page)
        self.assertNotIn("fc-title", page)                   # no forecast chart
        self.assertNotIn("pt-title", page)                   # no progress chart yet
        self.assertIn("map-title", page)                     # the subject map is always there
        self.assertNotIn("Pick up where you left off", page)
        self.assertIn("No mistake patterns recorded yet", page)
        self.assertIn("No mistake patterns recorded yet", text)
        self.assertIn("- 🔒 Locked: %d projects (a project opens when" % len(self.cur.projects()), text)
        self.assertIn("No projects are open yet", page)
        self.assertIn("Not enough data yet", page)

    def test_a_home_without_a_full_week_shows_a_sentence(self):
        self.finish_onboarding()
        self.update_row("alg_003", attempts=1, mastery=0.9)
        page = self.generate()[1]
        self.assertNotIn("pt-title", page)
        self.assertIn("This week: 1 concept completed", visible(section(page, "Progress over time")))

    def test_forecast_chart(self):
        self.mixed_learner()
        _, page, text = self.generate()
        svg = svg_with_title(page, "fc-title")
        self.assertIn("<desc", svg)
        self.assertIn("Today: 1", svg)                         # alg_009 is overdue
        self.assertIn("%s: 1" % dashboard._day_label(day(3), 3), svg)   # alg_004
        self.assertEqual(svg.count('class="col"'), 2)          # one column per day that has reviews
        forecast = section(page, "Reviews coming up")
        self.assertIn("Show as a table", forecast)
        self.assertEqual(forecast.count("<tr>"), 15)           # header row and 14 days
        self.assertIn("- Today: 1 (includes anything overdue)", text)

    def test_every_chart_is_labeled(self):
        self.mixed_learner()
        page = self.generate()[1]
        for svg in re.findall(r"<svg[^>]*>", page):
            self.assertIn('role="img"', svg)
            self.assertTrue("aria-labelledby" in svg or "aria-label=" in svg, svg)

    def test_projects_section_and_journal(self):
        self.mixed_learner()
        _, page, text = self.generate()
        seen = visible(section(page, "Projects"))
        self.assertIn("Submitted Model a Line", seen)
        self.assertIn("score 55 of 100, passing score 70", seen)
        self.assertIn("2 locked projects", seen)
        self.assertIn("Project journal", seen)
        self.assertIn("%s Model a Line 55 of 100 ↻ Revise Clear <i>steps</i>" % dashboard._short_date(day(-2), True),
                      seen)
        self.assertIn("%s Model a Line 40 of 100 ↻ Revise" % dashboard._short_date(day(-9), True), seen)
        self.assertLess(seen.index("Dec " + day(-2)[-2:].lstrip("0")), seen.index("Dec " + day(-9)[-2:].lstrip("0")))
        self.assertIn("• Submitted: Model a Line", text)
        self.assertIn("- 🔒 Locked: 2 projects", text)
        self.assertIn("Project journal, newest first:", text)
        self.assertIn("- %s: Model a Line, 55 of 100, ↻ Revise - Clear &lt;i&gt;steps&lt;/i&gt;"
                      % dashboard._short_date(day(-2), True), text)

    def test_journal_reads_every_project_newest_first(self):
        self.mixed_learner()
        self.state["projects"]["trig_proj_01"] = {
            "status": "passed", "score": 90, "date": day(-1), "attempts": 1,
            "submissions": [{"date": day(-1), "score": 90, "status": "pass", "headline": "Neat"}]}
        journal = dashboard._journal(self.state, self.cur)
        self.assertEqual([(e["date"], e["project"], e["result"]) for e in journal],
                         [(day(-1), "Measure a Tree", "pass"), (day(-2), "Model a Line", "revise"),
                          (day(-9), "Model a Line", "revise")])
        self.assertEqual(journal[0]["headline"], "Neat")
        self.assertEqual(journal[2]["headline"], "")

    def test_journal_result_words(self):
        self.assertEqual(dashboard._submission_result("pass", 40), "pass")
        self.assertEqual(dashboard._submission_result("passed", None), "pass")
        self.assertEqual(dashboard._submission_result("revise", 95), "revise")
        self.assertEqual(dashboard._submission_result(None, C.PROJECT_PASS_SCORE), "pass")
        self.assertEqual(dashboard._submission_result(None, C.PROJECT_PASS_SCORE - 1), "revise")
        self.assertEqual(dashboard._submission_result(None, None), "revise")

    def test_generating_changes_nothing_and_is_repeatable(self):
        self.mixed_learner()
        self.save()
        before_memory = copy.deepcopy(self.state)
        before_disk = self.saved_state()
        before_events = self.events()
        _, first_page, first_text = self.generate()
        _, second_page, second_text = self.generate()
        self.assertEqual((first_page, first_text), (second_page, second_text))
        self.assertEqual(self.state, before_memory)
        self.assertEqual(self.saved_state(), before_disk)
        self.assertEqual(self.events(), before_events)

    def test_today_may_be_a_string_or_a_datetime(self):
        self.mixed_learner()
        expected = dashboard.progress_summary(self.state, self.cur, TODAY)
        self.assertEqual(dashboard.progress_summary(self.state, self.cur, day(0)), expected)
        self.assertEqual(dashboard.progress_summary(self.state, self.cur, datetime(2026, 12, 20, 9, 30)), expected)
        for bad in (None, "soon", 20261220):
            with self.assertRaises(ValueError):
                dashboard.progress_summary(self.state, self.cur, bad)

    def test_each_module_and_subject_shows_its_own_count(self):
        self.mixed_learner()
        page = self.generate()[1]
        self.assertIn('Numbers<span class="count">3 of 3</span>', page)
        self.assertIn('Linear<span class="count">0 of 3</span>', page)
        self.assertIn('Quadratics<span class="count">1 of 3</span>', page)
        self.assertIn('Algebra<span class="count">4 of 10 completed (2 placed, not yet checked)</span>', page)
        self.assertIn('Trigonometry<span class="count">0 of 3 completed</span>', page)

    def test_damaged_optional_sections_do_not_break_the_page(self):
        self.mixed_learner()
        self.state["learner"] = {"name": 42, "goal": None, "target": "not_a_domain"}
        self.state["concepts"]["alg_004"]["mistakes"] = ["junk", {"pattern": 7}, {"pattern": "  "}]
        self.state["badges"] = "junk"
        self.state["xp"]["by_day"] = ["junk"]
        self.state["projects"]["trig_proj_01"] = {"submissions": ["junk", {"score": "x", "date": 5}, None]}
        self.state["projects"]["calc1_proj_01"] = {"submissions": "junk"}
        self.state["milestones"] = 7
        self.update_row("alg_003", recent="junk", completed_on=12)
        _, page, text = self.generate()
        self.assertEqual(parse(page).errors, [])
        self.assertIn("Your progress", page)
        self.assertIn("Path through the whole curriculum", page)
        self.assertIn("undated: Measure a Tree, no score, ↻ Revise", text)

    def test_a_part_1_state_renders(self):
        """A state written before badges, XP by day, submissions and quiz history existed."""
        self.mixed_learner()
        for key in ("badges", "milestones"):
            self.state.pop(key, None)
        self.state["xp"] = {"total": 1130, "modules": [], "domains": [], "projects": []}
        self.state["projects"]["alg_proj_01"] = {"status": "submitted", "score": 55, "date": day(-2),
                                                 "attempts": 1}
        _, page, text = self.generate()
        self.assertEqual(parse(page).errors, [])
        self.assertNotIn("Project journal", page)
        self.assertIn("Submitted Model a Line", visible(page))


# =============================================================================
# The parts SPEC-2 section 5 adds
# =============================================================================

class ResumeTest(SmallCase):
    def pending(self, **fields):
        quiz = {"quiz_id": "q-20261220-140000-alg_003", "kind": "standard", "concept": "alg_003",
                "title": self.title("alg_003"), "created_at": clock.iso(NOW - timedelta(hours=1)),
                "date": day(0), "public": [{"id": "q1", "type": "free_response", "prompt": "Why?"}],
                "sealed": store.seal([]), "hash": "h", "answers": None, "objective": None}
        quiz.update(fields)
        store.write_pending(self.home, quiz)

    def resume_card(self, page):
        start = page.index('<section class="card resume"')
        return visible(page[start:page.index("</section>", start)])

    def test_a_lesson_begun_is_where_to_pick_up(self):
        self.mixed_learner()
        _, page, text = self.generate()
        card = self.resume_card(page)
        self.assertIn("Pick up where you left off Finish the lesson %s" % self.title("alg_007"), card)
        self.assertIn("Algebra · lesson started today, not finished", card)
        self.assertIn("**Pick up where you left off:** Finish the lesson - %s (Algebra): "
                      "lesson started today, not finished." % self.title("alg_007"), text)

    def test_the_line_is_session_resume(self):
        self.mixed_learner()
        expected = session.resume(self.state, self.cur, TODAY)
        page = self.generate()[1]
        self.assertIn(expected["reason"], self.resume_card(page))

    def test_a_quiz_in_progress_comes_first(self):
        self.mixed_learner()
        self.pending()
        _, page, text = self.generate()
        self.assertIn("Finish the quiz %s" % self.title("alg_003"), self.resume_card(page))
        self.assertIn("Finish the quiz - %s (Algebra)" % self.title("alg_003"), text)
        self.pending(answers={"q1": "because"})
        self.assertIn("Quiz to grade %s" % self.title("alg_003"), self.resume_card(self.generate()[1]))

    def test_a_sheet_on_several_concepts_is_named_by_its_kind(self):
        self.mixed_learner()
        self.pending(kind="mixed", concept=None, title=None, quiz_id="q-20261220-140000-mixed")
        self.assertIn("Finish the quiz Mixed review sheet", self.resume_card(self.generate()[1]))

    def test_an_expired_or_damaged_quiz_is_not_offered(self):
        self.mixed_learner()
        self.pending(created_at=clock.iso(NOW - timedelta(hours=C.PENDING_QUIZ_TTL_HOURS + 1)))
        self.assertIn("Finish the lesson", self.resume_card(self.generate()[1]))
        with open(self.path("pending", "quiz.json"), "w", encoding="utf-8") as handle:
            handle.write('{"quiz_id": "q-1", "sealed": "x", "public": 5}')
        self.assertIn("Finish the lesson", self.resume_card(self.generate()[1]))
        # C124: the same for a file of the wrong shape that has not expired. Quiz status now
        # answers "damaged" for it, so the page no longer leans on catching every exception.
        for wrong in ({"public": 5}, {"public": ["q1"]}, {"quiz_id": 7}, {"kind": None}, {"sealed": ["x"]}):
            self.pending(**wrong)
            self.assertIn("Finish the lesson", self.resume_card(self.generate()[1]), wrong)

    def test_a_fault_in_quiz_status_is_not_hidden_as_no_quiz(self):
        """C124: any exception at all used to read as "nothing is half-finished"."""
        self.mixed_learner()
        self.pending()
        with mock.patch.object(quizflow, "status", side_effect=AttributeError("a programming error")):
            with self.assertRaises(AttributeError):
                self.generate()
        # A refusal the engine words itself, or a file that cannot be opened, still leaves the page whole.
        for fault in (EttaError("E_PENDING_CORRUPT", "The quiz cannot be read.", "Discard it."), OSError("busy")):
            with mock.patch.object(quizflow, "status", side_effect=fault):
                self.assertIn("Finish the lesson", self.resume_card(self.generate()[1]))

    def test_now_decides_whether_a_quiz_has_expired(self):
        self.mixed_learner()
        self.pending()
        later = NOW + timedelta(hours=C.PENDING_QUIZ_TTL_HOURS)
        self.assertIn("Finish the lesson", self.resume_card(self.generate(now=later)[1]))

    def test_nothing_half_finished(self):
        self.finish_onboarding()
        _, page, text = self.generate()
        self.assertIn("Nothing is half-finished", self.resume_card(page))
        self.assertNotIn("Pick up where you left off", text)


class SubjectMapTest(SmallCase):
    def map_svg(self, page):
        return svg_with_title(page, "map-title")

    def nodes(self, svg):
        """{subject name: (class, visible text)} for each box in the map."""
        found = {}
        for match in re.finditer(r'<g class="(s-[a-z_]+)"><title>(.*?)</title>(.*?)</g>', svg):
            words = visible("<p>%s</p>" % re.sub(r"<[^>]+>", " ", match.group(3)))
            found[match.group(2).split(":")[0]] = (match.group(1), words)
        return found

    def test_one_box_per_subject_with_status_in_words_and_counts(self):
        self.mixed_learner()
        nodes = self.nodes(self.map_svg(self.generate()[1]))
        self.assertEqual(len(nodes), len(self.cur.domains()))
        self.assertEqual(nodes["Algebra"], ("s-in_progress", "Algebra In progress · 4 of 10"))
        self.assertEqual(nodes["Trigonometry"], ("s-available", "Trigonometry Available · 0 of 3"))
        self.assertEqual(nodes["Pre-Calculus"], ("s-locked", "Pre-Calculus Locked · 0 of 2"))
        self.assertEqual(nodes["Single-Variable Calculus"],
                         ("s-locked", "Single-Variable Calculus Locked · 0 of 2"))

    def test_a_completed_subject(self):
        self.mixed_learner()
        for cid in self.cur.domain_concepts("linear_algebra"):
            self.complete(cid)
        nodes = self.nodes(self.map_svg(self.generate()[1]))
        self.assertEqual(nodes["Linear Algebra"], ("s-completed", "Linear Algebra Completed · 2 of 2"))

    def test_status_is_carried_by_shape_as_well_as_color(self):
        css = dashboard.CSS
        self.assertIn(".map .s-locked .box{stroke:var(--axis);stroke-width:1.5;stroke-dasharray:5 4}", css)
        self.assertIn(".map .s-completed .box{fill:var(--track)", css)
        self.assertIn("stroke-width:2.5", css[css.index(".map .s-completed .box"):])

    def test_the_count_in_a_completed_box_can_be_read(self):
        """Its box is filled, so the gray that is dark enough on the page is not dark enough there."""
        css = dashboard.CSS
        dark = css.index("@media (prefers-color-scheme:dark)")
        ink = re.search(r"\.map \.s-completed text\.meta\{fill:var\((--[a-z0-9]+)\)\}", css)
        for part in (css[css.index(":root{"):dark], css[dark:]):
            colors = dict(re.findall(r"(--[a-z0-9]+):(#[0-9a-f]{6})", part[:part.index("}")]))
            text = colors[ink.group(1) if ink else "--ink2"]
            self.assertGreaterEqual(contrast(text, colors["--track"]), 4.5, text)

    def test_one_arrow_per_direct_step(self):
        # C337: this counted one arrow per listed prerequisite. An arrow that another path
        # already implies (algebra > precalculus, beside algebra > trigonometry > precalculus)
        # is no longer drawn; the sentences under the map still list everything.
        self.mixed_learner()
        svg = self.map_svg(self.generate()[1])
        listed = sum(len(self.cur.domain_prereqs(d["domain"])) for d in self.cur.domains())
        expected = [("algebra", "trigonometry"), ("trigonometry", "precalculus"),
                    ("precalculus", "single_variable_calculus"),
                    ("single_variable_calculus", "multivariable_calculus"),
                    ("single_variable_calculus", "linear_algebra")]
        self.assertGreater(listed, len(expected))
        self.assertEqual(svg.count('class="edge"'), len(expected))
        self.assertEqual(svg.count('class="head"'), len(expected))
        self.assertEqual(sorted(drawn_arrows(dashboard._gather(self.home, self.state, self.cur, TODAY, NOW)["domains"])),
                         sorted(expected))
        self.assertIn("Pre-Calculus: locked, 0 of 2 completed; builds on Algebra and Trigonometry.", svg)
        self.assertIn("Algebra: in progress, 4 of 10 completed (2 placed, not yet checked); "
                      "builds on nothing earlier: a starting point.", svg)

    def test_layout_on_the_small_curriculum(self):
        self.mixed_learner()
        view = dashboard._gather(self.home, self.state, self.cur, TODAY, NOW)
        place, width, height, layer, prereqs = dashboard._map_layout(view["domains"])
        self.assertEqual([layer[d] for d in ("algebra", "trigonometry", "precalculus", "single_variable_calculus",
                                             "multivariable_calculus", "linear_algebra")], [0, 1, 2, 3, 4, 4])
        # C337: algebra > precalculus skipped a layer and was led round the box between; it is
        # implied by algebra > trigonometry > precalculus and no longer drawn. Given the full
        # list, the detour is still found.
        edges = dashboard._map_edges(place, width, layer, prereqs)
        skipping = [e for e in edges if e["lane"] is not None]
        self.assertEqual([(e["from"], e["to"]) for e in skipping], [("algebra", "precalculus")])
        direct = dashboard._direct_steps(prereqs, layer)
        self.assertEqual(direct["precalculus"], ["trigonometry"])
        self.assertEqual([e for e in dashboard._map_edges(place, width, layer, direct) if e["lane"] is not None], [])
        assert_sound_map(self, view["domains"])

    def test_an_arrow_is_dropped_only_when_another_path_says_the_same(self):
        def steps(listed):
            domains = [{"domain": name, "builds_on": builds_on} for name, builds_on in listed]
            _, _, _, layer, prereqs = dashboard._map_layout(domains)
            return dashboard._direct_steps(prereqs, layer)

        # A diamond keeps its four sides and loses the diagonal; a real skip of a layer stays.
        self.assertEqual(steps([("a", []), ("b", ["a"]), ("c", ["a"]), ("d", ["a", "b", "c"])]),
                         {"a": [], "b": ["a"], "c": ["a"], "d": ["b", "c"]})
        self.assertEqual(steps([("a", []), ("b", ["a"]), ("c", ["b"]), ("x", []), ("d", ["c", "x", "a"])]),
                         {"a": [], "b": ["a"], "c": ["b"], "x": [], "d": ["c", "x"]})
        self.assertEqual(steps([("a", []), ("b", ["a"]), ("c", ["b"]), ("d", ["a"])])["d"], ["a"])
        # The order given is kept, and a subject listed twice is drawn once per listing as before.
        self.assertEqual(steps([("a", []), ("b", []), ("c", ["b", "a"])])["c"], ["b", "a"])
        # Subjects that list one another (faulty data) keep an arrow: none is implied by a circle.
        circle = steps([("a", ["b", "c"]), ("b", ["a", "c"]), ("c", ["a", "b"])])
        self.assertTrue(all(circle[name] for name in "abc"), circle)
        self.assertEqual(steps([("a", ["b"]), ("b", ["a"])]), {"a": ["b"], "b": ["a"]})

    def test_table_view_and_builds_on(self):
        self.mixed_learner()
        _, page, text = self.generate()
        subjects = visible(section(page, "Subjects"))
        self.assertIn("Pre-Calculus 🔒 Locked 0 of 2 completed Algebra and Trigonometry", subjects)
        self.assertIn("Algebra • In progress 4 of 10 completed (2 placed, not yet checked) nothing earlier", subjects)
        curriculum = section(page, "Curriculum") if "<h2>Curriculum</h2>" in page else page
        self.assertIn('<span class="builds">Builds on Algebra and Trigonometry</span>', curriculum)
        self.assertIn("| Pre-Calculus | 🔒 Locked | 0 of 2 completed | no quizzes yet | Algebra and Trigonometry |",
                      text)
        # Average mastery of the quizzed concepts (alg_003 0.9, alg_004 0.55, alg_009 0.9); placed ones are not quizzed.
        self.assertIn("| Algebra | • In progress | 4 of 10 completed (2 placed, not yet checked) | 78% | "
                      "nothing earlier: a starting point |", text)

    def test_a_subject_tested_out_of_is_not_called_not_started(self):
        # 1.22: "Completed" stood beside "not started" for a subject whose topics are all placed.
        placement.credit_subject(self.state, self.cur, self.cur.capstone("algebra"), TODAY)
        _, page, text = self.generate()
        line = [line for line in text.splitlines() if line.startswith("| Algebra |")][0]
        self.assertIn("| no quizzes yet |", line)
        self.assertNotIn("not started", text + visible(page))

    def test_long_names_wrap_into_the_box(self):
        self.assertEqual(dashboard._wrap("Thermodynamics and Statistical Mechanics", 21, 2),
                         ["Thermodynamics and", "Statistical Mechanics"])
        self.assertEqual(dashboard._wrap("Algebra", 21, 2), ["Algebra"])
        self.assertEqual(dashboard._wrap("A very long subject name that goes on and on", 21, 2),
                         ["A very long subject", "name that goes on an…"])
        for line in dashboard._wrap("A very long subject name that goes on and on", 21, 2):
            self.assertLessEqual(len(line), 21)
        self.assertEqual(dashboard._wrap("Supercalifragilisticexpialidocious", 21, 2), ["Supercalifragilistic…"])

    def test_a_cycle_in_the_data_does_not_hang(self):
        domains = [{"domain": "a", "builds_on": ["b"]}, {"domain": "b", "builds_on": ["a"]},
                   {"domain": "c", "builds_on": ["c", "zz"]}]
        place, width, height, layer, prereqs = dashboard._map_layout(domains)
        self.assertEqual(set(place), {"a", "b", "c"})
        self.assertEqual(prereqs["c"], [])


def drawn_arrows(domains):
    """[(from, to)] for the arrows the subject map draws."""
    place, width, _, layer, prereqs = dashboard._map_layout(domains)
    edges = dashboard._map_edges(place, width, layer, dashboard._direct_steps(prereqs, layer))
    return [(edge["from"], edge["to"]) for edge in edges]


def assert_sound_map(case, domains):
    """Boxes do not overlap, each subject sits below what it builds on, detours miss every box."""
    place, width, height, layer, prereqs = dashboard._map_layout(domains)
    boxes = {name: (x, y, x + dashboard.MAP_NODE_W, y + dashboard.MAP_NODE_H) for name, (x, y) in place.items()}
    for name, (x0, y0, x1, y1) in boxes.items():
        case.assertGreaterEqual(x0, 0, name)
        case.assertLessEqual(x1, width, name)
        case.assertLessEqual(y1, height, name)
        for other, (a0, b0, a1, b1) in boxes.items():
            if other != name:
                case.assertTrue(x1 <= a0 or a1 <= x0 or y1 <= b0 or b1 <= y0, (name, other))
        for parent in prereqs[name]:
            case.assertLess(boxes[parent][3], y0, (parent, name))
    for edge in dashboard._map_edges(place, width, layer, prereqs):
        span = layer[edge["to"]] - layer[edge["from"]]
        case.assertGreaterEqual(span, 1, edge)
        if span == 1:
            case.assertIsNone(edge["lane"], edge)
            continue
        case.assertIsNotNone(edge["lane"], edge)
        for name, number in layer.items():
            if layer[edge["from"]] < number < layer[edge["to"]]:
                x0, _, x1, _ = boxes[name]
                case.assertTrue(edge["lane"] < x0 or edge["lane"] > x1, (edge, name))


class ProgressSeriesTest(SmallCase):
    """History written by real commits on past days; the last week is read from the state."""

    created = NOW - timedelta(days=21)        # Sunday, November 29: the week of Monday, November 23

    def commit_on(self, offset, **rows):
        for cid, fields in rows.items():
            self.update_row(cid, **fields)
        store.commit(self.home, self.state, "test_setup", {}, NOW + timedelta(days=offset))

    def three_weeks(self):
        self.finish_onboarding()
        self.commit_on(-18, alg_003=dict(attempts=1, mastery=0.9), alg_004=dict(attempts=1, mastery=0.6))
        self.commit_on(-11, alg_004=dict(attempts=2, mastery=0.85), trig_001=dict(attempts=1, mastery=0.5))
        self.update_row("alg_007", attempts=1, mastery=0.95)   # today, not yet saved

    def series(self, weeks=dashboard.PROGRESS_WEEKS):
        return dashboard.progress_series(self.home, self.state, self.cur, TODAY, weeks)

    def test_weekly_series_from_the_history(self):
        self.three_weeks()
        out = self.series()
        self.assertEqual(out["weeks"], ["2026-11-23", "2026-11-30", "2026-12-07", "2026-12-14"])
        self.assertEqual(out["completed"], [0, 1, 2, 3])
        self.assertEqual([None if m is None else round(m, 4) for m in out["mastery"]],
                         [None, 0.75, 0.75, 0.8])
        algebra, trig = out["domains"]["algebra"], out["domains"]["trigonometry"]
        self.assertEqual(algebra["completed"], [0, 1, 2, 3])
        self.assertEqual([None if m is None else round(m, 4) for m in algebra["mastery"]],
                         [None, 0.75, 0.875, 0.9])
        self.assertEqual(trig["completed"], [0, 0, 0, 0])
        self.assertEqual(trig["mastery"], [None, None, 0.5, 0.5])
        self.assertEqual(set(out["domains"]), {d["domain"] for d in self.cur.domains()})

    def test_placed_concepts_count_once_checked(self):
        self.finish_onboarding()
        self.place("alg_001")
        self.commit_on(-18)
        self.update_row("alg_001", attempts=1, mastery=0.9)
        self.assertEqual(self.series()["completed"], [0, 0, 0, 1])

    def test_a_week_without_study_carries_the_last_value(self):
        self.finish_onboarding()
        self.commit_on(-18, alg_003=dict(attempts=1, mastery=0.9))
        self.assertEqual(self.series()["completed"], [0, 1, 1, 1])

    def test_the_series_is_bounded(self):
        self.three_weeks()
        out = self.series(2)
        self.assertEqual(out["weeks"], ["2026-12-07", "2026-12-14"])
        self.assertEqual(out["completed"], [2, 3])
        self.assertEqual(len(out["domains"]["algebra"]["completed"]), 2)

    def test_a_home_with_no_history_has_this_week_only(self):
        self.update_row("alg_003", attempts=1, mastery=0.9)
        for name in os.listdir(self.path("history")):
            for root, _, files in os.walk(self.path("history", name)):
                for file_name in files:
                    os.remove(os.path.join(root, file_name))
        out = self.series()
        self.assertEqual((out["weeks"], out["completed"]), (["2026-12-14"], [1]))

    def test_unknown_ids_removed_rows_and_damaged_lines(self):
        self.finish_onboarding()
        self.state["concepts"]["zz_999"] = {"attempts": 3, "mastery": 1.0}
        self.commit_on(-18, alg_003=dict(attempts=1, mastery=0.9), alg_005=dict(attempts=1, mastery=0.95))
        del self.state["concepts"]["alg_005"]
        self.commit_on(-11)
        month = sorted(os.listdir(self.path("history")))[-1]
        newest = sorted(os.listdir(self.path("history", month)))[-1]
        with open(self.path("history", month, newest), "a", encoding="utf-8") as handle:
            handle.write('{"seq": 99, "date": "2026-12-1')
        self.assertEqual(self.series()["completed"], [0, 2, 1, 1])

    def test_a_history_file_in_the_archive_folder_is_not_read(self):
        """C165: until 1.15 the import of a one-file JSON export left a summary of the history
        it brought in archive/history.jsonl, and the series began with it. Nothing writes that
        file now, and one found in a folder adds nothing: the series is the folder's own."""
        self.three_weeks()
        own = self.series()
        os.makedirs(self.path("archive"))
        with open(self.path("archive", "history.jsonl"), "w", encoding="utf-8") as handle:
            for event in (
                    {"seq": 1, "date": "2026-10-20", "type": "quiz_record", "compact": True,
                     "patch": {"concepts": {"alg_005": {"attempts": 1, "mastery": 0.95}}}},
                    {"seq": 2, "date": "2026-11-02", "type": "history_summary", "compact": True, "full": True,
                     "patch": {"concepts": {"alg_001": {"attempts": 1, "mastery": 0.9},
                                            "alg_002": {"attempts": 2, "mastery": 0.82}}}}):
                handle.write(json.dumps(event) + "\n")
        out = self.series()
        self.assertEqual(out["weeks"], ["2026-11-23", "2026-11-30", "2026-12-07", "2026-12-14"])
        self.assertEqual(out, own)

    def test_an_event_marked_full_carries_every_row(self):
        """An event that carries every row (the import of an export whose history could not
        rebuild its state writes one) gives the rows that the history before it lacks."""
        self.finish_onboarding()
        self.commit_on(-18, alg_003=dict(attempts=1, mastery=0.9), alg_005=dict(attempts=1, mastery=0.95))
        os.remove(self.path("history", "2026-12", "%s.jsonl" % day(-18)))     # a hole in the history
        self.state["_history_behind"] = True      # as transfer._commit_zip_import asks for a whole-state event
        self.commit_on(-11, alg_004=dict(attempts=1, mastery=0.85))
        self.assertIs(self.events()[-1].get("full"), True)
        self.assertEqual(self.series()["completed"], [0, 0, 3, 3])

    def test_an_event_dated_after_today_counts_in_this_week(self):
        self.finish_onboarding()
        self.commit_on(5, alg_003=dict(attempts=1, mastery=0.9))   # the clock moved back since
        self.update_row("alg_003", attempts=0, mastery=0.0)
        out = self.series()
        self.assertEqual(out["weeks"][-1], "2026-12-14")
        self.assertEqual(out["completed"][-1], 0)                     # this week is the state

    def test_chart_table_and_markdown(self):
        self.three_weeks()
        _, page, text = self.generate()
        svg = svg_with_title(page, "pt-title")
        self.assertIn("Concepts completed, week by week", svg)
        self.assertEqual(svg.count('class="hit"'), 4)
        self.assertIn("Week of Dec 14, 2026: 3 concepts completed, average mastery 80%", svg)
        self.assertIn("From 0 concepts in the week of Nov 23, 2026 to 3 concepts in the week of Dec 14, 2026.", svg)
        progress = section(page, "Progress over time")
        self.assertEqual(progress.count("<tr>"), 1 + 4 + 1 + len(self.cur.domains()))
        seen = visible(progress)
        self.assertIn("Nov 30, 2026 1 75%", seen)
        self.assertIn("Algebra 3 (+3 since Nov 23)", seen)
        self.assertIn("Pre-Calculus 0 no quizzes yet", seen)
        self.assertEqual(progress.count('class="spark"'), 2)          # algebra and trigonometry were started
        self.assertIn("Algebra, average mastery: 75% in the week of Nov 30, 2026, 90% now", progress)
        self.assertIn("## Progress over time", text)
        self.assertIn("| Dec 7, 2026 | 2 | 75% |", text)
        self.assertIn("| Dec 14, 2026 | 3 | 80% |", text)

    def test_progress_summary_weekly(self):
        self.three_weeks()
        weekly = dashboard.progress_summary(self.state, self.cur, TODAY, home=self.home)["weekly"]
        self.assertEqual(weekly, [{"week_of": "2026-11-23", "completed": 0, "average_mastery": None},
                                  {"week_of": "2026-11-30", "completed": 1, "average_mastery": 0.75},
                                  {"week_of": "2026-12-07", "completed": 2, "average_mastery": 0.75},
                                  {"week_of": "2026-12-14", "completed": 3, "average_mastery": 0.8}])
        self.assertNotIn("weekly", dashboard.progress_summary(self.state, self.cur, TODAY))

    def test_nice_ticks(self):
        self.assertEqual(dashboard._nice_ticks(0), [0, 1])
        self.assertEqual(dashboard._nice_ticks(3), [0, 1, 2, 3])
        self.assertEqual(dashboard._nice_ticks(36), [0, 10, 20, 30, 40])
        self.assertEqual(dashboard._nice_ticks(461), [0, 200, 400, 600])
        for top in range(0, 1000, 7):
            ticks = dashboard._nice_ticks(top)
            self.assertGreaterEqual(ticks[-1], top)
            self.assertLessEqual(len(ticks), dashboard.TREND_TICKS + 3)


class BadgesAndXpTest(SmallCase):
    def test_earned_with_date_and_locked_with_requirement(self):
        self.mixed_learner()
        listed = gamify.badges(self.state)
        first, second = listed[0], listed[1]
        self.state["badges"] = {first["id"]: day(-3), second["id"]: day(-1)}
        _, page, text = self.generate()
        badges = visible(section(page, "Badges"))
        self.assertIn("2 of %d earned." % len(listed), badges)
        self.assertIn("%s · earned %s" % (second["name"], dashboard._long_date(TODAY - timedelta(days=1))), badges)
        self.assertLess(badges.index(second["name"]), badges.index(first["name"]))   # newest first
        third = listed[2]
        self.assertIn("%s Locked: %s" % (third["name"], third["requirement"]), badges)
        for badge in listed[2:]:
            self.assertIn(badge["requirement"], badges)
        self.assertIn("## Badges", text)
        self.assertIn("- ★ %s (earned %s)" % (second["name"], dashboard._long_date(TODAY - timedelta(days=1))), text)
        self.assertIn("- 🔒 %s: %s" % (third["name"], third["requirement"]), text)

    # C124: the next two tests used to pin a tolerance for a gamify with no badge list, or one
    # with other field names ("title", "earned_on", "description"). gamify ships in the same
    # folder, so neither can happen, and the tolerance turned any fault in the badge list into
    # a page without its Badges section. They now pin that a fault shows and what is read.

    def test_a_fault_in_the_badge_list_is_not_hidden_as_no_badges(self):
        self.mixed_learner()
        with mock.patch.object(gamify, "badges", side_effect=TypeError("a programming error")):
            with self.assertRaises(TypeError):
                self.generate()
        with mock.patch.object(gamify, "badges", None):
            with self.assertRaises(TypeError):
                self.generate()
        _, page, text = self.generate()
        self.assertIn("<h2>Badges</h2>", page)
        self.assertIn("## Badges", text)

    def test_badge_entries_are_read_as_gamify_gives_them(self):
        self.mixed_learner()
        self.assertEqual([(b["name"], b["earned"], b["requirement"]) for b in dashboard._badges(self.state)],
                         [(b["name"], b["earned"], b["requirement"]) for b in gamify.badges(self.state)])
        # What the state holds for a badge may be damaged: a date that cannot be read is not shown
        # as one, and "earned" with no date is still earned.
        entries = [{"id": "a", "name": "A", "earned": "2026-12-01", "requirement": "r"},
                   {"id": "b", "name": "B", "earned": None, "requirement": "do b", "progress": "1 of 3"},
                   {"id": "c", "name": "C", "earned": True, "requirement": "do c"},
                   {"id": "d", "name": "D", "earned": "not a date", "requirement": "do d"}]
        with mock.patch.object(gamify, "badges", return_value=entries):
            shown = dashboard._badges({})
        self.assertEqual(shown, [{"name": "A", "earned": "2026-12-01", "requirement": "r"},
                                 {"name": "B", "earned": None, "requirement": "do b"},
                                 {"name": "C", "earned": "", "requirement": "do c"},
                                 {"name": "D", "earned": None, "requirement": "do d"}])
        # Only the names gamify uses are read.
        with mock.patch.object(gamify, "badges", return_value=[{"title": "B", "earned_on": "2026-12-02"}]):
            with self.assertRaises(KeyError):
                dashboard._badges({})

    def test_xp_today_against_the_seven_day_average(self):
        self.mixed_learner()
        summary = dict(gamify.summary(self.state, TODAY), xp_today=45, xp_7day_average=30)
        with mock.patch.object(gamify, "summary", return_value=summary):
            _, page, text = self.generate()
        self.assertIn("XP today 45 above your 7-day average of 30 a day", visible(page))
        self.assertIn("- XP today: 45 (above your 7-day average of 30 a day)", text)
        self.assertEqual(dashboard._xp_comparison(10, 30), "below your 7-day average of 30 a day")
        self.assertEqual(dashboard._xp_comparison(30, 30.0), "level with your 7-day average of 30 a day")
        self.assertEqual(dashboard._xp_comparison(5, 12.25), "below your 7-day average of 12.3 a day")

    def test_a_part_1_summary_shows_no_xp_tile_and_no_break(self):
        self.mixed_learner()
        summary = {key: value for key, value in gamify.summary(self.state, TODAY).items()
                   if key not in ("xp_today", "xp_7day_average", "break_suggested")}
        with mock.patch.object(gamify, "summary", return_value=summary):
            _, page, text = self.generate()
        self.assertNotIn("XP today", page)
        self.assertNotIn("XP today", text)
        self.assertNotIn("break", visible(page))

    def test_a_break_is_suggested(self):
        self.mixed_learner()
        summary = dict(gamify.summary(self.state, TODAY), break_suggested=True)
        with mock.patch.object(gamify, "summary", return_value=summary):
            _, page, text = self.generate()
        self.assertIn("a good moment for a break", visible(page))
        self.assertIn("a good moment for a break", text)


class MarkdownTest(SmallCase):
    def test_sections(self):
        self.mixed_learner()
        text = self.generate()[2]
        headings = [line for line in text.splitlines() if line.startswith("#")]
        self.assertEqual(headings, [
            "# Etta progress - Ada", "## At a glance", "## Today's plan", "## Path to Pre-Calculus",
            "## Subjects", "## In progress or due for review", "## Reviews coming up (14 days)",
            "## Patterns to watch", "## Badges", "## Projects"])
        self.assertIn("- Level 2 (Eager Learner), 1,130 XP", text)
        self.assertIn("- Day streak: 5 (longest 9)", text)
        self.assertIn("- Concepts: 4 completed (2 of them placed, not yet checked), 2 in progress, "
                      "1 available, 13 locked, of 20", text)
        self.assertIn("- • In progress, 55%%: %s (Algebra)" % self.title("alg_004"), text)
        self.assertIn("- • In progress: %s (Algebra)" % self.title("alg_007"), text)
        self.assertIn("- ✓ Completed, 90%%, review due: %s [Bridge] (Algebra)" % self.title("alg_009"), text)
        self.assertIn("- sign error - seen once", text)
        self.assertEqual(len([line for line in text.splitlines() if line.startswith("| ")]),
                         1 + len(self.cur.domains()))

    def test_table_cells_cannot_be_broken_by_text(self):
        self.assertEqual(dashboard._m("a | b\nc  <i>"), "a \\| b c &lt;i&gt;")

    def test_a_formula_in_a_note_is_not_read_as_markdown(self):
        """C340: 'wrote 2*x*y as 2*x+y' lost its asterisks and gained italics in a Markdown viewer."""
        self.assertEqual(dashboard._m("wrote 2*x*y as 2*x+y when asked for [a,b]"),
                         "wrote 2\\*x\\*y as 2\\*x+y when asked for \\[a,b]")
        self.assertEqual(dashboard._m("use `x` \\ y"), "use \\`x\\` \\\\ y")
        # Underscores inside words are not emphasis, and ids and subscripts stay readable.
        self.assertEqual(dashboard._m("alg_003 and v_0"), "alg_003 and v_0")
        self.mixed_learner()
        row = self.state["concepts"]["alg_004"]
        row["mistakes"] = [{"pattern": "drops_a_factor", "count": 2, "last": day(-1),
                            "note": "wrote 2*x*y as 2*x+y when asked for [a,b]"}]
        text = self.generate()[2]
        self.assertIn("wrote 2\\*x\\*y as 2\\*x+y when asked for \\[a,b]", text)
        # The HTML page shows the note as written.
        self.assertIn("wrote 2*x*y as 2*x+y when asked for [a,b]", self.generate()[1])


# =============================================================================
# Numbers for chat
# =============================================================================

class SummaryTest(SmallCase):
    def summary(self):
        return dashboard.progress_summary(self.state, self.cur, TODAY)

    def test_shape_and_counts(self):
        self.mixed_learner()
        out = self.summary()
        self.assertEqual(set(out), {"date", "counts", "domains", "target", "gamification", "forecast",
                                    "patterns_to_watch", "patterns_more", "mistakes_total"})
        self.assertEqual((out["patterns_more"], out["mistakes_total"]), (0, 2))
        self.assertEqual(out["date"], day(0))
        self.assertEqual(out["counts"], session.counts(self.state, self.cur, TODAY))
        self.assertEqual(out["counts"]["completed"], 4)
        self.assertEqual(len(out["domains"]), len(self.cur.domains()))
        self.assertEqual(out["domains"][0], {"domain": "algebra", "display_name": "Algebra",
                                             "completed": 4, "placed": 2, "total": 10})
        self.assertEqual(sum(d["total"] for d in out["domains"]), len(self.cur.ids()))
        self.assertEqual(sum(d["completed"] for d in out["domains"]), out["counts"]["completed"])
        self.assertEqual(sum(d["placed"] for d in out["domains"]), out["counts"]["unverified"])
        self.assertEqual(out["gamification"]["xp"], 1130)
        self.assertEqual(out["gamification"]["minutes_today"], 18)
        self.assertEqual(len(out["forecast"]), 7)
        self.assertEqual(out["forecast"], session.forecast(self.state, self.cur, TODAY, 7))
        self.assertEqual((out["forecast"][0]["due"], out["forecast"][3]["due"]), (1, 1))

    def test_target_counts_the_path_not_just_the_domain(self):
        self.mixed_learner()
        self.state["settings"]["route"] = "direct"
        target = self.summary()["target"]
        path = self.cur.closure("precalculus")
        self.assertEqual((target["domain"], target["display_name"]), ("precalculus", "Pre-Calculus"))
        self.assertEqual(target["total"], len(path))
        done = ("alg_001", "alg_002")
        self.assertTrue(all(cid in path for cid in done))
        self.assertEqual((target["completed"], target["held"]), (2, 2))
        earlier = len(path) - len(self.cur.domain_concepts("precalculus"))
        self.assertEqual(target["description"], "Pre-Calculus and the %d earlier concepts it builds on" % earlier)

    def test_on_the_full_route_the_path_is_every_subject_up_to_the_target(self):
        self.mixed_learner()
        self.state["settings"]["route"] = "full"
        target = self.summary()["target"]
        rank = self.cur.domain_rank("precalculus")
        path = set(cid for cid in self.cur.ids() if self.cur.domain_rank(self.cur.domain(cid)) <= rank)
        path |= set(self.cur.closure("precalculus"))
        self.assertEqual(target["total"], len(path))
        self.assertEqual(target["description"], "every subject up to and including Pre-Calculus")
        self.assertEqual(target["completed"], 4)      # alg_003 and alg_009 are on this path too

    def test_the_path_is_described_on_the_page(self):
        self.mixed_learner()
        self.state["settings"]["route"] = "direct"
        _, page, text = self.generate()
        description = self.summary()["target"]["description"]
        self.assertIn("The path: %s." % description, visible(page))
        self.assertIn("The path: %s." % description, text)

    def test_held_drops_when_a_review_is_long_overdue(self):
        self.mixed_learner()
        self.state["settings"]["route"] = "direct"        # the path is what linear algebra builds on
        self.learner_target("linear_algebra")
        self.complete("alg_004", due=-2)
        self.assertEqual(self.summary()["target"]["held"], 3)
        self.update_row("alg_004", due=day(-30))
        late = self.summary()["target"]
        self.assertEqual((late["completed"], late["held"]), (3, 2))

    def learner_target(self, domain):
        self.state["learner"]["target"] = domain

    def test_no_target_or_an_unknown_one_means_the_whole_curriculum(self):
        self.mixed_learner()
        for target in (None, "astrophysics", "not_a_domain", 7):
            self.learner_target(target)
            out = self.summary()["target"]
            self.assertIsNone(out["domain"], target)
            self.assertEqual((out["completed"], out["total"]), (4, len(self.cur.ids())))

    def test_patterns_are_ranked_by_frequency(self):
        def mistakes(*patterns):
            return [{"date": day(-n), "q": "q", "a": "a", "correct": "c", "pattern": p, "note": None}
                    for n, p in enumerate(patterns)]
        # The n-th mistake of each concept is dated n days ago.
        self.update_row("alg_003", mistakes=mistakes("rare one", "sign_error", "Sign Error", "units"))
        self.update_row("alg_002", mistakes=mistakes("p3", "sign error", "units", "p4", "p5"))
        self.update_row("alg_001", mistakes=mistakes(None, "sign_error", "", "p3"))
        self.state["concepts"]["not_a_concept"] = {"mistakes": mistakes("sign_error")}
        out = self.summary()["patterns_to_watch"]
        # Most frequent first (spelling variants of one label count together), then most recently seen.
        self.assertEqual([(p["pattern"], p["count"], p["last_seen"]) for p in out],
                         [("sign error", 4, day(-1)), ("p3", 2, day(0)), ("units", 2, day(-2)),
                          ("rare one", 1, day(0)), ("p4", 1, day(-3)), ("p5", 1, day(-4))])
        # The concepts are named in curriculum order.
        self.assertEqual(out[0]["concepts"], [self.title(cid) for cid in ("alg_001", "alg_002", "alg_003")])

    def test_a_pattern_the_learner_left_behind_is_not_one_to_watch(self):
        # C352: "Patterns to watch" ranked by lifetime count, with no look at what followed.
        # Two passed quizzes on the concept after the mistake was last seen settle it.
        def mistakes(*patterns):
            return [{"date": day(-9), "q": "q", "a": "a", "correct": "c", "pattern": p, "note": None, "count": 2}
                    for p in patterns]
        passes = [{"date": day(-n), "kind": "review", "percent": 100, "passed": True} for n in (1, 4)]
        self.update_row("alg_003", mistakes=mistakes("sign error", "units"), recent=passes)
        self.update_row("alg_002", mistakes=mistakes("sign error"), recent=passes[:1])
        out = self.summary()
        self.assertEqual([(p["pattern"], p["count"]) for p in out["patterns_to_watch"]], [("sign error", 2)],
                         "still live on alg_002, which has one pass since")
        self.assertEqual(out["patterns_to_watch"][0]["concepts"], [self.title("alg_002")])
        self.assertEqual(out["mistakes_total"], 6, "every recorded mistake is still counted")
        self.update_row("alg_002", recent=passes)
        self.assertEqual(self.summary()["patterns_to_watch"], [])

    def test_eight_patterns_are_shown_with_their_newest_note_and_the_rest_are_counted(self):
        labels = ["pattern %d" % n for n in range(10)]
        self.update_row("alg_003", mistakes=[
            {"date": day(-n), "q": "q", "a": "a", "correct": "c", "pattern": label,
             "note": "what went wrong in %s" % label, "count": 2 if n == 0 else 1}
            for n, label in enumerate(labels)])
        self.update_row("alg_002", mistakes=[{"date": day(-20), "q": "q", "a": "a", "correct": "c",
                                              "pattern": "pattern 1", "note": "an older note"}])
        out = self.summary()
        shown = out["patterns_to_watch"]
        self.assertEqual(len(shown), dashboard.PATTERNS_SHOWN)
        self.assertEqual(dashboard.PATTERNS_SHOWN, 8)
        self.assertTrue(all(entry["note"] for entry in shown))
        by_label = {entry["pattern"]: entry for entry in shown}
        self.assertEqual(by_label["pattern 1"]["note"], "what went wrong in pattern 1")    # the newest one
        self.assertEqual(out["patterns_more"], 2)
        self.assertEqual(out["mistakes_total"], 12)      # ten, one of them twice, and one more elsewhere
        _, page, text = self.generate()
        self.assertIn("... and 2 more (see dashboard.html)", text)
        self.assertIn(": what went wrong in pattern 0", text)
        self.assertIn("12 mistakes recorded in all.", visible(page))
        self.assertIn("and 2 more", visible(page))

    def test_no_mistakes_no_patterns(self):
        self.assertEqual(self.summary()["patterns_to_watch"], [])


class MasteryWordsTest(unittest.TestCase):
    def test_mastery_percent(self):
        cases = [(0.0, 0), (0.55, 55), (0.9, 90), (0.925, 93), (0.8, 80), (1.0, 100), (0.0049, 0),
                 (0.79, 79), (0.7996, 79), (0.79994, 79), (1.5, 100), (-0.2, 0),
                 (0.79995, 80), (0.799996, 80),     # at the gate once rounded (mastery.at_gate)
                 (None, 0), ("0.9", 0), (True, 0), (float("nan"), 0)]
        for value, shown in cases:
            self.assertEqual(dashboard.mastery_percent(value), shown, value)

    def test_mastery_percent_is_the_percentage_the_quiz_result_shows(self):
        """C369: 0.575 (six of ten right on a first quiz) was 58% in the quiz result and 57% here,
        because this module rounded with a rule of its own that lacked the float correction."""
        for value, shown in ((0.575, 58), (0.145, 15), (0.285, 29), (0.565, 57)):
            self.assertEqual(dashboard.mastery_percent(value), shown, value)
        for step in range(10 ** C.MASTERY_DECIMALS + 1):
            value = step / float(10 ** C.MASTERY_DECIMALS)
            self.assertEqual(dashboard.mastery_percent(value),
                             mastery_calc.percent_shown(value, mastery_calc.at_gate(value)), value)

    def test_concept_label(self):
        info = {"status": "completed", "unverified": False, "review_due": False}
        self.assertEqual(dashboard.concept_label(info, {"attempts": 2, "mastery": 0.86}), ("✓", "Completed · 86%"))
        self.assertEqual(dashboard.concept_label(dict(info, unverified=True), {"attempts": 0, "mastery": 0.85}),
                         ("✓", "Placed (unverified)"))
        self.assertEqual(dashboard.concept_label({"status": "in_progress"}, {"lesson_started": day(0)}),
                         ("•", "In progress"))
        self.assertEqual(dashboard.concept_label({"status": "locked"}), ("🔒", "Locked"))


class ProjectionTest(DashboardMixin, SmallHomeCase):
    """Whole curriculum as the path; home created 99 days before TODAY unless a test says otherwise."""

    learner = {"name": "Ada", "goal": "physics", "target": None}
    created = datetime(2026, 9, 12, 12, 0, 0, tzinfo=timezone.utc)

    def target(self):
        return dashboard.progress_summary(self.state, self.cur, TODAY)["target"]

    def path_ids(self, n):
        return self.cur.ids()[:n]

    def test_under_fourteen_days_of_history_there_is_no_date(self):
        self.state["created_at"] = clock.iso(NOW - timedelta(days=13))
        for cid in self.path_ids(3):
            self.complete(cid, on=-2)
        target = self.target()
        self.assertIsNone(target["projected_finish"])
        self.assertIn("Not enough data yet", target["projection_note"])
        self.assertIn("A projected finish date appears after 14 days of study history, once a concept "
                      "has been completed by quiz in the last 84 days.", target["projection_note"])
        self.state["created_at"] = clock.iso(NOW - timedelta(days=14))
        self.assertIsNotNone(self.target()["projected_finish"])

    def test_projection_from_the_last_84_days(self):
        ids = self.path_ids(12)
        for cid in ids[:7]:
            self.complete(cid, on=-10)        # started and completed inside the window
        for cid in ids[7:10]:
            self.complete(cid, on=-90)        # completed, but before the window
        self.place(ids[10])                    # placed: counts as completed, not as pace,
        self.update_row(ids[10], lesson_started=day(-2))   # even with a lesson begun since
        self.update_row(ids[11], attempts=2, mastery=0.5, lesson_started=day(-3))   # not completed
        target = self.target()
        remaining = len(self.cur.ids()) - 11
        expected = TODAY + timedelta(days=math.ceil(remaining * 84 / 7))
        self.assertEqual(target["completed"], 11)
        self.assertEqual(target["projected_finish"], expected.isoformat())
        self.assertIn("7 concepts completed in the last 84 days", target["projection_note"])
        self.assertIn(dashboard._long_date(expected), target["projection_note"])
        self.assertIn("rough estimate", target["projection_note"])

    def test_window_edges(self):
        ids = self.path_ids(3)
        self.complete(ids[0], on=-83)          # day 84 of the window, counted
        self.complete(ids[1], on=-84)          # one day too old
        self.complete(ids[2], on=0)            # today
        self.assertIn("2 concepts completed in the last 84 days", self.target()["projection_note"])

    def test_a_shorter_history_uses_a_shorter_window(self):
        self.state["created_at"] = clock.iso(NOW - timedelta(days=17))
        for cid in self.path_ids(5):
            self.complete(cid, on=-5)
        target = self.target()
        remaining = len(self.cur.ids()) - 5
        # Rounded up, never down.
        days = math.ceil(remaining * 17 / 5.0)
        self.assertEqual(target["projected_finish"], (TODAY + timedelta(days=days)).isoformat())
        self.assertIn("in the last 17 days", target["projection_note"])

    def test_a_month_of_reviews_does_not_move_the_finish_by_years(self):
        # Going by 28 days, a learner who completes a topic a week was told four times as long in a month
        # when reviews left room for one new topic.
        ids = self.path_ids(12)
        for week, cid in enumerate(ids):
            self.complete(cid, on=-7 * week, completed_on=day(-7 * week))
        usual = self.target()["projected_finish"]
        for cid in ids[1:4]:                    # the same twelve topics, one of them in the last four weeks
            self.update_row(cid, completed_on=day(-50))
        self.assertEqual(self.target()["projected_finish"], usual)

    def test_concepts_off_the_path_do_not_count_as_pace(self):
        self.state["settings"]["route"] = "direct"
        self.state["learner"]["target"] = "trigonometry"
        off_path = [cid for cid in self.cur.ids() if cid not in self.cur.closure("trigonometry")][:4]
        for cid in off_path:
            self.complete(cid, on=-3)
        target = self.target()
        self.assertEqual(target["completed"], 0)
        self.assertIsNone(target["projected_finish"])
        self.assertIn("No concepts completed in the last 84 days", target["projection_note"])

    def test_a_concept_without_a_known_start_is_not_counted(self):
        """Imported or tested-out rows reviewed many times carry no first-worked date."""
        ids = self.path_ids(3)
        self.complete(ids[0], on=-3, lesson_started=None, lesson_done=None, attempts=4)
        self.complete(ids[1], on=-3, lesson_started=None, lesson_done=None, attempts=1)   # one quiz: dated by it
        self.complete(ids[2], on=-3, lesson_started=day(-90))                             # begun long ago
        self.assertIn("1 concept completed in the last 84 days", self.target()["projection_note"])

    def test_the_completion_date_counts_when_the_quiz_flow_recorded_one(self):
        ids = self.path_ids(3)
        self.complete(ids[0], on=-3, lesson_started=day(-90), completed_on=day(-3))    # begun long ago, finished now
        self.complete(ids[1], on=-3, attempts=4, lesson_started=None, completed_on=day(-5))
        self.complete(ids[2], on=-3, completed_on=day(-90))                            # finished long ago
        self.assertIn("2 concepts completed in the last 84 days", self.target()["projection_note"])

    def test_a_check_that_confirms_a_placed_topic_is_not_progress(self):
        # A placed topic is off the remaining count from the start. Counting its check as a topic
        # completed told a learner who tested out of algebra 2029 where their lessons gave 2034.
        ids = self.path_ids(9)
        for cid in ids[:4]:
            self.complete(cid, on=-3, seeded=True, checked_on=day(-3), completed_on=day(-3),
                          lesson_started=None, lesson_done=None)
        self.assertIsNone(self.target()["projected_finish"])
        self.assertIn("No concepts completed in the last 84 days", self.target()["projection_note"])
        self.complete(ids[4], on=-3, completed_on=day(-3))              # a lesson and its quiz
        self.assertIn("1 concept completed in the last 84 days", self.target()["projection_note"])
        # its check was failed: it left the completed ones, was taught, and came back
        self.complete(ids[5], on=-3, seeded=True, checked_on=day(-6), completed_on=day(-3), attempts=2,
                      lesson_started=None, lesson_done=None)
        self.assertIn("2 concepts completed in the last 84 days", self.target()["projection_note"])
        # the same on the day of the failed check, which is when the tutor is told to teach it
        self.complete(ids[7], on=-3, seeded=True, checked_on=day(-3), completed_on=day(-3), attempts=2,
                      lesson_started=day(-3), lesson_done=day(-3))
        self.assertIn("3 concepts completed in the last 84 days", self.target()["projection_note"])
        # a record from before `checked_on` is read from `recent`
        self.complete(ids[6], on=-3, seeded=True, completed_on=day(-3), lesson_started=None, lesson_done=None,
                      recent=[{"date": day(-3), "kind": "check", "percent": 100}])
        self.assertIn("3 concepts completed in the last 84 days", self.target()["projection_note"])

    def test_finished_path(self):
        for cid in self.cur.ids():
            self.place(cid)
        target = self.target()
        self.assertEqual((target["completed"], target["total"]), (len(self.cur.ids()), len(self.cur.ids())))
        self.assertIsNone(target["projected_finish"])
        self.assertEqual(target["projection_note"], "Every concept on this path is completed.")

    def test_the_history_length_is_counted_in_the_learners_local_days(self):
        self.state["settings"]["utc_offset_minutes"] = 600
        # 20:00 UTC on Dec 6 is already Dec 7 for this learner: 13 local days before Dec 20.
        self.state["created_at"] = "2026-12-06T20:00:00Z"
        self.complete(self.path_ids(1)[0], on=-2)
        self.assertIn("Not enough data yet", self.target()["projection_note"])


# =============================================================================
# On the shipped curriculum: properties only
# =============================================================================

class ShippedCurriculumTest(DashboardMixin, HomeCase):
    created = NOW - timedelta(weeks=90)

    def everything_touched(self):
        """Every concept quizzed and due today, every project submitted many times, every badge
        earned, a year and a half of weekly history: the largest page the curriculum can produce."""
        self.finish_onboarding()
        mistakes = [{"date": day(-n), "q": "q" * 300, "a": "a" * 160, "correct": "c" * 160,
                     "pattern": "pattern %d %s" % (n, "p" * 100), "note": "n" * 200} for n in range(5)]
        for cid in self.cur.ids():
            self.update_row(cid, attempts=7, mastery=0.87, window=[1, 3] * 10, due=day(0), interval=30,
                            streak=4, last_correct=day(-30), last_attempt=day(-30),
                            lesson_started=day(-40), lesson_done=day(-39), mistakes=mistakes, awards="lqm")
        for pid in self.cur.projects():
            self.state["projects"][pid] = {
                "status": "submitted", "score": 55, "date": day(-1), "attempts": 30,
                "submissions": [{"date": day(-n), "score": 55, "status": "revise", "headline": "h" * 200}
                                for n in range(C.SUBMISSIONS_KEPT + 5)]}
        self.state["badges"] = {badge["id"]: day(-n) for n, badge in enumerate(gamify.badges({}))}
        self.state["learner"]["name"] = "N" * 200
        self.state["learner"]["goal"] = "G" * 300
        self.state["xp"]["total"] = 123456

    def long_history(self, weeks):
        """One saved change a week for `weeks` weeks, ending today."""
        ids = self.cur.ids()
        for n in range(weeks):
            when = NOW - timedelta(days=7 * (weeks - 1 - n))
            self.update_row(ids[n % len(ids)], attempts=1, mastery=0.9)
            store.commit(self.home, self.state, "test_setup", {}, when)

    def test_every_concept_and_subject_is_on_the_page(self):
        page = self.generate()[1]
        self.assertEqual(page.count('<ul class="concepts">'),
                         sum(len(d["modules"]) for d in self.cur.domains()))
        self.assertEqual(section(page, "Curriculum").count('<li><span class="mark'), len(self.cur.ids()))
        svg = svg_with_title(page, "map-title")
        self.assertEqual(svg.count("<g class=\"s-"), len(self.cur.domains()))
        # C337: this counted one arrow per listed prerequisite (58). Only the direct steps are
        # drawn; test_the_subject_map_draws_the_direct_steps_only says which.
        self.assertEqual(svg.count('class="edge"'), 12)
        for entry in self.cur.domains():
            self.assertIn(dashboard._e(entry["display_name"].split()[0]), svg)

    def test_bridges_and_capstones_are_marked(self):
        page = self.generate()[1]
        kinds = [self.cur.kind(cid) for cid in self.cur.ids()]
        self.assertEqual(page.count('<span class="tag">Bridge</span>'), kinds.count("bridge"))
        self.assertEqual(page.count('<span class="tag">Capstone</span>'), kinds.count("capstone"))

    def test_the_subject_map_is_sound(self):
        view = dashboard._gather(self.home, self.state, self.cur, TODAY, NOW)
        assert_sound_map(self, view["domains"])

    def test_the_subject_map_draws_the_direct_steps_only(self):
        """C337: 58 arrows were drawn where 12 say the same, 46 of them down three shared lines."""
        view = dashboard._gather(self.home, self.state, self.cur, TODAY, NOW)
        listed = {d["domain"]: list(self.cur.domain_prereqs(d["domain"])) for d in self.cur.domains()}
        self.assertEqual(sum(len(sources) for sources in listed.values()), 58)
        arrows = drawn_arrows(view["domains"])
        self.assertEqual(len(arrows), 12)
        self.assertEqual(len(set(arrows)), 12)
        place, width, _, layer, prereqs = dashboard._map_layout(view["domains"])
        direct = dashboard._direct_steps(prereqs, layer)
        self.assertEqual([e for e in dashboard._map_edges(place, width, layer, direct) if e["lane"] is not None],
                         [], "no arrow has to be led round a box")
        self.assertTrue(all(layer[target] - layer[source] == 1 for source, target in arrows))

        # Nothing is lost: every listed prerequisite is still reached along the arrows, and no
        # arrow joins two subjects the curriculum does not.
        def reached(name):
            found = set()
            for source, target in arrows:
                if target == name:
                    found |= {source} | reached(source)
            return found

        for name, sources in listed.items():
            self.assertTrue(set(sources) <= reached(name), name)
            self.assertTrue(set(direct[name]) <= set(sources), name)
        # The words beside the map still list everything a subject builds on.
        page = self.generate()[1]
        self.assertEqual(svg_with_title(page, "map-title").count('class="edge"'), 12)
        astro = [d for d in view["domains"] if d["domain"] == "astrophysics"][0]
        self.assertEqual(len(astro["builds_on"]), len(listed["astrophysics"]))
        self.assertIn(dashboard._e(dashboard._builds_on(astro, view["names"])), section(page, "Subjects"))
        self.assertIn("The table lists everything a subject builds on", section(page, "Subjects"))

    def test_all_concepts_touched_stays_small(self):
        self.everything_touched()
        self.long_history(80)
        out, page, text = self.generate()
        size = os.path.getsize(self.path("dashboard.html"))
        self.assertLess(size, 400 * 1024)
        self.assertEqual(parse(page).errors, [])
        self.assertEqual(page.count("review due</span>"), len(self.cur.ids()))
        progress = section(page, "Progress over time")
        self.assertEqual(svg_with_title(progress, "pt-title").count('class="hit"'), dashboard.PROGRESS_WEEKS)
        self.assertIn("over the last %d weeks" % dashboard.PROGRESS_WEEKS, progress)
        self.assertEqual(section(page, "Projects").count("<tr>"),
                         1 + C.SUBMISSIONS_KEPT * len(self.cur.projects()))
        self.assertEqual(page.count("<table>"), 5, "the subjects, two of progress, the forecast, the projects")
        assert_tables_wrapped(self, page)
        self.assertLess(len(text.splitlines()), 150)
        self.assertLess(max(len(line) for line in text.splitlines()), 1000)

    def test_progress_md_stays_short_at_every_goal(self):
        self.everything_touched()
        self.long_history(10)
        for goal in (15, 60):
            self.state["settings"]["daily_goal_minutes"] = goal
            _, _, text = self.generate()
            self.assertLess(len(text.splitlines()), 150, goal)

    def test_a_fresh_learner_on_the_shipped_curriculum(self):
        _, page, text = self.generate()
        self.assertEqual(parse(page).errors, [])
        self.assertIn("Path to Astrophysics", page)
        subjects = text[text.index("## Subjects"):text.index("\n## ", text.index("## Subjects") + 1)]
        self.assertEqual(subjects.count("\n| "), 1 + len(self.cur.domains()))


if __name__ == "__main__":
    unittest.main()
