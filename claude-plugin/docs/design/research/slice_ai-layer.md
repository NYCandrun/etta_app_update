Slice: AI/content layer of `/home/user/etta_app_update/src-tauri/src/` (`ai/*`, `commands_ai.rs`). Read-only; nothing modified. Memory held no notes; nothing in this report comes from memory.

## What it does (behaviour a learner would notice)

- **Lesson** (streamed markdown): Hook, Core Explanation, 2+ Worked Examples, Common Pitfalls, Connection. If the learner has real recent mistakes on that concept, the lesson is silently a "reinforcement" lesson that leads with them.
- **Explain** ("I don't get it" ladder): the UI steps through four strategies in fixed order `textbook → analogy → socratic → scaffold`, one model call per rung, with a hardcoded `userInput: "I don't understand this yet."` (`src/pages/LessonPage.tsx:14,181`). There is no free-typed question in the UI.
- **Quiz**: 10 questions (MC, fill-in-blank, free response). The answer key is hidden until grading; a graded quiz is consumed, so a retake regenerates.
- **Free-response grading**: a separate model call per question returns score, feedback and an error-pattern label.
- **Placement**: 5 questions, one per seed concept, produced by reusing quiz mode.
- **Review mode exists only in the prompt**: `Mode::Review` is defined (`prompt.rs:25`) but no command ever calls it. There is no hint mode.

## Essential logic to port

**System prompt** — `ai/system_prompt.txt`: 213 lines, 15,455 bytes, 2,244 words, roughly 3.0–3.8k tokens by words×1.33 and chars/4 (no tokenizer run). Sections:
1. Identity (L1): "Etta", tutor across algebra → astrophysics.
2. Core Persona and Voice (L3-14): "When the learner is incorrect, guide them toward the right answer without giving it away immediately. Use Socratic questioning."; "we" language; "Never say 'this is easy' or 'this is obvious.'"; affirm briefly, "Do not over-praise."
3. Operating Modes (L16-129): exactly one per request via `<mode>`.
   - **lesson** (L20-35): five-part structure; depth by mastery: `<0.3` fundamentals and more examples, `0.3-0.6` standard plus edge cases, `>0.6` nuance, proofs, connections. Reinforcement: "Lead with content that directly addresses their misunderstandings… Make the 'Common Pitfalls' section specifically reference their errors."
   - **quiz** (L37-106): schema below. 10 questions: 4 at level, 2 below, 2 above, 2 transfer (`is_transfer: true`). At least 2 question types per quiz. Computational → FIB/MC; conceptual → MC; derivation → free response. Difficulty: low mastery 1-2, no long proofs, answerable in 1-3 min; mid 2-3; high 3-5 with free response appropriate. Distractors must reflect `<error_patterns>`; with student mistakes, "include at least 2-3 questions that directly probe" them. FIB only when there is "ONE unambiguous correct form", otherwise free response. State expected precision in the prompt. Output: "Valid JSON array only."
   - **explain** (L108-113): `<strategy>` is textbook, analogy, socratic or scaffold; scaffold means "step back to the relevant prerequisite".
   - **review** (L115-129): Quick Recall (2-3 questions), Key Ideas bullets, one Practice Problem with hidden solution. `ease_factor >2.5` → edge cases; `<2.0` → more scaffolding; `streak_correct >5` → harder; `0` → extra encouragement.
4. Learner Context Interpretation (L131-141): field meanings; "mastery 0.3 and 15 attempts is struggling and needs a different angle."
5. Mathematical Formatting (L143-154): `$…$` inline, `$$…$$` display, `\text{}`, `\begin{align}`; "Never include a plain text fallback alongside LaTeX"; keep `$…$` spans short; plain text for simple numbers in quiz options.
6. Visualizations (L156-189): chart directive below.
7. Error Patterns (L191-201): per-mode use; "prioritize the student's actual mistakes" over curriculum error_patterns.
8. Constraints (L203-213): never fabricate; never skip steps; flag approximations; redirect out-of-scope questions; SI units and vector arrows; accept multiple valid approaches.

**Per-request user message** (`prompt.rs:90-167`), XML in this order:
- `<mode>`
- `<strategy>` (explain only)
- `<concept>` with `<id>`, `<title>`, `<domain>`, `<module>`, `<difficulty_tier>` (default 1), `<learning_objectives><objective>…`, `<error_patterns><pattern>…`
- `<learner_context>` with `mastery_score`, `attempt_count`, `streak_correct`, `ease_factor`, `last_latency_ms` (literal `null` if none)
- optional `<user_input>` (omitted when empty)

The mastery band is not interpolated; the raw `mastery_score` is. Concept fields come from the `concepts` table, where objectives and patterns are JSON-array columns (`commands_ai.rs:71-126`).

**Mastery bands** — two definitions that disagree at the edges:
- Code (`ai/mod.rs:19-27`): `<0.3` low, `≤0.6` mid, else high. Used only as the cache key.
- Prompt: `<0.3`, `0.3-0.6`, `>0.6`.

**Reinforcement** (`commands_ai.rs:564-622`): the up-to-3 (`RECENT_MISTAKES_CAP`) most recent distinct non-empty `quiz_answers.error_pattern_detected` values for the concept. If any exist, `<user_input>` becomes `"The learner has recently struggled with: {a, b, c}. Reinforce these specifically."` and the content type is `lesson_reinforced`. Only the free-response grader ever sets `error_pattern_detected`; MC and FIB set `None` (`grading/mod.rs:56,76`). Quiz generation passes no user_input (`commands_ai.rs:703`), so the prompt's "student mistakes in quiz" rule never fires.

**Quiz question schema** (`system_prompt.txt:42-78`, `contract.rs:120-134`):
- Common: `id` ("q1".."q10"), `type`, `prompt`, `explanation`, `difficulty` 1-5, `is_transfer` bool.
- `multiple_choice`: `options: [{id: "a".."d", text, isCorrect}]`. The prompt asks for 4 options with exactly one correct.
- `fill_in_blank`: `blanks: [string]` of acceptable answers.
- `free_response`: `rubric: string`.

**Validation and repair** (`quiz_schema.rs`):
- Strip ```` ```json ```` / ```` ``` ```` fences; must be a JSON array (66-77).
- `MIN_QUESTIONS = 3` (21). The count of 10 is not enforced.
- `short_answer`, `open_ended`, `essay` → `free_response`; any other type rejects the whole quiz, "never auto-zeroed" (108-118).
- Required: string `id`, `type`, `prompt`. `explanation` defaults to `""`. `difficulty` defaults to 1 and is clamped to 1..5 (132-136).
- Accepts `is_transfer`/`isTransfer` and `isCorrect`/`is_correct`.
- MC: exactly one correct option or reject (213-218). Option count is not checked.
- FIB: at least one string blank or reject.
- Free response: a missing rubric is synthesized as `"Grade for correctness and completeness."` (170).
- Fresh output is renumbered `q1..qN` (57-61); stored copies with duplicate ids are rejected.

**Free-response grading prompt** (`commands_ai.rs:971-984`): `<mode>grade_free_response</mode><question>…</question><rubric>…</rubric><student_answer>…</student_answer>` plus `Respond with ONLY a JSON object: {"score": <0.0-1.0>, "feedback": "...", "error_pattern": "..."|null}`.
- This mode is not described in the system prompt.
- Parse (`client.rs:554-583`): fence-tolerant; score clamped to 0..1; `error_pattern` sanitized by stripping `<`, `>` and backticks, collapsing whitespace, capping at 120 chars (`util.rs:33-50`).
- `is_correct = score >= 0.7` (`grading/mod.rs:103`).
- Quiz `final_score` = sum of scores ÷ canonical question count (`commands_ai.rs:961-966`).

**Placement** (`commands_placement.rs:29-73`):
- Concepts `alg_001, alg_013, alg_024, prec_001, trig_007`. Each gets a full quiz-mode generation with a neutral learner (mastery 0, ease 2.5), and only the first question is kept.
- Target: `<2` correct → `alg_001`; `<4` → `alg_017`; else `prec_001`.
- Seed mastery: 0.0, 0.3, 0.5.

**Chart directive** (`system_prompt.txt:156-189`): a fenced block tagged `etta-chart` holding one JSON object, in lesson and explain only.
- Function plot: `funcs: [{expr, label?}]`, `domain?` (default `[-10,10]`), `range?`.
- Data chart: `kind: line|scatter|bar`, `data: [{points: [[x,y]…], label?}]`, `categories?` for bar.
- Common: `title`, `xlabel`, `ylabel`; no colours or styles.
- Expression grammar: variable `x`; operators `+ - * / ^`; functions `sin cos tan asin acos atan sinh cosh tanh exp ln log10 log2 sqrt abs floor ceil round`; constants `pi`, `e`; explicit `*`.
- The renderer caps the body at 8 KB (`src/lib/chartSpec.ts:14`).
- GFM tables are allowed.

## Safe to drop in a skill

- `client.rs` almost entirely: HTTP clients, timeouts, single retry on 429/5xx, SSE parsing, `MAX_TOKENS = 8192`, `stop_reason` truncation checks, cancel and error markers.
- `models.rs` (model picker and fallback ids) and `rate_limit.rs` (30 per minute).
- Keychain, `ActiveStreams`, cancel, Channel deltas.
- Content cache (7-day stale, 30-day TTL, keep 3, band and model keyed) and the offline lesson fallback.
- `WireQuestion` redaction, the `quizId` nonce, the permutation gate, `retry_token` and `PendingPersists`. These defend against a webview and concurrent windows. In chat, Claude holds the key and simply must not reveal it.
- XML escaping and the injection hardening, since there is no separate prompt-assembly boundary. Still treat stored state as data.
- "Responses should be self-contained — do not reference previous conversations" (L210), which is an artifact of the stateless API.

## Gotchas / invariants the port must keep

- Never auto-zero a learner for a malformed question; repair or regenerate.
- MC has exactly one correct option. FIB only for single-form answers. Free response always has a rubric.
- Do not reveal `isCorrect`, `blanks`, `rubric` or `explanation` before the answer. Explanations leak answers (`contract.rs:144-147`).
- Score against the full question count; unanswered counts as 0.
- Free response passes at `score ≥ 0.7`. Error-pattern labels are short snake_case-style strings of at most 120 chars.
- Reinforcement comes only from the learner's recorded mistakes (maximum 3, most recent first), never from the static curriculum `error_patterns`, which are for distractors and pitfalls.
- After the answer key is shown, a retake must use new questions.
- `etta-chart` will not render in Cowork without a renderer. Replace it with an artifact, a matplotlib script or a table, or keep the JSON spec as input to a bundled plot script. Check `$…$` rendering in Cowork too.
- Placement generates 50 questions to use 5. A skill should ask for one question per concept.

## Open questions

- Band boundary at exactly 0.6: code says mid, prompt is ambiguous. Pick one rule.
- Should review mode be wired up in the skill? It is specified but dead here; the SM-2 slice may want it.
- Should MC and FIB mistakes produce error patterns? Today reinforcement only triggers after a free-response miss, and low-mastery quizzes discourage free response, so weak learners rarely get reinforced lessons.
- Should quizzes receive the recent mistakes? The prompt supports it; the code never sends them.
- Is 10 questions per quiz right for chat, or should it be shorter or one question at a time? Only the minimum of 3 is enforced.
- `last_latency_ms` has no natural source in Cowork. Drop it, or self-report?
- Should the explain ladder stay a fixed four-rung order, or be chosen adaptively and accept real learner questions?