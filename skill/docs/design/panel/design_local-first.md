# Etta for Cowork: LOCAL-FIRST FULL PRODUCT design

Provenance: read all eight reports, then checked the older curriculum directly with a script (421 concepts, single root `alg_001`, no forward references in file order, tiers 1/2/3 = 90/229/102, 286,328 bytes minified). Nothing was run in Cowork; platform behaviour is as the platform report states. Nothing came from memory.

## 1. Thesis

The connected folder becomes the learner's **Etta notebook**: an append-only history that is the source of truth, a `state.json` snapshot that is a rebuildable cache of it, plus everything the desktop app never kept (saved lesson pages, rendered charts, graded quiz reports, project submissions with feedback, a regenerated `dashboard.html`). Claude tutors; one stdlib Python CLI owns every number and every write. Sub-agents hide the answer key from the tutoring context, plugin commands give explicit entry points, and a scheduled task surfaces due reviews. Each of those extras degrades to the bare skill plus the folder, and the folder degrades to a clearly labelled session-only trial.

## 2. File trees

**Skill, wrapped in an optional plugin (about 4,300 lines of Python, 0.55 MB)**
```
etta/.claude-plugin/plugin.json            0.3 KB
etta/commands/{start,review,quiz,progress,project,import}.md   0.3 KB each
etta/agents/quiz-author.md                 1.5 KB  writes keyed quiz file, returns only a count
etta/agents/project-reviewer.md            1.5 KB  reads submissions in an isolated context
etta/skills/etta-tutor/
  SKILL.md                                 ~370 lines
  references/persona-and-lessons.md        ~140  voice, 5-part lesson, depth by band, formatting
  references/quiz-authoring.md             ~150  schema, mixes, difficulty, distractor tagging
  references/grading-and-review.md         ~110  rubric scoring, judgement JSON, reveal rules, amend
  references/explain-ladder.md             ~70
  references/charts.md                     ~80   etta-chart spec and grammar
  references/projects.md                   ~80
  references/storage-and-recovery.md       ~120  discovery, bridge mode, corruption playbook, import
  references/engine.md                     ~120  every constant and formula
  references/scheduled-tasks.md            ~40
  scripts/etta.py                          ~250  argparse dispatch, JSON out
  scripts/ettalib/store.py                 ~350  home probe, atomic write, lock, backup, history, rebuild
  scripts/ettalib/curriculum.py            ~220
  scripts/ettalib/{mastery,sm2}.py         ~210
  scripts/ettalib/session.py               ~260
  scripts/ettalib/expr.py                  ~220  one tokenizer, two grammars
  scripts/ettalib/{grading,quiz}.py        ~530  validate/repair, redact, shuffle, record
  scripts/ettalib/{placement,gamify,minutes,projects}.py  ~500
  scripts/ettalib/chart.py                 ~480  SVG renderer
  scripts/ettalib/render.py                ~420  dashboard.html, PROGRESS.md, quiz reports, journal
  scripts/ettalib/importer.py              ~220
  scripts/ettalib/selftest.py              ~200  Rust fixtures, runs in under a second
  data/curriculum/<12 domains>.json        286 KB
  data/index.tsv                           ~25 KB  id, domain, module, tier, prereqs, title
  data/{projects,placement,badges,levels}.json   ~26 KB
  assets/dashboard.css                     4 KB
```

**Learner's folder**
```
Etta/
  etta-notebook.json        marker {app, notebook_version, learner, created, curriculum{id,version}}
  dashboard.html  PROGRESS.md
  data/state.json  data/state.json.bak
  data/history/2026-12.jsonl          append-only events
  data/pending/quiz.json              in-flight quiz with key and answers so far
  data/backups/state-YYYY-MM-DD.json  7 daily, 4 weekly
  lessons/<domain>/<id>-<slug>.md     charts/<id>-<n>.svg
  quizzes/<date>-<id>.md              projects/<pid>/{BRIEF.md, submissions, FEEDBACK-n.md}
  journal/<date>.md   inbox/   exports/
```

## 3. Decisions

**D1 Curriculum.** Older repo content, ids verbatim; id pattern relaxed to `^[a-z][a-z0-9]{1,7}_[0-9]{3}$`; `curriculum: {"id":"astrolabe-421","version":3}`. Tier stays the authored 1–3 scale. Claude never opens `data/`; it calls `concept ID` (about 200 tokens), `outline DOMAIN [--module M]`, `search TEXT`, `prereqs ID [--transitive]`. Cross-subject prerequisites gate for real.

**D2 Storage.** JSON snapshot plus monthly JSONL history; no SQLite on the folder (WAL and lock files on a bridged or synced folder are the failure I most expect). 
- Discovery: find `etta-notebook.json` in connected folder roots or one level down; none → ask to create `Etta/`; no folder → trial mode in the sandbox with `"durable": false` in every summary and `export --zip` offered at wrap-up.
- `open` probes write, rename and read-back, and returns `mode: direct|bridge|trial`. Bridge means bash cannot see the folder: Claude copies `data/` to `/tmp/etta-home`, and every mutating command returns `"sync": [paths]` to copy back.
- Write order: append history with fsync, write `state.json.tmp`, copy current to `.bak`, `os.replace`. State carries `schema_version`, `rev`, `seq`, `checksum`.
- Recovery in `open`: bad checksum or parse → `.bak` → newest backup → `rebuild`. `seq` behind history → replay the tail. Conflict-copy siblings → union history by event id, rebuild.
- Dates are local throughout: `settings.tz` via `zoneinfo`, falling back to `utc_offset_minutes`.
- State keys: `settings`, `onboarding`, `seeded[]`, `concepts{id:{mastery_score, ease_factor, interval_days, next_review, last_correct, last_attempt_at, attempt_count, streak_correct, window[[c,t]≤20], errors{pattern:{n,last}}, notes}}`, `xp{total, sources{}}`, `streak{current_streak, longest_streak, last_active_date}`, `minutes{date:n}`, `badges{}`, `projects{}`, `session{concept, explain_rung}`.

**D3 CLI.** Every call takes `--home DIR` and prints one JSON object (`ok`, at most about 2 KB); errors are `{"ok":false,"code":"E_…","fix":"…"}` with exit 2.
```
etta.py selftest | validate | rebuild [--check]
etta.py open | init --goal G --minutes 15|30|45|60 --tz IANA --utc-offset MIN
etta.py session [--brief] | concept ID | outline D | search T | prereqs ID
etta.py lesson start ID | lesson done ID --notes PATH | explain ID [--question T]
etta.py chart --spec FILE --out charts/NAME.svg
etta.py quiz new ID --file F [--mode new|review|retake|placement] | quiz show [QID]
etta.py quiz answer QID --text T | quiz answer --batch F
etta.py quiz grade [--felt easy|ok|hard] [--judgements F]
etta.py quiz amend QUIZ QID --basis key_error|equivalent_answer|ambiguous_prompt|shown_work --reason T [--score S]
etta.py placement skip | project list|start PID|submit PID|record PID --file F
etta.py render | wrap | set KEY VALUE | export [--zip] | import --file F|--sqlite DB|--zip Z [--dry-run]
```

**D4 Quiz protocol.**
- The `quiz-author` agent writes the keyed quiz to a temp file and returns only a count; with no sub-agents Claude authors inline under a behavioural rule.
- `quiz new` validates and repairs (minimum 3, exactly one correct option, type aliases, renumber), shuffles options seeded by `quiz_id`, stores the full quiz in `pending/quiz.json`, and prints only `{id, type, prompt, options[{id,text}]}`.
- `quiz answer` returns only `{next, remaining}`. `quiz grade` refuses until every question has an answer (an explicit "skip" is stored as blank and scores 0).
- Lengths: new 10 (4 level, 2 below, 2 above, 2 transfer), review 5 (2/1/1/1), or 3 when `streak_correct ≥ 3 and ease_factor ≥ 2.5`, retake 5, placement 5.
- One question per turn; widget only for options without math, typed letter otherwise; "sheet mode" shows all questions and takes one batch message.
- Grading is two-phase: first call returns `needs_judgement` (free response, plus fill-in answers that failed only the text fallback); Claude supplies `[{id, score, feedback, error_pattern, equivalent_to?}]`; second call records atomically and writes `quizzes/<date>-<id>.md`.
- `open` reports any pending quiz for resume. Grading deletes it, and its prompt hashes go into `seen_prompts` so a retake must differ.

**D5 Engine.** `settings.engine_profile`: `v2` by default, `exact` reproduces the Rust code.
- (a) `reserve = min(due, max(1, cap//3))`, `new = min(budget, cap − reserve)`; if `due > 2·cap` then `new ≤ 1`. Defaults give 2 new and 1 review. When `new ≥ 2`, the last new slot goes to the lowest-rank unlocked concept outside the frontier subject, or trigonometry starves on the real graph.
- (b) Quality from `s = Σscore/n`: `<0.6` Failed; `0.6–<0.8` Partial (new: ease −0.2, interval `max(1, rha(i·0.5))`, streak 0); `0.8–<1` Good with streak unchanged; `1.0` Good, or Easy when the new streak is 3 or more. `last_correct` updates at `s ≥ 0.8`. Same-day repeats never lengthen the interval.
- (c) Hard replaces a would-be Good when `--felt hard` or at least 2 explain rungs were used that day. Latency is stored as null.
- (d) `tau = max(14·max(ease,1), 4.5·interval_days)`, so a perfect concept reaches 0.8 on its due date. Extra due rule: `eff < 0.8` with any direct dependent not Completed. Only never-attempted concepts can show Locked.
- (e) Anchors `alg_010, alg_025, alg_042, precalc_010, trig_005`. Fewer than 2 correct → `alg_001` at 0.0, nothing seeded. 2–3 → `alg_015` at 0.3, seeding `alg_001..014`. 4 or more → `precalc_001` at 0.5, seeding all 56 algebra concepts plus `trig_001..008` if the trig anchor was right. Seed lists are explicit in `placement.json`, because `precalc_001` has only 13 ancestors on the real graph.
- (f) `consistency = 0` when accuracy is below 0.5. This is monotonic and all four Rust mastery fixtures still pass. Gating caps mastery at 0.79 while the window has fewer than 6 rows.
- (g) Multiple-choice distractors carry `error_pattern`, recorded by the script; wrong fill-in answers get a label in the judgement step. Per-concept tallies feed the three most recent into lessons and into quiz authoring (the app never passed them to quizzes).

**D6 Minutes.** The script sums gaps between consecutive learner events from history timestamps, capped at 5 minutes each (12 inside a lesson). The ring is `min(1, minutes_today/goal)` and is labelled as estimated.

**D7 Gamification.** XP is a ledger keyed by `source`, each granted once: `lesson:<id>` 10, `quiz:<id>` 20, `review:<id>:<date>` 5, `mastered:<id>` 15, `module:<mid>` 50, `domain:<d>` 250, `project:<pid>` 40. Level N costs N×400 XP, so the 12 older titles span the roughly 29.5k XP available ("Astrolabe Virtuoso" becomes "Etta Virtuoso"). The 15 older badges are computed from state, with subject badges extended to all 12. Streak rules as in the app; no freezes.

**D8 Charts.** Keep the `etta-chart` JSON spec. `chart.py` ports the renderer to static SVG with the same constants (640×400, 240 samples, 4× span break, 2nd–98th percentile fit, 8 KB cap, 256 characters, depth 32), with title and description for alt text and dash plus marker per series. `expr.py` serves both grammars: grading (unary minus binds tighter than `^`) and plotting (`-x^2` is `-(x^2)`). No JavaScript, no CDN.

**D9 Projects.** `project start` requires all `required_concepts` at `eff ≥ 0.8` and writes `BRIEF.md`. The learner drops files in the project folder; `submit` snapshots names and sha256; the reviewer agent writes `FEEDBACK-n.md` and a strict JSON `{score 0–100, criteria[], objectives_met[], error_patterns[]}`. A pass at 70 appends one transfer-correct row to each required concept. A fail records patterns only and never touches the schedule (the older app scored every project 0.5 and applied Failed).

**D10 Surfaces.** `render` writes `dashboard.html` (today, goal ring, 12-week streak grid, mastery by subject, curriculum map with ✓ • ○ 🔒 glyphs, 30-day review forecast, recurring error patterns, projects, badges) and a text twin `PROGRESS.md`. Lesson pages are a condensed notebook page of at most 60 lines, not a second copy of the lesson. Quiz reports and the daily journal are script-written.

**D11 Packaging.** Ship the plugin; the inner skill works alone. Commands: `/etta:start`, `/etta:review`, `/etta:quiz`, `/etta:progress`, `/etta:project`, `/etta:import`. One scheduled task at a learner-chosen time with "Require this computer" on: run `open` and `session --brief`, regenerate the dashboard, notify with due count and streak risk, never start a quiz.

**D12 SKILL.md (about 370 lines).** Voice (20), golden rules (25), session start and modes (45), command table (45), today's session (25), lesson (30), explain (15), quiz (50), review (15), remediation (15), projects (15), progress and wrap-up (20), settings and import (15), recovery table (20), degradation matrix (15). No dollar signs in the body. Description:
> Etta is an adaptive tutor that takes an adult learner from algebra through trigonometry, precalculus, calculus, linear algebra, differential equations, mechanics, electromagnetism, thermodynamics and quantum mechanics to astrophysics (421 prerequisite-gated concepts, 38 projects). It teaches lessons, re-explains when the learner is stuck, gives quizzes graded only after the whole quiz is submitted, schedules spaced reviews, and keeps mastery, streak and XP in an Etta notebook folder on the learner's computer. Use when the user wants to study, learn, practise or review maths or physics with Etta, says "teach me", "quiz me", "today's session", "what's due", "I don't get it", "show my progress" or "start a project", asks to continue or import Etta or Astrolabe progress, or a scheduled Etta review runs. Not for one-off homework answers with no tutoring or tracking.

**D13 Pedagogy.**
- Ladder: `textbook → analogy → visual → socratic → scaffold`. `explain` returns the rung and, at scaffold, the weakest prerequisite; it takes the learner's real question.
- Reinforcement: a quiz under 0.8 offers a lesson built from that quiz's mistakes, then a 5-question retake, at most 2 rounds a day.
- Struggle: `attempt_count ≥ 3 and mastery < 0.3 and streak_correct == 0` makes `concept` return `remediate[]` and the session lead with it.
- Review mode is wired: notebook page, then a recorded quiz tuned by ease and streak.
- `quiz amend` appends an event and replays that quiz from its stored `before` snapshot; `ambiguous_prompt` voids the question; `shown_work` re-scores from a photo in `inbox/`.

**D14 Import and export.**
- `--sqlite astrolabe.db`: ids match; copy to `/tmp`, open read-only, carry schedule columns and the last 20 `quiz_answers` per concept.
- `--file etta-export-*.json`: ids do not map; match on (subject, title), 71 pairs; seed the rest by per-subject completion fraction; XP as one `import:etta-v1` entry.
- Always `--dry-run` first. Export is version 2: the app shape plus `streak`, `seeded`, `onboarding`, `badges`, `curriculum`.

**D15 Tests.**
- `selftest` carries every Rust fixture (including `grow(5, 2.5) = 13` and `-2^2 = 4`).
- Unit tests: `rebuild --check` equals state; mastery monotonic over every window up to 20; XP exactly once under replay; crash between append and replace; golden SVG.
- A 180-day simulated learner compares both profiles.
- Evals on three models: no folder connected; "was q3 right?" mid-quiz; resume in a new session; five "I don't get it"; retake differs; corrupt state; never reads `data/`; challenge the key; scheduled run from a fresh context.

## 4. One day

1. "Let's study." Claude finds the marker and runs `open` → mode, streak 6 (at risk), 4 due, no pending quiz, session `[alg_029 new, alg_015 review, alg_024 new]`. Claude shows the session block.
2. `concept alg_029`, `lesson start alg_029`. Claude teaches; `chart --spec … --out charts/alg_029-1.svg`.
3. "I don't get it" → `explain alg_029` → rung 2, analogy.
4. "Ready." Claude writes the notebook page; `lesson done alg_029 --notes lessons/algebra/alg_029-rules-of-exponents.md` → 10 XP.
5. `quiz-author` writes the quiz; `quiz new alg_029 --file /tmp/q.json` → ten redacted questions.
6. Ten turns of `quiz answer qN --text …`, with no feedback.
7. "How did that feel?" → `quiz grade --felt ok` → `needs_judgement` for q7 and q9 → `quiz grade --judgements /tmp/j.json` → 8/10, Good, next review in 6 days, 20 XP, report path. Claude walks through the review.
8. Review: `concept alg_015`, `quiz new alg_015 --mode review --file …`, five answers, `quiz grade`.
9. `wrap` → 31 minutes, streak 7, journal, dashboard, backup, tomorrow's due count.

## 5. Risks

1. **Scripts cannot see the folder, or bridge copies are missed.** Detect with the probe in `open` and a `rev`/`seq` mismatch at the next open.
2. **Key leaks** through the tutoring context or an expanded tool call when no sub-agent is available. Detect with evals that search pre-grade assistant text for key fields.
3. **Sync conflicts** from iCloud, Dropbox or two devices. Detect by scanning for conflict-copy siblings and comparing `device` and `seq`.
4. **The v2 engine shifts dynamics**: the gatekeeper rule could flood reviews, and the `tau` change could make mastery sticky. Detect with the simulation, plus review share and re-lock count on the dashboard.
5. **Weight and latency**: a 10-question quiz is about 13 tool calls, and math or widget rendering is unverified. Detect with tool-call counts in evals and a first-run render check stored as `settings.math: latex|plain`.

Decision for the main session: whether to accept the five engine changes in D5 as the default, or ship `exact` as default and offer `v2` as an opt-in. I designed for `v2` because the starvation and one-wrong-answer behaviours are the ones a learner would notice first.