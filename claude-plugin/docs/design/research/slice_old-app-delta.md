Paths: `OLD` = /home/user/etta_app (Astrolabe), `NEW` = /home/user/etta_app_update. `T` = OLD/src-tauri/src. Nothing came from memory (index empty). Read-only; no files changed.

**Recency (git log):** OLD has 98 commits, 2026-03-10 to 2026-03-13. NEW has 27 commits, 2026-06-11 to 2026-07-03. NEW is newer by about 3.5 months.

**Canonical source: split it.**
- **Logic from NEW.** Its module headers and constants show it fixes the OLD audit findings: rolling window of 20, live transfer term, decay-adjusted gating, SM-2 second step of 6 days, 60-day forced review, `grading/math_eq.rs`, placement quiz. I skimmed headers and constants only, not the bodies.
- **Curriculum data from OLD.** NEW's curriculum is placeholder text: all 402 concepts have templated objectives ("State the precise definition behind X") and only 10 distinct `error_patterns` tuples exist. OLD has 421 concepts, each with 3 unique objectives and about 4 concept-specific error patterns, plus 38 projects.
- **IDs do not line up.** Prefixes differ (OLD `calc1_/mech_/linalg_/precalc_/astro_/diffeq_/thermo_`; NEW `svc_/cm_/lin_/prec_/astr_/de_/thm_`). Even `alg_NNN` numbers name different concepts, and only 71 (domain, title) pairs match. Take the OLD data wholesale and re-pick NEW's placement anchors (`alg_013`, `alg_017`, `alg_024`, `prec_001`, `trig_007`).

## What it does (behavior a learner would notice)
- **Daily session:** up to 10 due reviews and 3 new concepts, interleaved, about 10 minutes per concept.
- **Per concept:** lesson (hook, explanation, 2+ worked examples, pitfalls, connection), then a 10-question quiz (multiple choice, fill-in-blank, free response).
- **Explain again:** "I don't get it" cycles explanation strategies.
- **Per wrong answer:** "explain my mistake"; "none of these are correct" challenge on multiple choice; re-grade with uploaded handwritten work.
- **Remediation:** a quiz under 80% offers reinforcement. It routes to weak prerequisites first, then a fresh lesson and quiz built around the learner's actual mistakes.
- **Old-only surfaces:** project file submissions with rubric-style feedback, self-placement diagnostic, d3 skill tree, review forecast, science journal (list of submissions), mastery-over-time chart, math symbol keyboard, step-reveal worked examples, quiz timer, XP/levels/badges/streak/freeze, daily goal ring.

## Essential logic to port
- **Concept state** (`T/db/init.rs:25-42`): `mastery_score` 0–1 (default 0), `ease_factor` 2.5 (1.3–3.5), `interval_days` 1 (1–180), `next_review`, `last_correct`, `last_latency_ms`, `attempt_count`, `streak_correct`. Static fields: `id, domain, module, title, prerequisites[], learning_objectives[], difficulty_tier, error_patterns[]`.
- **Mastery as actually run** (`T/commands/quiz_cmds.rs:375-389`): `w = min(1/(attempt_count+1), 0.35)`; `ema = old*(1-w) + correct01*w`; streak floors 3→0.82, 4→0.92, ≥5→1.0; `mastery = max(ema, floor)`. The 0.50/0.25/0.25 composite (`T/engine/mastery.rs:2-4`) is fed one attempt, so it collapses to 0 or 1.
- **SM-2** (`T/engine/spaced_rep.rs:23-27, 44-63, 77-95`):
  - Classify: wrong→Failed; streak ≥3→Easy; latency >30 000 ms→Hard; else Good.
  - Failed: ease −0.2, interval 1. Hard: ease −0.2 then interval×ease. Good: interval×ease. Easy: ease +0.1 then interval×ease.
  - Clamps: ease 1.3–3.5, interval ≤180 days.
- **Review eligibility:** due if `next_review <= today`; skipped if mastery <0.3; if mastery ≥0.95, silently rescheduled as Easy with interval ≥30 days (`spaced_rep.rs:100-120`, `T/engine/session_builder.rs:46-67`).
- **Decay** (`T/engine/decay.rs:9-22`): `m·exp(−(0.1/ease)·days_since_last_correct)`. Display only in OLD. NEW uses `exp(−days/(14·ease))` and gates on it.
- **Unlocking** (`T/db/concepts.rs`, `get_unlocked_new_concepts`): threshold 0.8. Only intra-domain prerequisites are enforced; domain entry concepts are always open.
- **Session** (`session_builder.rs:20-22, 73-119`): reviews limited to the current domain (started modules only) plus the most recently completed domain. Recent means `last_correct` within 7 days.
- **Interleave** (`T/engine/interleave.rs:5-7, 79-108`): 20% new, 30% recent, 50% review; repeating pattern review, recent, review, new.
- **Struggle** (`T/engine/struggle.rs:4-6, 25-47`): `attempt_count ≥ 3 && mastery < 0.3 && streak_correct == 0`; revisit prerequisites with mastery <0.8.
- **Reinforcement loop** (OLD/src/routes/Quiz.tsx:117-160, 274; QuizShell.tsx:217, 328): passing score 80%, at most 2 rounds. Mistakes are passed as `Question / Student answered / Correct answer / Why wrong` (Quiz.tsx:39-46).
- **Explanation ladder** (`T/commands/ai_cmds.rs:339-356`): `default, analogy, visual (ASCII/tables), step_by_step, basics_review`, indexed by `attempt % 5`. NEW's prompt uses `textbook|analogy|socratic|scaffold`.
- **Grading** (`quiz_cmds.rs:296-354`):
  - Multiple choice: option-id equality.
  - Fill-in-blank: trimmed, case-insensitive, or numeric within `max(1% relative, 0.01 absolute)`; correct only if every blank matches.
  - Free response: rubric-graded to `{correct, score 0–1}`; 5000-character cap.
- **Mastery bands** <0.3, 0.3–0.6, >0.6 drive lesson depth and quiz difficulty (`T/db/content_cache.rs:20-23`; prompt lines 30-33, 98-101).
- **Quiz spec** (OLD/src-tauri/resources/tutor_prompt.txt:86-110): 10 questions as 4 at level, 2 below, 2 stretch, 2 transfer; at least 2 question types; distractors built from `error_patterns`.
- **Projects:** 38 defined in the domain JSONs as `{id, title, description, required_concepts[], learning_objectives[]}` (4 in algebra and astrophysics, 3 elsewhere). Evaluate mode gives Summary, Strengths, Improvements, Correctness, Score 0–100, Next Steps (prompt lines 121-132). Pass is score ≥0.7; counted as a transfer attempt (`T/commands/project_cmds.rs:175-181`).
- **Gamification** (`T/commands/gamification_cmds.rs`): XP 1 for concept started, 2 mastered, 5 module, 25 domain, each once (408-411); level N costs N×100 XP (87-102); 15 badges (350-367); streak +1 only if last active was yesterday (256-272).
- **Diagnostic** (OLD/src/routes/Diagnostic.tsx:139-144, ~210-250): probes at 0/30/60/90% of each domain; skill probes weigh 2×; self-report "seen it" earns 0.3.

**Worth carrying into a skill:**
- Struggle detection with prerequisite remediation and the mistake-targeted reinforcement loop.
- Explanation strategy ladder.
- OLD's error patterns and objectives.
- Projects (Cowork handles file uploads natively).
- Interleaving and review scoping.
- Expert auto-reschedule and the 0.3 review floor.
- Review forecast, as a short text list.
- "Challenge the answer key" and re-grade.
- Milestone-based XP and streak, optional and tiny.

## Safe to drop in a skill
- **API plumbing:** client, keychain, `rate_limit.rs`, `cache_integrity.rs`, content cache and band invalidation, `extract_mode_prompt`, token budgets, model escalation (Sonnet→Opus), `xml_escape`, `file_handler.rs` (25 MB and MIME checks). Claude is the tutor and reads files itself.
- **UI:** math keyboard, KaTeX utilities, skill tree (d3, about 500 KB), quiz timer, daily goal ring, XP popups, step-reveal component, offline banner. Claude renders math and can reveal steps conversationally.
- **Stores:** `mastery_snapshots`, `lesson_views`, `xp_events`. One JSON state file plus an append-only attempts log replaces them.
- **Latency-based signals** (30 s "Hard", `last_latency_ms`): not measurable in chat. Replace with self-rated difficulty or hint usage.
- **Levels, titles, badges, freeze:** low value, and freeze is non-functional in OLD.
- **Prompt rules tied to the app:** the "LaTeX plus plain-text duplicate" rule (a renderer workaround), JSON-only quiz output, "responses must be self-contained" (a skill wants conversation continuity), and NEW's `etta-chart` grammar (app-specific renderer).

## Gotchas / invariants the port must keep
- **Ordering:** concepts load `ORDER BY domain, module, title` (`concepts.rs:83`), which is alphabetical. "Next new concept" and diagnostic probe positions therefore ignore curriculum order. Port with explicit module `order` plus concept sequence.
- **Project scoring bug:** evaluate mode returns Markdown but `parse_project_score` expects JSON (`project_cmds.rs:253-275`). Every project scores 0.5, counts as failed, resets the streak and applies SM-2 Failed. The `projects` JSON is never loaded; the Project view lists submissions.
- **Dead transfer term:** `is_transfer` is hardcoded false (`quiz_cmds.rs:366`), and partial-credit scores never reach mastery (binary only).
- **Diagnostic is mostly self-report:** 5 of 10 hardcoded probes use IDs that don't exist (`pre_/svc_/la_/cm_`). It writes no mastery and auto-enrolls in the lowest-scoring domain, likely an advanced one. Use NEW's placement instead.
- **Streak:** only updates through the frontend `award_xp`; `streak_freeze_active` is never read.
- **Gating in OLD is raw, not decayed, and intra-domain only;** there are 177 cross-domain prerequisite edges. Decide policy deliberately.
- **README promises not implemented in OLD:** monthly milestone review, 60-day resurfacing, re-entry below 0.6. NEW has constants for the last two.
- **Keep:** the free-response grader failure fallback (0.5, not punitive); never reveal the answer key before grading; fill-in-blank only for single-form answers; state precision in the prompt; DAG validation (`T/curriculum/graph.rs:83`).
- **Audit themes** (OLD/audit-reports/learning-quality-audit.md):
  - No statistics/probability domain (flagged critical); no PDEs or complex analysis.
  - Prerequisite chains of 200+ concepts, so pacing caps matter.
  - Single-attempt EMA is slow after many attempts.
  - No per-learner error-pattern tracking.
  - Prerequisite mastery is not given to the tutor.
- **Bloat audit:** the stateless prompt was the good part; unbounded logs were the risk. Cap the skill's attempt log.
- **Prompt differences, old to new:**
  - Persona renamed Astrolabe→Etta.
  - `evaluate` mode and the handwritten-work fairness line removed.
  - `<strategy>` tag added to explain mode.
  - Visualizations section added (`etta-chart`, pipe tables).
  - LaTeX right/wrong examples trimmed.
  - Everything else is identical.

## Open questions
1. Confirm OLD curriculum as the data source (421 concepts, 122 modules, about 424 KB, too big for SKILL.md, so per-domain reference files). Or regenerate NEW's 402-concept, 52-module structure with real objectives?
2. Mastery model: NEW's window-20 composite, or OLD's EMA with streak floors (reaches 0.8 in 3 straight correct answers, which suits chat-length sessions)?
3. Should cross-domain prerequisites gate, or keep "start any domain"?
4. Where does learner state persist in Cowork (workspace JSON file?), and is one learner assumed?
5. Keep projects in v1 of the skill? NEW deferred them.
6. Keep any gamification beyond streak and milestone XP?
7. Add a statistics domain?
8. What replaces the latency signal?

Not verified: no tests run; security and UI/UX audits read at heading level only (they concern Tauri and UI, not pedagogy).