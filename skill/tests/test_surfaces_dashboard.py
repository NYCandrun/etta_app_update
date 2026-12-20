"""dashboard.py: progress_summary, dashboard.html and PROGRESS.md."""

import copy
import math
import os
import unittest
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

from test_surfaces_support import HomeCase, NOW, TODAY, day, needs_gamify

from ettalib import clock, dashboard, session

NASTY_NAME = 'Ada <script>alert(1)</script> "quoted" & \'co\''
NASTY_PATTERN = "<script>alert('x')</script> drops the sign"

# Elements that never have a closing tag (HTML) or are written self-closed (SVG).
VOID = {"meta", "br", "hr", "img", "input", "link", "path", "line"}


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


@needs_gamify
class DashboardCase(HomeCase):
    def generate(self, profile=None):
        out = dashboard.generate(self.home, self.state, self.cur, TODAY, profile)
        return out, self.read("dashboard.html"), self.read("PROGRESS.md")

    def mixed_learner(self):
        """One concept in each status, a review due, mistakes, a submitted project.

        alg_001, alg_002 placed; alg_003 completed; alg_004 quizzed but under the gate;
        alg_005 completed with its review two days late; alg_006 lesson started, no quiz yet;
        alg_019 available; everything else (alg_007, trig_001, ...) locked.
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
        self.complete("alg_005", on=-9, due=-2)
        self.update_row("alg_006", lesson_started=day(0))
        self.state["xp"]["total"] = 1130
        self.state["streak"] = {"current": 5, "longest": 9, "last_active": day(0)}
        self.state["activity"]["seconds"] = {day(0): 1080, day(-2): 1500}
        self.state["projects"]["alg_proj_01"] = {"status": "submitted", "score": 55, "date": day(-2), "attempts": 1}

    def everything_touched(self):
        """All 421 concepts quizzed and due today: the largest page the curriculum can produce."""
        self.finish_onboarding()
        mistakes = [{"date": day(-n), "q": "q" * 300, "a": "a" * 160, "correct": "c" * 160,
                     "pattern": "pattern %d %s" % (n, "p" * 100), "note": "n" * 200} for n in range(5)]
        for cid in self.cur.ids():
            self.update_row(cid, attempts=7, mastery=0.87, window=[1, 3] * 10, due=day(0), interval=30,
                            streak=4, last_correct=day(-30), last_attempt=day(-30),
                            lesson_started=day(-40), lesson_done=day(-39), mistakes=mistakes, awards="lqm")
        for pid in self.cur.projects():
            self.state["projects"][pid] = {"status": "submitted", "score": 55, "date": day(-1), "attempts": 3}
        self.state["learner"]["name"] = "N" * 200
        self.state["learner"]["goal"] = "G" * 300
        self.state["xp"]["total"] = 123456


class HtmlTest(DashboardCase):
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
        for forbidden in ("http://", "https://", "<script", "@import", "url(", "javascript:"):
            self.assertNotIn(forbidden, page.lower())
        for tag in ("script", "link", "img", "iframe", "object", "embed", "a", "form", "base"):
            self.assertNotIn(tag, check.tags)
        for tag, name, value in check.attributes:
            self.assertFalse(name.startswith("on"), (tag, name))
            self.assertNotIn(name, ("src", "href", "srcset", "action"), (tag, name))
        self.assertEqual(check.tags.count("style"), 1)

    def test_light_dark_and_narrow_screens(self):
        page = self.generate()[1]
        self.assertIn("color-scheme:light dark", page)
        self.assertIn("@media (prefers-color-scheme:dark)", page)
        self.assertIn("@media (max-width:", page)
        self.assertIn(("meta", "name", "viewport"), parse(page).attributes)

    def test_learner_and_tutor_text_is_escaped(self):
        self.mixed_learner()
        self.state["learner"]["name"] = NASTY_NAME
        self.state["learner"]["goal"] = "physics <b>& more</b>"
        _, page, text = self.generate()
        check = parse(page)
        self.assertEqual(check.errors, [])
        self.assertNotIn("<script", page)
        self.assertNotIn("<b>", page)
        self.assertNotIn("script", check.tags)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertIn("&quot;quoted&quot;", page)
        # After parsing, the reader sees exactly what was typed.
        seen = visible(page)
        self.assertIn(" ".join(NASTY_NAME.split()), seen)
        self.assertIn(NASTY_PATTERN.lower(), seen)
        self.assertIn("physics <b>& more</b>", seen)
        # The text twin is safe to open in a Markdown viewer that renders HTML.
        self.assertNotIn("<script", text)
        self.assertNotIn("<b>", text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", text)

    def test_status_is_always_a_mark_and_a_word(self):
        self.mixed_learner()
        _, page, text = self.generate()
        seen = visible(page)
        for mark, word in dashboard.STATUS_MARKS.values():
            self.assertIn(mark, page)
            self.assertIn(word, seen)
        rows = self.concept_rows(page)
        self.assertEqual(len(rows), 421)
        self.assertEqual(rows["Real Number System"], "✓ Placed (unverified)")
        self.assertEqual(rows[self.cur.meta("alg_003")["title"]], "✓ Completed · 90%")
        self.assertEqual(rows[self.cur.meta("alg_004")["title"]], "• In progress · 55%")
        self.assertEqual(rows[self.cur.meta("alg_005")["title"]], "✓ Completed · 90% review due")
        self.assertEqual(rows[self.cur.meta("alg_006")["title"]], "• In progress")
        self.assertEqual(rows[self.cur.meta("alg_019")["title"]], "○ Available")
        self.assertEqual(rows[self.cur.meta("alg_007")["title"]], "🔒 Locked")
        self.assertEqual(rows[self.cur.meta("trig_001")["title"]], "🔒 Locked")
        for title, shown in rows.items():
            mark, _, words = shown.partition(" ")
            self.assertIn(mark, "✓•○🔒", title)
            self.assertTrue(words[:1].isalpha(), title)
        self.assertIn("review due", text)

    def concept_rows(self, page):
        """{concept title: "mark words"} read back from the curriculum lists."""
        rows = {}
        for chunk in page.split('<ul class="concepts">')[1:]:
            for item in chunk.split("</ul>")[0].split("</li>")[:-1]:
                check = parse(item + "</li>")
                pieces = [" ".join(piece.split()) for piece in check.text if piece.strip()]
                rows[pieces[1]] = " ".join([pieces[0]] + pieces[2:])
        return rows

    def test_header_figures(self):
        self.mixed_learner()
        _, page, _ = self.generate()
        seen = visible(page)
        self.assertIn("Goal: physics", seen)
        self.assertIn("Working towards Astrophysics", seen)
        self.assertIn("Eager Learner · 1,130 XP", seen)       # 1130 XP is level 2 (400 for the first level)
        self.assertIn("Day streak 5", seen)
        self.assertIn("Today (estimated) 18 of 30", seen)
        self.assertIn("minutes, estimated from your activity", seen)
        self.assertIn("730 of 800 XP towards the next level",
                      [value for _, name, value in parse(page).attributes if name == "aria-label"])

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

    def test_first_run_page(self):
        _, page, text = self.generate()
        self.assertEqual(parse(page).errors, [])
        self.assertIn("placement check has not been done yet", page)
        self.assertIn("placement check has not been done yet", text)
        self.assertIn("No reviews are scheduled", page)
        self.assertNotIn("<svg", page)
        self.assertIn("No mistake patterns recorded yet", page)
        self.assertIn("No mistake patterns recorded yet", text)
        self.assertIn("- 🔒 Locked: 38 projects (a project opens when", text)
        self.assertIn("No projects are open yet", page)
        self.assertIn("Not enough data yet", page)

    def test_forecast_chart(self):
        self.mixed_learner()
        _, page, text = self.generate()
        check = parse(page)
        self.assertEqual(check.tags.count("svg"), 1)
        self.assertIn(("svg", "role", "img"), check.attributes)
        svg = page[page.index("<svg"):page.index("</svg>")]
        self.assertIn("<title", svg)
        self.assertIn("<desc", svg)
        self.assertIn("Today: 1", svg)                         # alg_005 is overdue
        self.assertIn("%s: 1" % dashboard._day_label(day(3), 3), svg)   # alg_004
        self.assertEqual(svg.count('class="col"'), 2)          # one column per day that has reviews
        self.assertIn("Show as a table", page)
        self.assertEqual(page.count("<tr>"), 15)               # header row and 14 days
        self.assertIn("- Today: 1 (includes anything overdue)", text)

    def test_projects_section(self):
        self.mixed_learner()
        _, page, text = self.generate()
        seen = visible(page)
        self.assertIn("Submitted Derive the Quadratic Formula", seen)
        self.assertIn("score 55 of 100, pass mark 70", seen)
        self.assertIn("37 locked projects", seen)
        self.assertIn("• Submitted: Derive the Quadratic Formula", text)
        self.assertIn("- 🔒 Locked: 37 projects", text)

    def test_all_concepts_touched_stays_small(self):
        self.everything_touched()
        out, page, text = self.generate()
        size = os.path.getsize(self.path("dashboard.html"))
        self.assertLess(size, 400 * 1024)
        self.assertEqual(parse(page).errors, [])
        self.assertEqual(page.count("review due</span>"), 421)
        self.assertLess(len(text.splitlines()), 150)
        self.assertLess(max(len(line) for line in text.splitlines()), 1000)

    def test_progress_md_stays_short_in_every_profile_and_goal(self):
        self.everything_touched()
        for profile in ("etta2", "exact"):
            for goal in (15, 60):
                self.state["settings"]["daily_goal_minutes"] = goal
                _, _, text = self.generate(profile)
                self.assertLess(len(text.splitlines()), 150, (profile, goal))

    def test_exact_profile_renders(self):
        self.mixed_learner()
        _, page, _ = self.generate("exact")
        self.assertEqual(parse(page).errors, [])
        self.assertIn("Curriculum", page)

    def test_generating_changes_nothing_and_is_repeatable(self):
        self.mixed_learner()
        self.save()
        before_memory = copy.deepcopy(self.state)
        before_disk = self.saved_state()
        _, first_page, first_text = self.generate()
        _, second_page, second_text = self.generate()
        self.assertEqual((first_page, first_text), (second_page, second_text))
        self.assertEqual(self.state, before_memory)
        self.assertEqual(self.saved_state(), before_disk)

    def test_today_may_be_a_string_or_a_datetime(self):
        self.mixed_learner()
        expected = dashboard.progress_summary(self.state, self.cur, TODAY)
        self.assertEqual(dashboard.progress_summary(self.state, self.cur, day(0)), expected)
        self.assertEqual(dashboard.progress_summary(self.state, self.cur, datetime(2026, 12, 20, 9, 30)), expected)
        for bad in (None, "soon", 20261220):
            with self.assertRaises(ValueError):
                dashboard.progress_summary(self.state, self.cur, bad)

    def test_each_module_shows_its_own_count(self):
        self.mixed_learner()
        page = self.generate()[1]
        self.assertIn('Numbers and Operations<span class="count">4 of 5</span>', page)
        self.assertIn('Variables and Expressions<span class="count">0 of 4</span>', page)
        self.assertIn('Algebra<span class="count">4 of 56 completed</span>', page)

    def test_damaged_optional_sections_do_not_break_the_page(self):
        self.mixed_learner()
        self.state["learner"] = {"name": 42, "goal": None, "target": "not_a_domain"}
        self.state["concepts"]["alg_004"]["mistakes"] = ["junk", {"pattern": 7}, {"pattern": "  "}]
        _, page, text = self.generate()
        self.assertEqual(parse(page).errors, [])
        self.assertIn("Your progress", page)
        self.assertIn("Path through the whole curriculum", page)


class ProgressMarkdownTest(DashboardCase):
    def test_sections(self):
        self.mixed_learner()
        text = self.generate()[2]
        headings = [line for line in text.splitlines() if line.startswith("#")]
        self.assertEqual(headings, [
            "# Etta progress - Ada", "## At a glance", "## Today's plan", "## Path to Astrophysics",
            "## Domains", "## In progress or due for review", "## Reviews coming up (14 days)",
            "## Patterns to watch", "## Projects"])
        self.assertIn("- Level 2 (Eager Learner), 1,130 XP", text)
        self.assertIn("- Day streak: 5 (longest 9)", text)
        self.assertIn("- Today: 18 of 30 minutes (estimated)", text)
        self.assertIn("- Concepts: 4 completed (2 of them placed, unverified), 2 in progress, "
                      "1 available, 414 locked, of 421", text)
        self.assertIn("| Algebra | 4 of 56 | 7% |", text)
        self.assertIn("- • In progress: %s (Algebra)" % self.cur.meta("alg_004")["title"], text)
        self.assertIn("- • In progress: %s (Algebra)" % self.cur.meta("alg_006")["title"], text)
        self.assertIn("- ✓ Completed, review due: %s (Algebra)" % self.cur.meta("alg_005")["title"], text)
        self.assertIn("- sign error - seen once", text)
        self.assertEqual(len([line for line in text.splitlines() if line.startswith("| ")]), 13)

    def test_table_cells_cannot_be_broken_by_text(self):
        self.assertEqual(dashboard._m("a | b\nc  <i>"), "a \\| b c &lt;i&gt;")


class SummaryTest(DashboardCase):
    def summary(self, profile=None):
        return dashboard.progress_summary(self.state, self.cur, TODAY, profile)

    def test_shape_and_counts(self):
        self.mixed_learner()
        out = self.summary()
        self.assertEqual(set(out), {"date", "counts", "domains", "target", "gamification", "forecast",
                                    "patterns_to_watch"})
        self.assertEqual(out["date"], day(0))
        self.assertEqual(out["counts"], session.counts(self.state, self.cur, TODAY))
        self.assertEqual(out["counts"]["completed"], 4)
        self.assertEqual(len(out["domains"]), 12)
        self.assertEqual(out["domains"][0], {"domain": "algebra", "display_name": "Algebra",
                                             "completed": 4, "total": 56})
        self.assertEqual(sum(d["total"] for d in out["domains"]), 421)
        self.assertEqual(sum(d["completed"] for d in out["domains"]), out["counts"]["completed"])
        self.assertEqual(out["gamification"]["xp"], 1130)
        self.assertEqual(out["gamification"]["minutes_today"], 18)
        self.assertEqual(len(out["forecast"]), 7)
        self.assertEqual(out["forecast"], session.forecast(self.state, self.cur, TODAY, 7))
        self.assertEqual((out["forecast"][0]["due"], out["forecast"][3]["due"]), (1, 1))

    def test_target_counts_the_path_not_just_the_domain(self):
        self.mixed_learner()
        target = self.summary()["target"]
        path = self.cur.closure("astrophysics")
        self.assertEqual(target["domain"], "astrophysics")
        self.assertEqual(target["display_name"], "Astrophysics")
        self.assertEqual(target["total"], len(path))
        self.assertEqual(target["total"], 258)
        done = ("alg_001", "alg_002", "alg_003", "alg_005")
        self.assertTrue(all(cid in path for cid in done))
        self.assertEqual(target["completed"], len(done))
        # alg_005 is completed but its review is only two days late, so it still counts as held.
        self.assertEqual(target["held"], len(done))
        self.update_row("alg_005", due=day(-30))
        late = self.summary()["target"]
        self.assertEqual(late["completed"], len(done))
        self.assertEqual(late["held"], len(done) - 1)

    def test_no_target_means_the_whole_curriculum(self):
        self.mixed_learner()
        self.state["learner"]["target"] = None
        target = self.summary()["target"]
        self.assertIsNone(target["domain"])
        self.assertEqual((target["completed"], target["total"]), (4, 421))

    def test_patterns_are_ranked_by_frequency(self):
        def mistakes(*patterns):
            return [{"date": day(-n), "q": "q", "a": "a", "correct": "c", "pattern": p, "note": None}
                    for n, p in enumerate(patterns)]
        # The n-th mistake of each concept is dated n days ago.
        self.update_row("alg_001", mistakes=mistakes("rare one", "sign_error", "Sign Error", "units"))
        self.update_row("alg_002", mistakes=mistakes("p3", "sign error", "units", "p4", "p5"))
        self.update_row("alg_003", mistakes=mistakes(None, "sign_error", "", "p3"))
        self.state["concepts"]["not_a_concept"] = {"mistakes": mistakes("sign_error")}
        out = self.summary()["patterns_to_watch"]
        # Most frequent first (spelling variants of one label count together), then most recently seen.
        self.assertEqual([(p["pattern"], p["count"], p["last_seen"]) for p in out],
                         [("sign error", 4, day(-1)), ("p3", 2, day(0)), ("units", 2, day(-2)),
                          ("rare one", 1, day(0)), ("p4", 1, day(-3))])
        self.assertEqual(out[0]["concepts"], [self.cur.meta(cid)["title"] for cid in ("alg_001", "alg_002", "alg_003")])

    def test_no_mistakes_no_patterns(self):
        self.assertEqual(self.summary()["patterns_to_watch"], [])


class ProjectionTest(DashboardCase):
    """Home created 49 days before TODAY unless a test says otherwise."""

    created = datetime(2026, 11, 1, 12, 0, 0, tzinfo=timezone.utc)

    def target(self):
        return dashboard.progress_summary(self.state, self.cur, TODAY)["target"]

    def path_ids(self, n):
        path = self.cur.closure("astrophysics")
        return [cid for cid in self.cur.ids() if cid in path][:n]

    def test_under_fourteen_days_of_history_there_is_no_date(self):
        self.state["created_at"] = clock.iso(NOW - timedelta(days=13))
        for cid in self.path_ids(10):
            self.complete(cid, on=-2)
        target = self.target()
        self.assertIsNone(target["projected_finish"])
        self.assertIn("Not enough data yet", target["projection_note"])
        self.state["created_at"] = clock.iso(NOW - timedelta(days=14))
        self.assertIsNotNone(self.target()["projected_finish"])

    def test_projection_from_the_last_28_days(self):
        ids = self.path_ids(12)
        for cid in ids[:7]:
            self.complete(cid, on=-10)        # started and completed inside the window
        for cid in ids[7:10]:
            self.complete(cid, on=-40)        # completed, but before the window
        self.place(ids[10])                    # placed: counts as completed, not as pace,
        self.update_row(ids[10], lesson_started=day(-2))   # even with a lesson begun since
        self.update_row(ids[11], attempts=2, mastery=0.5, lesson_started=day(-3))   # not completed
        target = self.target()
        remaining = 258 - 11
        expected = TODAY + timedelta(days=math.ceil(remaining * 28 / 7))
        self.assertEqual(target["completed"], 11)
        self.assertEqual(target["projected_finish"], expected.isoformat())
        self.assertIn("7 concepts completed in the last 28 days", target["projection_note"])
        self.assertIn(dashboard._long_date(expected), target["projection_note"])
        self.assertIn("rough estimate", target["projection_note"])

    def test_window_edges(self):
        ids = self.path_ids(3)
        self.complete(ids[0], on=-27)          # day 28 of the window, counted
        self.complete(ids[1], on=-28)          # one day too old
        self.complete(ids[2], on=0)            # today
        self.assertIn("2 concepts completed in the last 28 days", self.target()["projection_note"])

    def test_a_shorter_history_uses_a_shorter_window(self):
        self.state["created_at"] = clock.iso(NOW - timedelta(days=17))
        ids = self.path_ids(5)
        for cid in ids:
            self.complete(cid, on=-5)
        target = self.target()
        # 253 concepts left at 5 per 17 days is 860.2 days: rounded up, never down.
        self.assertEqual(target["projected_finish"], (TODAY + timedelta(days=861)).isoformat())
        self.assertIn("in the last 17 days", target["projection_note"])

    def test_concepts_off_the_path_do_not_count_as_pace(self):
        off_path = [cid for cid in self.cur.ids() if cid not in self.cur.closure("astrophysics")][:4]
        for cid in off_path:
            self.complete(cid, on=-3)
        target = self.target()
        self.assertEqual(target["completed"], 0)
        self.assertIsNone(target["projected_finish"])
        self.assertIn("No concepts completed in the last 28 days", target["projection_note"])

    def test_a_concept_without_a_known_start_is_not_counted(self):
        """Imported or tested-out rows reviewed many times carry no first-worked date."""
        ids = self.path_ids(3)
        self.complete(ids[0], on=-3, lesson_started=None, lesson_done=None, attempts=4)
        self.complete(ids[1], on=-3, lesson_started=None, lesson_done=None, attempts=1)   # one quiz: dated by it
        self.complete(ids[2], on=-3, lesson_started=day(-60))                             # begun long ago
        self.assertIn("1 concept completed in the last 28 days", self.target()["projection_note"])

    def test_finished_path(self):
        for cid in self.path_ids(258):
            self.place(cid)
        target = self.target()
        self.assertEqual((target["completed"], target["total"]), (258, 258))
        self.assertIsNone(target["projected_finish"])
        self.assertEqual(target["projection_note"], "Every concept on this path is completed.")

    def test_the_history_length_is_counted_in_the_learners_local_days(self):
        self.state["settings"]["utc_offset_minutes"] = 600
        # 20:00 UTC on 6 Dec is already 7 Dec for this learner: 13 local days before 20 Dec.
        self.state["created_at"] = "2026-12-06T20:00:00Z"
        self.complete(self.path_ids(1)[0], on=-2)
        self.assertIn("Not enough data yet", self.target()["projection_note"])


if __name__ == "__main__":
    unittest.main()
