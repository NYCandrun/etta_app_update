Slice: product-level design intent. Source: `/home/user/etta_app_update/README.md` (all 984 lines read; cited as `R:line`), plus `/home/user/etta_app_update/Makefile` and `/home/user/etta_app_update/package.json`. Everything below is README-stated intent; I did not check it against the Rust source. No memory notes were used.

## What it does (behaviour a learner would notice)
- Adult learner goes from algebra to astrophysics; all lessons and quizzes are generated on demand, all state is local, no accounts (R:3-11).
- First run: onboarding (learning goal, daily goal 15/30/45/60 min, theme) → 5-question placement or skip → dashboard → session → lesson/quiz (R:680-689).
- Dashboard shows "Today's session" (new + due reviews, interleaved, with a time estimate), a daily-goal ring, "Continue where you left off: {title}", and a browsable concept list with Completed / In progress / Available / Locked (R:762-776).
- Lessons have an "I don't get it" explain path (conversational) and a "Ready for quiz" step (R:883-884, 365).
- Quizzes advance with "Next" / "Finish quiz" and show no per-question correctness; the full review (score, correct answers, feedback) appears only after submit, then "Next up: {title}" (R:129-132, 531-536).
- Lessons are re-pitched around the learner's real detected mistakes (R:355-360).

## Essential logic to port
- **Quiz schema**: exactly three types: `multiple_choice` (`options[].isCorrect`), `fill_in_blank` (`blanks[]`), `free_response` (`rubric`). A stray `short_answer`/`open_ended`/`essay` is repaired to `free_response` with a synthesized rubric; an unknown type is rejected, never auto-zeroed. Fewer than 3 questions is rejected. Ids are renumbered `q1..qN`. Each question carries `is_transfer` (R:387-390, 474-498, 548-550).
- **Grading** (R:372-385, 500-536):
  - MC: chosen option id vs canonical.
  - Fill-in: mathematical equivalence (`1/2 == 0.5 == 0.50`, `sqrt(2)/2 == 1/sqrt(2)`).
  - Free response: model graded against the rubric, returning `{score, feedback, error_pattern}` with score clamped to 0.0..=1.0.
  - The submission must be an exact permutation of the canonical ids; the denominator is the canonical count.
  - Persisted per answer: `question_type, user_answer, is_correct, score, is_transfer, error_pattern_detected, latency_ms`.
- **Mastery** (R:540-552): window of the last 20 attempts, `0.50·accuracy + 0.25·consistency + 0.25·transfer`. Consistency is `1 − variance/0.25`. Transfer falls back to overall accuracy when there are no transfer attempts.
- **SM-2** (R:558-570):
  - Ease starts at 2.5; Easy +0.1, Hard/Fail −0.2; floor 1.3, cap 3.5.
  - Intervals 1d → 6d → ×ease, capped at 180d.
  - Force review after 60 days unreviewed; re-entry to the active queue when mastery < 0.6.
  - Slow threshold is 20s at tier 1, +10s per tier.
  - Quality comes from overall correctness, correct-streak ≥3 (Easy), and the slowest answer's latency.
- **Decay and gating** (R:577-589): `effective = mastery · exp(−days/(14·ease))`. A concept unlocks only when every prerequisite has `effective_mastery ≥ 0.8`. The clock runs from the later of `last_correct` and the latest attempt. No decay while `attempt_count == 0`.
- **Session builder** (R:593-613):
  - Pure read, never writes.
  - Queue size `clamp(dailyGoalMinutes/8, 3, 12)`.
  - New-concept count is `new_concepts_per_session` (1–10), +1 per extra 15 min over the 15-min floor.
  - New concepts are ordered frontier-first: highest-phase domain already touched, then phase, then id.
  - Reviews are ordered by relation to today's new domain, then lowest effective mastery.
  - New and review are interleaved; the fallback never presents a completed concept as new.
- **Placement** (R:693-738):
  - 5 questions: three algebra (tiers 1→3), one light precalc, one light trig.
  - Correct `<2` → `alg_001`, `2–3` → `alg_017`, `≥4` → `prec_001`; seed mastery 0.0 / 0.3 / 0.5.
  - Transitive prerequisites are seeded as mastered, recorded in `__placement_seeded`, with `next_review` +60d; exempt from decay and from both queues until attempted; shown as Completed.
  - The target keeps `attempt_count = 0`.
  - Skip seeds only the cold-start base.
- **XP, streak, goal** (R:617-649):
  - `xp_events` ledger with `source` and `description`; total is `SUM(amount)`. Markers `lesson:<id>` and `quiz:<id>` give at most two grants per concept.
  - Level is a fixed placeholder `{level:1,title:"Learner"}` with `badges: []`.
  - Streak under `__streak_state` advances at most once per day on a recorded quiz, lesson XP, or nonzero minutes. A 1-day gap continues it, a larger gap resets to 1, a negative gap is a no-op. Freezes are never granted.
  - The ring shows real `minutesToday/goal`.
- **Settings** (R:264-272): `daily_goal_minutes` ∈ {15,30,45,60}, `new_concepts_per_session` 1–10, `theme`, `base_model`, `notifications_enabled`.
- **Curriculum** (R:411-457):
  - 402 concepts, 12 domains, tiers 1–5; ids match `^[a-z]{2,4}_[0-9]{3}$`; `CURRICULUM_VERSION` 2.
  - Each concept has `learning_objectives`, `error_patterns`, `difficulty_tier`.
  - Hard validation: unique ids, resolvable prerequisites, acyclic, non-empty objectives and patterns.
  - Cross-domain edges anchor on the prerequisite domain's capstone (`trig_001→alg_056`, `qm_001→lin_030`, `astr_001→cm_033`).
  - Counts: Alg 56, Trig 28, Precalc 25, SVCalc 43, MVCalc 33, LinAlg 30, DiffEq 27, CM 33, E&M 26, Thermo 23, QM 31, Astro 47.
- **Content keying** (R:222-239, 346-368): served content must match the current `mastery_band` and `model_version`. Lessons come as `lesson` or `lesson_reinforced` (when recent `error_pattern_detected` rows exist). `explain` is never cached. A quiz is consumed after it is recorded.

**Invariants with the README's rationale**

| Invariant | Rationale |
|---|---|
| Answer key never shown pre-grade (H10) | The client only renders; forging `isCorrect` is structurally impossible (R:100-104, 513-515) |
| Grading is authoritative and deterministic where possible | Correctness never comes from a client flag (R:372-375) |
| Retake regenerates | The review revealed the key (R:234-236, 528-530) |
| Exactly-once XP | Single source of truth; bounds the ledger; no local increments (R:617-623) |
| Gate on decayed mastery ≥ 0.8 | A long-ago "mastered" prerequisite must not unlock dependents (R:580-582) |
| Seeds do not decay | "A gate-opener, not a memory" (R:587-589) |
| Only 5 placement questions | The adaptive engine corrects mis-placement within a few quizzes (R:727-729) |
| Cache keyed by band and model | A band crossing or model switch must not pin stale content (R:229-232) |
| Grading read ignores staleness | The grader must see the exact quiz that was served (R:232-234) |
| Session size clamped 3–12 | A 15-min goal stays meaningful; a returning learner is not buried (R:598-601) |
| Frontier-first ordering | New work continues where the learner actually is (R:602-604) |
| Ring uses real minutes | Never a hardcoded percentage (R:636, 649) |
| Truncated or empty output is never accepted | H20 (R:330-332) |
| Offline: disable actions, do not just warn | Cached lessons stay startable (R:882-898) |

## Safe to drop in a skill (classification of README sections)
**(A) Keep**
- Locked quiz schema; grading rules and flow.
- Mastery formula; SM-2; decay and gating; session builder.
- XP, streak and daily-goal contract.
- First-run flow and placement algorithm, including skip.
- Curriculum data, DAG validation, domain table.
- Typed settings: goal and new-concepts keys only.
- The lesson-reinforcement rule and the "consumed quiz" rule from the cache sections.
- Concept status vocabulary.
- Prompt-injection hygiene for learner input and stored error patterns (R:337-342, 361-365).

**(B) Disappears when Claude is the runtime**
- Routes, HashRouter, OnboardingGate mechanics; Zustand stores; FE/BE contract and round-trip test.
- Design system, tokens, theme.
- Security configuration (CSP, capabilities); Rust crate hygiene.
- SQLite pragmas and mutex; keychain and API key; model picker and Test connection.
- HTTP client, timeouts, retry; streaming Channel and cancel; rate limiting; error-string markers.
- Cache TTL (30d / 7d / 3 entries) and corrupt-row handling.
- KaTeX/DOMPurify renderer; `formatModuleLabel`; static SVG generator.
- FileVault; CI gates, Makefile, platform notes.
- Accessibility and responsive markup; `useOnline` and offline mode; auto-updater; dmg and notarization; performance targets.
- `retryToken` / `retry_persist`; the visible-time study timer.
- Makefile and package.json hold no product logic: only the tsc/eslint/vitest/cargo gates and the `gen:svg` hook.

**(C) Nice-to-have**
- Data export as JSON with no secrets or paths (R:837-855).
- Daily backup, 7 kept (R:254-260): a simple state-file copy would do.
- Curriculum map as a text or artifact view.
- "Continue where you left off" by `lastAttemptAt`.
- Learning goal → suggested daily goal.
- Reserved or unused: `mastery_snapshots`, `submissions`/projects (v1.1+), `reasoning_model`, streak freezes, levels and badges.

## Gotchas / invariants the port must keep
- In a skill, Claude writes the quiz, holds the key and talks to the learner in one context. H10 becomes a behavioural rule plus a script boundary: save the canonical quiz to state before asking, show only redacted questions, grade MC and fill-in with a script, reveal `correctAnswer` and `feedback` only after the whole quiz is submitted.
- A score is always N-of-canonical-N; skipped questions count wrong, and omission cannot inflate it.
- Mastery, SM-2, XP and streak writes must happen atomically with recording a quiz, and "build session" must be read-only.
- Gating must use the decayed value at read time, never the stored `mastery_score`.
- Placement seeds must stay out of decay and out of both queues until first attempted.
- The transfer term must be live: every quiz needs `is_transfer` items, or 25% of mastery silently degenerates to accuracy.
- Onboarding is complete only after place or skip, not after the settings form.
- The streak is idempotent per day and tolerant of clock rollback.
- No copy may promise freezes, levels or badges.
- Sanitize stored error patterns before reusing them in prompts.
- Arithmetic check: Astro's 218 transitive prerequisites equal Alg + Trig + Precalc + SVCalc + MVCalc + CM exactly, so LinAlg, DiffEq, E&M, Thermo and QM are side branches that astrophysics does not require.

## Open questions
- The README does not give: XP amounts, mastery-band boundaries, the "Completed" / "In progress" thresholds, the default `new_concepts_per_session`, the Good/Hard/Fail cutoffs, the goal → suggested-minutes mapping, the lesson-XP trigger, or `math_eq` normalization rules. These need the source (`gamification.rs`, `mastery_calc.rs`, `sm2.rs`, `session.rs`, `grading`).
- Whether `dailyGoalMinutes/8` is integer division. If so, 15 → 3, 30 → 3, 45 → 5, 60 → 7.
- Latency: chat has no reliable `latencyMs`. Either drop the slow-answer downgrade or approximate it from timestamps.
- Study minutes: there is no visible-time timer in Cowork. Options are estimating from timestamps, using ~8 min per concept, or switching the goal to concepts per day.
- Whether the content cache has any role. Offline replay is moot, but persisting the pending quiz is mandatory for grading.
- Where learner state lives in Cowork (JSON vs SQLite file) and whether it persists across sessions.
- The README contradicts itself on `mastery_snapshots`: "nothing writes it" (R:245-247) vs exported as learning-path history (R:843).
- `notifications_enabled` has no described behaviour.

## The 10 behaviours that define "Etta" (ranked)
1. A prerequisite-gated path from algebra to astrophysics over a 402-concept DAG, unlocking at decayed mastery ≥ 0.8.
2. Quizzes graded honestly: key hidden until the full submit, deterministic MC and math-equivalence grading, rubric-graded free response.
3. Composite mastery (accuracy, consistency, transfer) over the last 20 attempts.
4. Spaced review with forgetting: SM-2 plus exponential decay, 60-day force review, re-entry below 0.6.
5. A daily session sized to the time goal, with new and review interleaved, frontier-first.
6. A 5-question placement (or skip) that starts the learner warm without skipping content.
7. Lessons generated per concept from its objectives and error patterns, then reinforced from the learner's own detected mistakes.
8. "I don't get it" conversational re-explanation.
9. A post-quiz review with correct answers and feedback, then "Next up"; retakes get fresh questions.
10. Light gamification: exactly-once XP per lesson and quiz, a daily streak, a daily-goal ring; no fake levels.