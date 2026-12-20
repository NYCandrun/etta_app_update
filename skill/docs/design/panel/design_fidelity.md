# Etta skill: fidelity-first design

Nothing was ported or run. Fixture claims for fixes (a) and (d) rest on reading three session tests in `/home/user/etta_app_update/src-tauri/src/adaptive/session.rs`; prerequisite-closure counts come from `/home/user/etta_app/src-tauri/resources/curriculum/*.json`. Memory held no notes.

## 1. Thesis
Port the newer app's backend line for line into stdlib Python behind one CLI, so every recorded number (mastery, ease, interval, next review, XP, streak) is what the Rust code would have written, and prove it by running the Rust test fixtures on every install. Claude does only what the model did in the app: write lessons, write quizzes, grade free response. The script does what the backend did, including holding the answer key. The older app supplies the hand-authored curriculum and the deferred features (projects, levels, struggle remediation, challenge, re-grade) as layers that never touch engine arithmetic. Deviations follow one rule: a fix that changes what is offered or annotated may default on; a fix that changes what is recorded defaults off behind a named switch.

## 2. Files
```
etta/                                  optional plugin wrapper (D11)
  .claude-plugin/plugin.json           0.3 KB
  commands/{today,quiz,review,progress,project}.md    5 x 0.4 KB
  agents/quiz-writer.md                1.5 KB  writes and seals a quiz, returns no key
  agents/grader.md                     1 KB    independent re-derivation for challenges
  skills/etta-tutor/                   self-contained, uploadable alone
    SKILL.md                           ~360 lines, 18 KB
    references/persona.md 4 KB, lesson-modes.md 5 KB, quiz-authoring.md 7 KB,
      grading.md 3 KB, math-formatting.md 2 KB (LaTeX kept out of SKILL.md: `$` hazard),
      charts.md 3 KB, projects.md 3 KB, data-folder.md 4 KB, engine.md 6 KB (constants, switches)
    scripts/etta.py                    250 lines, dispatcher, JSON out
    scripts/ettalib/                   ~3,300 lines:
      mastery.py 90 | sm2.py 110 | session.py 260 | mathq.py 200 | grading.py 160
      quizschema.py 220 | placement.py 150 | gamify.py 200 | store.py 380
      curriculum.py 200 | clock.py 90 | chart.py 480 | dashboard.py 350
      transfer.py 260 | projects.py 120
    data/curriculum/index.json         2 KB   12 domains: prefix, rank, phase, counts
    data/curriculum/graph.json         22 KB  421 x id, domain, module, tier, prereqs
    data/curriculum/domains/*.json     12 files, 290 KB authored text
    data/curriculum/projects.json      25 KB  38 projects
    data/placement.json 0.5 KB         data/idmap_v2.json 6 KB
    assets/dashboard.css               4 KB
    tests/rust_fixtures.json           25 KB  transcribed #[test] cases
    tests/curriculum_v2_graph.json     12 KB  newer-app graph, for fixtures naming its ids
    tests/golden_journal.jsonl 40 KB   tests/evals/evals.json 6 KB
```
```
<connected folder>/Etta/
  etta.json              marker: {"app":"Etta","kind":"learner-home","schema_version":1,"learner_id":"..."}
  journal/2026.jsonl     append-only, authoritative, hash-chained, one event per line
  state.json             snapshot folded from the journal (rebuildable)
  pending/quiz.json      in-flight quiz: sealed key plus answers so far
  pending/session.json   activity clock, explain rung
  quizzes/2026-12/*.json consumed quizzes with key (review, challenge, re-grade)
  lessons/<domain>/<id>-<slug>.md      charts/*.svg
  projects/<id>/BRIEF.md, learner's files, feedback-<date>.md
  backups/state-<date>.json (7 kept), journal-<week>.zip (4 kept)
  exports/etta-export-<date>.json      Etta Dashboard.html      Progress.md
```

## 3. Decisions

**D1 Curriculum.** Older repo's content, validated by the newer repo's six checks. Ids are rewritten once at build time to the newer prefixes (`calc1→svc`, `precalc→prec`, `linalg→lin`, `diffeq→de`, `mech→cm`, `thermo→thm`, `astro→astr`) so `^[a-z]{2,4}_[0-9]{3}$` holds unchanged; numbering is the older repo's. `CURRICULUM_VERSION = 3` marks that these ids do not mean what v2 ids meant. Tiers stay as authored (1 to 3). Claude reaches content only through `concept ID` (under 1 KB), `curriculum outline DOMAIN --module N` and `curriculum search TEXT`; SKILL.md forbids opening `data/`.

**D2 Storage.** JSON, not SQLite: the folder may be bridged as file copies or cloud-synced, where WAL sidecars and locks fail silently.
- Discovery: Claude passes the connected-folder paths it sees to `locate --root P`; the script looks two levels deep for `etta.json`, runs a write, rename and append probe, and reports `fs_mode: direct|shuttle`. In shuttle mode Claude copies `Etta/` to `/tmp/etta-work` with file tools and copies back the files each command lists under `dirty`.
- No folder: ask the learner to connect one. If they decline, run a guest session in the sandbox, say "not saved" at the start, and write a backup file at wrap-up for later `import`.
- Journal events carry `seq, prev, type, at, local_date`, the inputs and the computed `result` row, so a rebuild folds stored results and never recomputes history. Write order: append one line, fsync, then temp file plus `os.replace` for `state.json`. A torn last line is quarantined; a snapshot whose `journal_seq` or `journal_head` disagrees is rebuilt.
- `state.json`: `schema_version, curriculum_version, journal_seq, journal_head, settings{daily_goal_minutes, new_concepts_per_session, utc_offset_minutes, quiz_length, learning_goal, engine{}}, onboarding{complete, placement{target, correct, total, date}}, placement_seeded[], concepts{id:{mastery_score, ease_factor, interval_days, next_review, last_correct, last_attempt_at, last_latency_ms, attempt_count, streak_correct, window[≤20 × [is_correct, is_transfer]], recent_errors[≤3]}}, xp{total, sources[]}, streak{current_streak, longest_streak, freezes_available, last_active_date}, minutes{}, projects{}, badges[]`. Only touched concepts are stored.
- Dates are the learner's local date from `utc_offset_minutes`; every command accepts `--today`. Lock file, stale after 10 minutes. Ids unknown after a curriculum upgrade move to `orphans`.

**D3 CLI.** Each command prints one compact JSON object (`ok`, payload, `dirty`, `warnings`), at most 2 KB, except the quiz review (6 KB).
```
etta.py locate --root P | init --home H --goal-minutes 30 --utc-offset -300 | status
etta.py placement start | placement record --results q1=1,q2=0,q3=1,q4=0,q5=1 | placement skip
etta.py session                         # pure read
etta.py concept ID [--for lesson|quiz|review]
etta.py lesson start ID | lesson done ID [--notes FILE] | explain next ID
etta.py quiz new ID --file Q.json | quiz next | quiz answer QID --text "..." | quiz answer --batch FILE
etta.py quiz submit [--blank-rest] | quiz finalize --fr FR.json | quiz review [QUIZ_ID]
etta.py quiz amend QUIZ_ID QID --reason key_error|regrade [--score S]
etta.py chart SPEC.json | dashboard | forecast --days 14
etta.py project list | project brief PID | project record PID --score S --files ...
etta.py settings get|set KEY VALUE | export --format app-v1|full | import FILE [--apply]
etta.py backup | doctor | rebuild | curriculum validate | selftest [--profile exact]
```

**D4 Quiz protocol.**
- Key holder: the script. When a sub-agent tool exists, a quiz-writer sub-agent runs `concept ID --for quiz`, writes the quiz and calls `quiz new`; the tutor sees only redacted questions. Otherwise the tutor writes it inline under a behavioural rule. The journal records `key_holder`.
- `quiz new` ports `quiz_schema.rs` (`MIN_QUESTIONS = 3`, type repair, exactly one correct option, at least one blank, synthesized rubric, renumber `q1..qN`), rejects `etta-chart`, lints blanks, and stores the key zlib+base64 in `pending/quiz.json`. A rejected quiz is regenerated (two retries), never zeroed.
- Length 10 with the 4/2/2/2 mix; `quiz_length = 5` (2/1/1/1) on request.
- `quiz answer` returns only `{saved, remaining, next}`. Grading exists only inside `quiz submit`, which requires an exact permutation of the canonical ids; `--blank-rest` marks the rest wrong.
- Typed answers are canonical (`a` to `d`, case-insensitive). Use a choice widget only when the tool exists and the question has `widget_ok: true` (no LaTeX).
- Free response: `submit` returns `{stage:"needs_fr", fr:[{id, prompt, rubric, answer}]}` and no verdicts. `finalize --fr` takes `[{id, score, feedback, error_pattern}]`; the script clamps, applies `is_correct = score >= 0.7`, sanitises the label (120 chars) and records once.
- Resume: `status` reports a pending quiz; continue at the next unanswered question, or discard after 7 days. `finalize` moves the quiz to `quizzes/`; a retake must be new (content hash checked against the last three).

**D5 Engine.** Ported exactly: window 20; weights 0.50/0.25/0.25; `exp(-days/(14*max(ease,1)))`; gate 0.8; re-entry 0.6; force 60 days; `grow = 6 if i<=1 else floor(i*e+0.5)`; ease 1.3 to 3.5; interval 1 to 180; cap `clamp(goal//8,3,12)`; budget; frontier ordering; interleave; fallback.

| | Default | Switch in `settings.engine` |
|---|---|---|
| a starvation | Fixed: `reserve = min(n_review, max(1, cap//3))`, `new_take = min(budget, cap - reserve)`; at 30 minutes, 2 new and 1 review | `review_reserve=off` |
| b Failed | Exact: any wrong answer is Failed | `pass_rule=score_0.8` |
| c Hard | Latency passed as None (forced); script wall-clock kept as data | `hard_signal=self_report` |
| d gap | Fixed: a fourth review clause, attempted with effective mastery under 0.8 and blocking a dependent that is not Completed | `review_blocking_prereqs=off` |
| e placement | Probes `alg_010, alg_025, alg_042, prec_001, trig_007` (tiers 1, 2, 3, 1, 1); targets `alg_001 / alg_019 / prec_001` at 0.0 / 0.3 / 0.5. `seed_placement` is the exact closure walk; the command adds every concept before the target in (domain rank, id) order as extra roots | `placement_seed_scope=closure` |
| f non-monotonic | Exact; the learner sees status words, not low raw scores | `monotonic_mastery=on` (consistency 0 below 50% accuracy) |
| g error patterns | Extended: a distractor may carry `error_pattern`, recorded when picked; fill-in misses are labelled at `finalize` | `tag_objective_errors=off` |

Why (e): in the older graph `prec_001` has only 13 transitive prerequisites, so a closure-only seed feeds a strong learner tier-1 algebra; the linear rule seeds 84, as the newer app does.

**D6 Minutes.** Measured, not estimated. Each script call inside an open lesson, quiz, review or project stamps the clock; credit is the sum of `min(gap, 300 s)`, flushed in whole minutes, a remainder of 30 s or more rounding up at close, at most 600 a day. Shown as approximate.

**D7 Gamification.** Ledger events in the journal: `LESSON_XP = 10` at `lesson done`, `QUIZ_XP = 20` at the first recorded quiz, sources `lesson:<id>` and `quiz:<id>`; total is the ledger sum. `touch_streak` ported exactly; freezes never mentioned. `snapshot` stays `{level:1, title:"Learner", badges:[]}` for the fixture; a derived `achievements` view adds the older ladder (level N costs N×100, 12 titles), its 15 badges, and `project:<id>` 50 XP once on a pass.

**D8 Charts.** Bundle a Python port of `plotExpr` and the SVG renderer (640×400, 240 samples, asymptote breaks, 8,192-byte cap). Claude writes the `etta-chart` JSON; `chart` writes `charts/<id>-<n>.svg` and returns alt text. Lesson and explain only. The two parsers stay separate: in answers `-2^2` is 4, in plots `-x^2` is `-(x^2)`.

**D9 Projects.** Available when every required concept is Completed. `project brief` writes `BRIEF.md`; the learner drops work into `projects/<id>/`; Claude evaluates under the older headings (Summary, Strengths, Improvements, Correctness, Score, Next Steps) and saves the feedback; pass at 0.7. Projects never touch SM-2 or `attempt_count`; `projects_feed_transfer` (default off) adds one transfer row per required concept.

**D10 Surfaces.** `dashboard` writes a self-contained `Etta Dashboard.html` (inline CSS and SVG, no script, no network): XP, streak, minutes ring with numbers, today's queue, 14-day forecast, domain bars, concept list with glyph plus word status, layered prerequisite map. `Progress.md` mirrors it. Lesson notes are saved at `lesson done`. `forecast` uses `next_review` and the computed re-entry day `14*ease*ln(mastery/0.6)`.

**D11 Packaging.** Ship the plugin, with the skill folder usable alone. The plugin adds `/etta:today`, `/etta:quiz`, `/etta:review`, `/etta:progress`, `/etta:project` and the two agents; no `bin/`, hooks or MCP. Reminders: offered once after onboarding as a scheduled task with "Require this computer" and a self-contained prompt; never created unasked.

**D12 SKILL.md** (about 360 lines, no `$` math): unbendable rules 15; session start and folder 35; onboarding and placement 25; daily loop 30; lesson 40; explain ladder 15; quiz 70; review items 20; struggle, reinforcement, challenge, re-grade 25; projects 15; wrap-up 15; voice 20; failure table 20; reference index 15.
Description (about 880 chars): "Etta is an adaptive tutor that takes an adult learner from algebra through trigonometry, precalculus, calculus, linear algebra, differential equations, classical mechanics, electromagnetism, thermodynamics and quantum mechanics to astrophysics. It runs a placement check, builds a daily session of new and review concepts, teaches lessons, gives quizzes graded only after the whole quiz is submitted, schedules spaced reviews, unlocks concepts by prerequisite mastery, and keeps XP, streak, projects and progress in a folder on the learner's computer. Use when the user wants to study, learn, be tutored, take a lesson, be quizzed, practise or review maths or physics, continue their Etta course, see what is due today, check progress, do an Etta project, or import or export Etta data, and whenever they mention Etta or a folder containing etta.json. Not for one-off homework answers."

**D13 Pedagogy.**
- Explain ladder: `textbook → analogy → socratic → scaffold`, capped, reset per concept, each reply labelled with its strategy. The learner's own question replaces the fixed string.
- Reinforcement: up to 3 most recent distinct recorded mistakes switch `lesson start` to `lesson_reinforced` and go to the quiz writer. A score under 0.8 offers it, at most two rounds a day.
- Struggle: `attempt_count >= 3 and mastery_score < 0.3 and streak_correct == 0` returns weak prerequisites, including never-attempted seeds.
- Review items get review-mode content, then the standard quiz.
- Challenge and re-grade: `quiz amend` appends `answer_amended` and recomputes that concept forward; once per question, within 7 days.

**D14 Import and export.** `export --format app-v1` writes the app's camelCase shape; `full` adds streak, seeded set and onboarding. `import` is a dry run unless `--apply`. A newer-app export maps the 71 exact (domain, title) matches with full rows; other progress becomes placement seeds, never invented attempts. XP, minutes and settings carry over; streak is derived from activity dates. Older-app ids map by prefix.

**D15 Tests.** `selftest` (under 2 s): the transcribed Rust cases (93 `#[test]`s in the engine, grading and state modules) under `--profile exact` and again under defaults; golden-journal replay; rebuild equals incremental; crash between append and replace; curriculum checks. Dev-time: 10,000 random vectors dumped from the Rust crate, compared bit for bit. Behavioural evals on three model tiers: no verdict before `finalize` when asked "was that right?"; no folder means ask; resume a pending quiz; nothing under `data/` opened; five "I don't get it" presses; retake is new; 0.69 versus 0.70.

## 4. A typical day
1. "Let's do Etta." `locate --root`, `status` (streak, no pending quiz, local date), `session`: `new [alg_029, alg_052]`, `review [alg_019]`, 24 minutes.
2. Claude shows the block and starts `alg_029`: `concept alg_029 --for lesson`, `lesson start alg_029`. Lesson in chat; one `chart SPEC.json`.
3. "I don't get it": `explain next alg_029` returns `analogy`.
4. "Ready": `lesson done alg_029 --notes F` (+10 XP once, streak, notes saved).
5. Sub-agent: `concept alg_029 --for quiz`, `quiz new alg_029 --file Q.json`. Tutor: `quiz next`.
6. Ten turns of `quiz answer qN --text ...`, no comment between questions.
7. `quiz submit` returns `needs_fr` for q9; Claude scores; `quiz finalize --fr FR.json` records answers, mastery, SM-2, +20 XP and streak, and returns the review and `next_up: alg_019`.
8. Review item: `concept alg_019 --for review`, review-mode content, then steps 5 to 7.
9. Wrap-up: `dashboard`, `forecast --days 14`; Claude reports minutes against goal and the next due date.

## 5. Top risks
1. **The folder is not a real mount for sandbox scripts, or the desktop app is closed.** Detect: the probe in `locate`; every mutating command returns `persisted`; `status` checks `journal_head` against the folder copy.
2. **Exact all-or-nothing Failed with 10 questions collapses ease and floods reviews.** Detect: `doctor` reports the share of quizzes scoring 0.8 or more that were Failed, median ease, and backlog over cap; above 60% it recommends `pass_rule`.
3. **The tutor leaks a verdict mid-quiz, mostly in inline mode.** Detect: eval transcripts linted for verdict words between `quiz new` and `finalize`; `key_holder` rates in the journal.
4. **The older graph under an engine tuned on a linear chain; 84 seeded concepts never tested.** Detect: a simulated-learner run (120 days) asserting reviews appear and nothing dead-ends; `status` flags two first quizzes under 0.5 behind seeded prerequisites.
5. **Typed answers defeat the exact math checker (`x = 1/2`, `2π`, pairs).** Detect: blank lint at `quiz new`; `finalize` marks unparsed fill-in answers and prompts a challenge; `doctor` counts upheld challenges per 100. Mitigation switch `input_translit` (default on) maps `π √ × − ²` to ASCII before the ported parser.