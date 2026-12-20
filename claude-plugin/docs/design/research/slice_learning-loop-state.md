Paths are relative to `/home/user/etta_app_update/src-tauri/src/` unless absolute. Read-only; nothing modified. No memory notes existed, so nothing here comes from memory.

## What it does (behaviour a learner would notice)
- **First run:** a 5-question placement micro-quiz, or "skip, let me pick". The result picks a starting concept and silently marks all its prerequisites as done.
- **Daily session:** an interleaved queue of new and review concepts, sized by the daily goal.
- **Per concept:** lesson, then "Ready for quiz" (+10 XP, once), then a quiz of at least 3 questions, graded per question with feedback (+20 XP, once). Mastery and next-review date update, and concepts unlock when prerequisites reach 0.8.
- **Always visible:** XP total, day streak, and a daily-goal ring showing real tracked minutes against the goal.
- **Export:** one JSON backup from Settings.

## Essential logic to port

**Schema (`schema.sql`, 8 tables)**
| Table | Columns | Skill? |
|---|---|---|
| `concepts` (10-27) | Static: `id, domain, module, title, prerequisites[], learning_objectives[], difficulty_tier 1-5, error_patterns[]`. Learner: `mastery_score` 0..1 (default 0), `ease_factor` 1.3..3.5 (2.5), `interval_days` 1..180 (1), `next_review`, `last_correct`, `last_latency_ms`, `attempt_count`, `streak_correct` | Yes: static part becomes bundled reference data, learner part goes in state |
| `quiz_answers` (29-42) | `concept_id, question_id, question_type (multiple_choice/fill_in_blank/free_response), prompt, user_answer, is_correct, score, is_transfer, error_pattern_detected, latency_ms, created_at` | Yes, but only the last 20 `(is_correct, is_transfer)` per concept, the last attempt date, and recent error patterns |
| `xp_events` (71-77) | `amount` 0..100, `source, description, created_at` | Yes: this is the ledger and the once-only marker |
| `session_minutes` (86-89) | `date` primary key, `minutes` | Yes |
| `settings` (56-59) | key/value | Partly |
| `content_cache`, `submissions`, `mastery_snapshots` | | No. `submissions` is reserved and empty; `mastery_snapshots` is never written anywhere (only exported) |

**Placement (`commands_placement.rs`)**
- One question from each of `["alg_001","alg_013","alg_024","prec_001","trig_007"]`, re-numbered q1..q5 (29, 162).
- Target by correct count: under 2 gives `alg_001`; 2 or 3 gives `alg_017`; 4 or more gives `prec_001` (33-35, 54-62).
- Seed mastery on the target: 0 or 1 correct gives 0.0; 2 or 3 gives 0.3; 4 or 5 gives 0.5 (67-73).
- `seed_placement` (375-402) walks all transitive prerequisites (BFS, 405-430) and for each sets `mastery_score = MAX(mastery, 0.85)`, `last_correct = COALESCE(last_correct, today)`, `next_review = COALESCE(next_review, today+60)` (`SEED_REVIEW_DAYS`, 361). `attempt_count` is untouched and the ids go into `__placement_seeded`.
- The target's mastery is overwritten (not MAX) and its `attempt_count` stays 0.
- Skip does `seed_placement(alg_001, 0.0)` and marks onboarding complete (209-223).
- Onboarding flag, seeding and quiz discard commit atomically; the placement quiz is one-shot.

**Quiz record (`commands_m3.rs` `record_into_conn`, 139-235), one atomic unit**
1. Append each answer; abort on unknown or duplicate ids.
2. Mastery is `composite_mastery` over the last 20 answers (individual answers, not quizzes): `0.50*accuracy + 0.25*consistency + 0.25*transfer`, with `consistency = 1 - p(1-p)/0.25`, and transfer falling back to accuracy when there are no transfer items (`adaptive/mastery_calc.rs:30-34, 52-79`). It uses the boolean `is_correct`, not the partial `score`.
3. `all_correct` means every answer is correct. `new_streak` is `streak_correct + 1` if all correct, else 0 (201-202).
4. One SM-2 update per quiz. Quality is Failed if not all correct; Easy if `new_streak >= 3`; Hard if the maximum latency exceeds `20000 + (tier-1)*10000` ms; otherwise Good (`adaptive/sm2.rs:96-123`).
5. Schedule update (`sm2.rs:49-91`): Failed gives ease -0.2 (floor 1.3) and interval 1. Hard gives ease -0.2. Easy gives ease +0.1 (cap 3.5). Interval growth is 6 if the current interval is 1 or less, else `round(interval * ease)`, capped at 180. `next_review` is local today plus the interval.
6. `write_schedule` (411-440): `attempt_count += 1`; `last_correct = today` only if all correct; `last_latency_ms` is the maximum latency.
7. Quiz XP if not already awarded, then `touch_streak`.

Related grading constants:
- Free-response counts as correct at `score >= 0.7` (`grading/mod.rs:103`).
- `final_score` is the sum of scores over the canonical question count (`commands_ai.rs:961-966`).
- Submitted answers must be an exact permutation of the canonical ids (`validate.rs:102-128`).

**Gating, decay and session (`adaptive/session.rs`)**
- `effective = mastery * exp(-days / (14 * max(ease, 1)))` (`mastery_calc.rs:37, 84-92`), where days counts from the later of `last_correct` and the last attempt date (71-76).
- Seeded rows with `attempt_count == 0` do not decay (54-57).
- A concept is unlocked when every prerequisite's effective mastery is at least 0.8.
- States (180-203): Locked; Unlocked (`attempt_count == 0` and not seeded); Completed (effective at least 0.8); otherwise InProgress.
- Queue cap is `clamp(goal/8, 3, 12)`; new-concept budget is `min(clamp(n,1,10) + max(goal-15,0)/15, 12, cap)` (81-87, 125-128, 216-222).
- New concepts: unlocked, unattempted, not seeded; ordered frontier domain first, then phase rank, then id.
- Reviews (`attempt_count > 0`): `next_review <= today` (null counts as due), or `last_correct` at least 60 days old, or effective below 0.6 (356-372). Sorted by same-domain-as-new first, then lowest effective mastery.
- New and review are interleaved alternately; estimate is 8 minutes per concept.
- Lesson personalisation: mastery band is low under 0.3, mid up to 0.6, high above (`ai/mod.rs:19-27`); the 3 most recent distinct `error_pattern_detected` values drive a "reinforced" lesson (`commands_ai.rs:564-590`).

**XP contract (`gamification.rs`)**
- `LESSON_XP = 10`, `QUIZ_XP = 20` (31-32).
- Total is `SUM(xp_events.amount)`; there is no counter (69-76). Amounts are clamped to 0..100.
- Once-only markers are the `source` strings `"lesson:<concept_id>"` and `"quiz:<concept_id>"` (57-66; `commands_m3.rs:68, 226`).
- Quiz XP is granted on the first recorded quiz whether passed or failed. Lesson XP is granted on the "Ready for quiz" click (`/home/user/etta_app_update/src/pages/LessonPage.tsx:206-218`).
- **Levels: there is no formula in slim v1.** Level is fixed at `{level: 1, title: "Learner", xpIntoLevel: xp, xpForNextLevel: xp+1}` and badges are always empty (228-240). The older app has one: level N costs `N*100` XP cumulatively, with 12 titles (`/home/user/etta_app/src-tauri/src/commands/gamification_cmds.rs:65-101`).

**Streak (`touch_streak`, 135-171)**
- State is `{current_streak, longest_streak, freezes_available, last_active_date}`, stored as JSON under `__streak_state`.
- Same day: no change. Gap of 1 day: +1. Negative gap (clock rollback): no change at all. Anything else, including first ever: reset to 1.
- The freeze branch (gap of 2 with a freeze available) is dormant because nothing grants freezes.
- Touched by lesson XP, quiz record, and `add_study_minutes` when minutes are above 0 (`commands_m3.rs:75, 232, 580`). Uses the local date.

**Minutes and goal**
- `add_study_minutes(0..=600)` adds to today's row; `DailyProgress` is `{minutesToday, goalMinutes}` (`commands_m3.rs:562-593`).
- The frontend timer counts only visible time and flushes whole minutes.

**Settings (`settings.rs`)**
- Allowed keys (14-22): `daily_goal_minutes` (15/30/45/60, default 30), `new_concepts_per_session` (1..10, default 3), `theme`, `base_model`, `reasoning_model`, `notifications_enabled`, `api_key_present`.
- Reserved keys: `__curriculum_version` (currently 2, `curriculum/mod.rs:29`), `__onboarding_complete`, `__placement_quiz`, `__placement_seeded`, `__streak_state`.

**Export (`export.rs:92-111, 352-362`)**, camelCase, pretty-printed, file name `etta-export-YYYY-MM-DD.json`:
`{app: "Etta", exportVersion: 1, exportedAt, concepts[{id, domain, module, title, masteryScore, easeFactor, intervalDays, nextReview, lastCorrect, attemptCount, streakCorrect}], quizAnswers[all columns], xpEvents[], masterySnapshots[] (always empty), sessionMinutes[{date, minutes}], settings{}}`.
- It omits `__` keys, so streak, placement-seeded set and onboarding flag are not exported. The export is therefore not a restorable backup.
- Free-text fields that look like file paths are replaced with `"[redacted path]"`.

## Safe to drop in a skill
- `db.rs` (WAL, VACUUM backups, migrations), `cache.rs` (30-day TTL, 7-day staleness, keep 3, quiz row-id nonce), and `PendingPersists`/`retry_persist`: these handle DB, IPC and model-cost failures that a single JSON write does not have.
- Keychain, `api_key_present`, the model settings, `theme`, `notifications_enabled`.
- The wire-redaction types (`WireQuestion`): there is no webview to hide the key from.
- `submissions`, `mastery_snapshots`, the export path-scrubber, and the 4000-byte answer and latency bounds.
- Level and badge placeholders.

## Gotchas / invariants the port must keep
- The script, not the model, should compute XP, mastery, SM-2 and streak from graded booleans.
- XP is granted exactly once per `lesson:<id>` and `quiz:<id>`; keep it as a ledger or set, never an incremented counter.
- One SM-2 update and one `attempt_count` increment per quiz, written atomically with the answers.
- The quiz answer key is fixed at generation time, graded against that exact instance, and consumed after grading so a retake regenerates. Every question must be answered exactly once, with at least 3 questions.
- Placement seeding is not an attempt: `attempt_count` stays 0, seeded rows do not decay, and they stay out of the new and review queues until genuinely attempted. On first real attempt, mastery is recomputed from the answer window alone, so the 0.85 floor disappears.
- Gating uses effective (decayed) mastery, never raw.
- Streak is idempotent per day and ignores clock rollback. Do not mention streak freezes to the learner.
- Dates are mixed: local `YYYY-MM-DD` for streak, `next_review` and `last_correct`; UTC RFC 3339 for `created_at`. The port should pick local throughout.
- Curriculum re-import updates static columns only and never touches learner columns (`curriculum/mod.rs:229-239`); keep `curriculum_version` in state.

## Proposed minimal state file (`etta-progress.json`, sparse)
```json
{"schema_version":1,"curriculum_version":2,"updated_at":"...",
 "settings":{"daily_goal_minutes":30,"new_concepts_per_session":3},
 "onboarding":{"complete":true,"placement":{"target":"alg_017","correct":3,"total":5,"date":"2026-12-20"}},
 "concepts":{"alg_017":{"mastery_score":0.3,"ease_factor":2.5,"interval_days":1,"next_review":null,
   "last_correct":null,"last_attempt_at":null,"attempt_count":0,"streak_correct":0,"last_latency_ms":null,
   "window":[[1,0]],"recent_errors":[]}},
 "xp":{"events":[{"amount":10,"source":"lesson:alg_017","description":"Completed a lesson","created_at":"..."}]},
 "streak":{"current_streak":1,"longest_streak":1,"freezes_available":0,"last_active_date":"2026-12-20"},
 "minutes":{"2026-12-20":12},
 "pending_quiz":null}
```
- `concepts` holds only touched concepts; absent means defaults.
- `window` is at most 20 `[is_correct, is_transfer]` pairs, newest last.
- `recent_errors` is at most 3 distinct patterns.
- The seeded set can be derived as the transitive prerequisites of `placement.target` from the bundled curriculum (seeded mastery 0.85, `last_correct` = placement date), instead of storing 150-220 ids.
- `pending_quiz` holds `{concept_id, questions with key}` so an interrupted quiz can resume; clear it once recorded.
- Optional: an append-only `etta-history.jsonl` for the full answer log, if export parity matters.

## Open questions
1. Latency is not measurable in chat. Either drop the Hard quality (leaving Failed/Good/Easy) or infer it from message timestamps.
2. Study minutes have no timer in a skill. Options: credit 8 minutes per completed concept, use session start/end timestamps, or drop the ring and keep only the streak.
3. Levels: keep slim v1's "no levels", or revive the older `N*100` ladder?
4. Should quiz XP require a pass? Currently it is granted on any first recorded attempt.
5. Should the skill keep the full answer history, or only the 20-answer window?
6. Should the skill import an existing app export? The export lacks streak, seeded set and onboarding flag, so those would need defaults.