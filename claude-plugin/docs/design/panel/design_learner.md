# Etta as a Cowork skill: learner-experience-first design

Basis: the eight reports plus `/home/user/etta_app/src-tauri/resources/curriculum/*.json` and `/home/user/etta_app/src-tauri/src/commands/gamification_cmds.rs`. Nothing modified; no memory notes existed. "Measured" means computed from the older curriculum. Engine changes are proposals, checked numerically but not simulated.

## 1. Thesis
A chat sitting should be three beats: one mixed review sheet, one two-beat interactive lesson, one 5-question check. Quizzes are **sheets**: all questions in one message, all answers in one reply. That makes "no feedback until the whole quiz is submitted" structural and turns a 10-turn quiz into 2 turns. Arithmetic and persistence sit behind one script over an append-only log in the learner's folder, so bookkeeping appears only as a one-line brief and a three-line wrap-up. The engine is fixed where it would hurt over months: reviews are budgeted first, one slip no longer resets a schedule, and an on-schedule prerequisite cannot re-lock its dependents.

## 2. Files
```
etta-tutor/
  SKILL.md                    ~330 lines
  references/
    first-session.md          onboarding, placement, guest mode (~90 lines)
    tutor-voice.md            persona, lesson shape, band depth, math format (~120)
    quiz-authoring.md         schema, mixes, difficulty, LaTeX examples (~160)
    grading-review.md         rubric grading, reveal rules, re-grade (~110)
    explain-remediate.md      ladder, retry, struggle detour (~120)
    projects.md               brief, rubric, evaluation (~80)
    charts.md                 etta-chart spec, grammar (~70)
    data-folder.md            schema, recovery, import, sync (~130)
  scripts/
    etta.py                   CLI dispatcher (~250 lines)
    ettalib/store.py          discovery, log, atomic state, backups (~320)
    ettalib/curriculum.py     concept, path, map, validate (~220)
    ettalib/engine.py         mastery, SM-2, gate, session plan (~380)
    ettalib/mathexpr.py       safe parser for grading and plots (~350)
    ettalib/quiz.py           validate, sheet, grade, record (~400)
    ettalib/gamify.py         XP, streaks, levels, badges, minutes (~200)
    ettalib/chart.py          etta-chart JSON to SVG (~450)
    ettalib/dashboard.py      dashboard.html (~400)
    ettalib/transfer.py       export, import, sync (~300)
    tests/                    fixtures and learner simulator (~900)
  data/
    index.tsv                 421 rows (36 KB measured)
    concepts/<domain>.json    12 files, minified (251 KB measured)
    projects.json             38 projects (22 KB measured)
    meta.json                 version, orders, rungs, levels, badges (~6 KB)
  evals/evals.json            10 behavioral evals

<connected folder>/Etta/
  etta-state.json             state, a cache of the log (<150 KB)
  log/2026.jsonl              append-only events, one file a year
  backups/state-YYYY-MM-DD.json   7 daily + 8 weekly
  .pending/quiz.json          open quiz, key base64, answers so far
  notes/<domain>/<id>.md      note cards
  charts/*.svg
  projects/<pid>/             brief.md, learner files, feedback-N.md
  dashboard.html
  exports/etta-export-YYYY-MM-DD.json
```

## 3. Decisions

**D1 Curriculum.** Older repo's content verbatim: 421 concepts, 122 modules, authored tiers 1-3, ids unchanged (`calc1_010`), id rule relaxed to `^[a-z][a-z0-9]{1,7}_[0-9]{3}$`. `curriculum_version: "etta-421.1"`. Ids are never reused; retirements go in `meta.json` `aliases`. Claude never opens `data/`; it calls `concept ID` (authored record at most 766 bytes, measured) or `map`.

**D2 State.** JSON plus log, no SQLite: locking and journal files on a bridged or synced folder are the likeliest corruption source, and the state is small.
- Discovery: `start` searches `--home`, then `--search` roots Claude passes (connected folders), depth 3, for `Etta/etta-state.json`; returns `home_status: found|multiple|none|guest`.
- Folder connected but empty: ask once, then `init`. No folder (mobile, Desktop closed): **guest mode** in `/tmp/etta-guest`, said in one sentence; `wrap` emits a downloadable `etta-carry.json`, and the next desktop session runs `sync --from`, a union by event id.
- Write order: append log line (`eid, rev, ts, type`), fsync; write `etta-state.json.tmp`, fsync, `os.replace`; re-read and compare sha256.
- Load: if state is unparseable or its `rev` trails the log, rebuild from the newest valid backup plus log replay. Conflicted copies merge the same way.
- Top-level keys: `schema_version, curriculum_version, rev, tz, settings, onboarding, concepts, xp, streak, minutes, badges, projects, session`. Per concept: `mastery_score, ease_factor, interval_days, next_review, last_correct, last_evidence, attempt_count, streak_correct, window, recent_errors, seeded`.

**D3 Script surface.** One entry point, stdlib only. Each call prints one compact JSON object (target under 1.5 KB) whose `say` field is learner-ready markdown to relay verbatim.
```
etta.py start [--home DIR] [--search DIR ...]
etta.py init --home DIR --tz Europe/London --goal-minutes 30 --days-per-week 3 --target astro_001
etta.py concept ID
etta.py lesson-done ID --rungs N --note FILE
etta.py quiz open --mode new|review|retry|testout|placement --file QUIZ.json
etta.py quiz submit --answers '{"q1":"b","q2":"3/4"}' [--partial]
etta.py quiz record --fr '{"q5":{"score":0.8,"error_pattern":"...","feedback":"..."}}'
etta.py quiz regrade QID --verdict correct|incorrect --reason TEXT
etta.py plan --days 14 | map [--domain D] | path --to ID | search TEXT
etta.py chart --spec SPEC.json
etta.py project list | open PID | submit PID --score 0.82 --feedback FILE
etta.py wrap
etta.py set KEY VALUE | export | import FILE | sync --from FILE | doctor [--rebuild|--stats] | selftest
```

**D4 Quiz protocol.**
- Claude writes the quiz to a temp file: app schema plus `concept_id` per question, `error_pattern` per distractor, and optional `tolerance` and `common_wrong` on fill-ins. `quiz open` validates and repairs as the app does (minimum 3, one correct option, alias repair, renumber), shuffles options, stores the key in `.pending/` and returns the redacted sheet.
- Lengths: new 5 (2 at level, 1 below, 1 above, 1 transfer; at least 2 types); review 2 per concept, up to 4 concepts per sheet (3 if only one is due); placement 5; `quiz_length: 10` restores 4/2/2/2.
- Answers are typed, in any format. The widget is for non-math choices only, never quiz questions. `quiz_style: "one"` asks one question per turn; `submit --partial` returns only `saved 2/5`.
- `quiz submit` grades multiple choice and fill-ins, then returns the final review or, if any exist, only the free-response items with rubrics. Claude scores those; `quiz record` clamps, applies the 0.7 passing score, sanitizes patterns and writes everything as one unit.
- Blanks count wrong against the full count. A pending quiz under 48 hours old resumes; an older one is discarded without penalty. Recording deletes it, so a retake regenerates.

**D5 Engine.** Ported exactly: window 20, 0.50/0.25/0.25, `grow`, the Failed/Good/Easy updates, clamps, half-away rounding, seeds at 0.85 without decay.
- (a) Reviews first: `review_slots = min(due, clamp(goal // 6, 2, 8))`; `new = clamp((goal - 2*review_slots) // 15, 1, new_concepts_per_session)`, default 2. Catch-up (gap of 7+ days, or due > 2 × slots): no new concepts, up to `min(due, goal // 2, 12)` reviews. New concepts are ordered by ancestors of `settings.target` first (the onboarding goal, now persisted; `astro_001` has only 25 ancestors, measured), then domain rank, then id.
- (b) Per concept `s = correct/n`: `s < 0.5` Failed; `0.5 <= s < 0.8` Hard; otherwise Good; Easy if `s == 1` and streak >= 3. Streak increments when `s >= 0.8`, else resets.
- (c) Latency dropped. Hard means partly wrong: ease -0.15, interval `max(1, round(i * 0.5))`.
- (d) Gate on schedule, not decay: a prerequisite is held if it is an unattempted seed, or `mastery_score >= 0.8` and at most 7 days overdue. Started concepts never re-lock. An overdue prerequisite is queued first. Decay becomes `m * exp(-days / max(14*ease, 4.5*interval_days))` and only ranks reviews and feeds the dashboard. Mastery under 0.8 after a quiz forces `interval_days = 1`. Passing a concept pushes each direct mastered prerequisite's `next_review` to at least `today + ceil(interval/2)` and sets `last_evidence`; the 60-day force rule runs from `last_evidence`.
- (e) Placement rungs: `alg_010, alg_021, alg_047, alg_053, trig_007`. Passing rungs 1..k contiguously seeds whole modules: `alg_m01-03`, `alg_m04-06`, `alg_m07-08`, `alg_m09-12`, `trig_m01-02`. Ancestor-only seeding would leave 28 algebra concepts unseeded at 5 of 5 (measured). A `testout` quiz at 0.8 or better seeds any module.
- (f) `consistency = 0` when accuracy < 0.5. This is monotonic and the four Rust mastery fixtures still hold (checked).
- (g) Wrong options carry their distractor's `error_pattern`; fill-ins match `common_wrong`; so every type feeds `recent_errors`.
- Fill-in checker: ported, then extended (any `letter =` prefix, `π`, `√`, `2pi`, comma tuples, per-question tolerance). Unparseable non-matches return `uncertain` for Claude to adjudicate.

**D6 Minutes.** Sum of gaps between consecutive script calls in a session, each capped at 12 minutes; credited at `wrap` or lazily at the next `start`. The goal is framed weekly: `weekly_target_days` (default 3) × `daily_goal_minutes`. Dates are local via stored `tz`, with a fixed-offset fallback if the sandbox lacks tzdata.

**D7 Gamification.** Ledger keyed by source, exactly once: `lesson:<id>` 10, `quiz:<id>` 20, `mastered:<id>` 15, `review:<id>:<date>` 5, `module:<mid>` 50, `project:<pid>` 100, `domain:<d>` 250 (the app's 100-per-event clamp rises to 250). Level N costs N × 400 XP with the older app's 12 titles (last renamed "Etta Virtuoso"). Its 15 badges are derived from state. The day streak is ported exactly, but the headline is a **week streak** (weeks meeting the target). All of it is announced only at wrap-up.

**D8 Charts.** Bundle the etta-chart spec, the expression parser and an SVG renderer with the app's constants (640×400, 240 samples, asymptote breaks, percentile range). Output is a standalone SVG with no script and no network use. Claude writes specs, never raw SVG, and adds a small value table in chat for mobile. `math_style: latex|plain` is a setting.

**D9 Projects.** `project open` writes `brief.md` with a four-criterion rubric once all `required_concepts` are held. The learner drops files in the project folder. Claude evaluates in the older app's format, writes `feedback-N.md`, then `project submit`. A pass (>= 0.7) appends one correct transfer answer to each required concept's window; a fail changes nothing. Offered at module boundaries only.

**D10 Surfaces.** `dashboard.html`, regenerated at `wrap`: week ring, level bar, per-domain concept grid with ✓ • ○ 🔒 glyphs, 14-day forecast, mastery trend, patterns to watch, badges, distance to target. Note cards (200 words at most) are saved at `lesson-done`. `plan` gives the forecast in three chat lines.

**D11 Packaging.** Bare skill in v1, laid out to drop into `etta/skills/etta-tutor/`. Plugin commands later (`/etta:today`, `/etta:review`, `/etta:map`, `/etta:project`). No sub-agents: they add latency to every quiz. Reminders are opt-in, offered after the third session, as a scheduled task with "Require this computer"; `wrap` always states the next due date.

**D12 SKILL.md.** Sections: session start (25 lines), folder and guest mode (30), session loop (45), lessons (35), quizzes (55), review and retry (30), explain and remediation (30), projects and charts (25), wrap-up (20), command table (25), never-do list (10). All `$` math examples live in references.
Description: "Etta is a personal adaptive tutor that takes an adult learner from algebra through trigonometry, precalculus, calculus, linear algebra, differential equations, mechanics, electromagnetism, thermodynamics and quantum mechanics to astrophysics, across 421 prerequisite-linked concepts. It teaches short interactive lessons, gives quizzes and spaced reviews, grades answers, tracks mastery, streaks and XP, runs placement and projects, and keeps progress in a folder on the learner's computer. Use when the user wants to study, learn, practice or be quizzed in math or physics over time, says 'today's session', 'continue my lessons', 'quiz me', 'what's due', 'show my progress', mentions Etta or Astrolabe, or wants to import or export Etta progress. Not for one-time homework answers."

**D13 Pedagogy.**
- Lesson in two beats: hook, core and one worked example (350 words) ending in an ungraded "your turn"; then a second example built on the reply, pitfalls and connection.
- Ladder textbook, analogy, socratic, scaffold. A specific question is answered directly and uses no rung. After rung 4, offer a prerequisite detour.
- Reinforcement: lessons lead with `recent_errors` (3 most recent distinct) and new quizzes include 1-2 questions probing them. Mastery under 0.8 offers a 3-question retry on the missed ideas, now or tomorrow, at most 2 rounds a day.
- Struggle: `attempt_count >= 2`, mastery < 0.5, streak 0 returns `weak_prereqs`, unverified seeds first.
- Challenge and re-grade (including photographed working): `quiz regrade` appends an event and recomputes from the pre-quiz snapshot. Claude re-derives the answer first.

**D14 Import/export.** `export` writes the app's camelCase shape plus an `ettaState` block, so it is restorable. Astrolabe databases import by id, opened read-only from a `/tmp` copy. Newer-app exports carry XP (as `legacy:` sources), minutes and settings; the 71 exact domain-and-title matches carry progress; the rest becomes a module-seeding proposal the learner confirms.

**D15 Tests.** `selftest` covers the Rust fixtures (mastery, decay at default interval, SM-2 updates, math equivalence, grading), new session-plan tables, the six curriculum checks, replay-equals-state, corrupt-file recovery, XP once and streak rollback. A 180-day simulator asserts that every due review is served within two sessions, nothing re-locks while a prerequisite is on schedule, and weekly review load stays within capacity. Evals: no folder; "was 2 right?" mid-quiz; resume; return after 9 days; four "I don't get it"; key challenge; never reading `data/`.

## 4. A typical day (30-minute goal)
| Turn | What happens | Script |
|---|---|---|
| 1 | "Let's do Etta." Brief: "Day 2 of 3 this week. Four to refresh (8 min), then Completing the Square (15 min)." | `start` |
| 2 | "Go." Review sheet: 8 questions over 4 concepts | `quiz open --mode review` |
| 3 | Answers in one message. Review: per-concept result, corrections for misses only | `quiz submit` (`quiz record` if free response) |
| 4 | Lesson beat 1 with a chart and a "your turn" | `concept alg_048`, `chart` |
| 5 | Reply or "I don't get it". Beat 2; note card saved | `lesson-done` |
| 6 | "Ready." 5-question sheet | `quiz open --mode new` |
| 7 | Answers. Review: 4 of 5; "3-question retry now, or tomorrow?" | `quiz submit`, `quiz record` |
| 8 | "Tomorrow." Wrap-up in three lines: minutes and week ring, XP, next due date | `wrap` |

Eight assistant messages and about ten script calls; the plan estimates 23 minutes.

## 5. Top risks and detection
1. **The honesty rule is behavioral.** Claude wrote the key and could hint or grade by eye. Detect with the "was 2 right?" eval on three models and a `doctor` check that every recorded quiz has an `open` event before its answers.
2. **An unreachable folder fragments progress.** Carry files can be lost, and atomic rename on a bridged folder is unverified. Detect by logging `home_status` per session, the sha256 re-read after every write, and a carry-then-sync round-trip test.
3. **Uncalibrated engine changes.** The 0.5/0.8 bands, halving on Hard, 2-question reviews and prerequisite credit may be too lenient or pile up reviews. Detect with the simulator and `doctor --stats`: lapse rate after Good, backlog trend, days blocked.
4. **Module placement over-seeds** from five answers. Detect by counting early struggle events whose weak prerequisites are unverified seeds; if common, use two questions per rung.
5. **The time model is a guess**, and LaTeX sheets may not render on mobile. Detect by logging estimated against actual minutes per item, and a manual render check on desktop, web, iOS and Android before release.