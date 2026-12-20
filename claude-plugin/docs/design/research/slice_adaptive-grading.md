Slice: adaptive engine + grading of `/home/user/etta_app_update/src-tauri/src/` (paths below are relative to it). Read-only; nothing modified. No memory notes were used. Two things I did not expect and you should decide on before porting: at default settings new concepts can take every session slot so reviews never appear, and a single wrong answer in a quiz resets the concept's schedule.

## What it does (behaviour a learner would notice)
- Each concept is Locked, Unlocked (never tried), In progress or Completed. A concept opens only when every prerequisite's decayed mastery is at least 0.8, so a long break can re-lock later material.
- A quiz is graded as a unit, and one schedule update happens per quiz, not per question.
- Typing `0.5` for `1/2` is accepted. Free-response answers get a 0–1 score plus feedback and pass at 0.7.
- "Today's session" is a short queue (3–12 concepts, about 8 minutes each) that alternates new, review, new, review.

## Essential logic to port

**State per concept** (`schema.sql:10-27`): `mastery_score` 0.0 (0..1), `ease_factor` 2.5 (1.3..3.5), `interval_days` 1 (1..180), `next_review` NULL (`YYYY-MM-DD`), `last_correct` NULL, `last_latency_ms`, `attempt_count` 0, `streak_correct` 0, plus `domain`, `difficulty_tier` (1–5, NULL→1) and `prerequisites` (id list).
**Per answer** (`schema.sql:29-42`): `concept_id, question_id, question_type, prompt, user_answer, is_correct, score, is_transfer, error_pattern_detected, latency_ms, created_at` (RFC 3339 UTC).
**Derived**: `last_attempt_at` = date of the newest answer row; `placement_seeded` = id is in the reserved `__placement_seeded` set.

**Mastery** (`adaptive/mastery_calc.rs:30-79`), recomputed after every quiz over the last `WINDOW = 20` answer rows for the concept:
```
acc = correct/n
consistency = 1 - acc*(1-acc)/0.25
transfer = accuracy over is_transfer rows, or acc if there are none
mastery = clamp(0.50*acc + 0.25*consistency + 0.25*transfer, 0, 1)   # empty window -> 0.0
```
It uses `is_correct` only; partial `score` never feeds mastery.

**Effective mastery** (`mastery_calc.rs:84-92`, `adaptive/session.rs:54-76`):
- `eff = mastery * exp(-days / (14.0 * max(ease, 1.0)))`.
- `days` = whole local days since `max(last_correct, last_attempt_at)`.
- No decay if `days <= 0`, if there is no date, or if `placement_seeded and attempt_count == 0`.

**Thresholds**
- `GATE_THRESHOLD = 0.8` (`mastery_calc.rs:40`) serves as both the unlock gate and the Completed bar.
- `REENTRY_MASTERY = 0.6` and `FORCE_REVIEW_DAYS = 60` (`adaptive/sm2.rs:22-24`).
- Bands (`ai/mod.rs:19-27`, raw mastery): `<0.3` low, `<=0.6` mid, else high. Used only as a content-cache key.

**State classification** (`session.rs:180-204`), in order:
1. Locked if any prerequisite has `eff < 0.8`; an unknown prerequisite id counts as 0.0.
2. Unlocked if `attempt_count == 0 and not placement_seeded`.
3. Completed if `eff >= 0.8`.
4. Otherwise In progress.

**SM-2** (`sm2.rs:49-123`), once per quiz (`commands_m3.rs:193-214`):
- `all_correct` = every answer correct. `new_streak = streak + 1 if all_correct else 0`.
- Quality from `classify(all_correct, new_streak, max_latency_ms, threshold)`:
  - not correct → Failed
  - else `streak >= 3` → Easy (checked before latency)
  - else `latency > threshold` → Hard
  - else Good
- `threshold_ms = 20000 + (clamp(tier, 1, 5) - 1) * 10000`.
- `grow(i, e) = 6 if i <= 1 else round_half_away(i * e)`.

| Quality | Ease | Interval |
|---|---|---|
| Failed | `max(e - 0.2, 1.3)` | 1 |
| Hard | `max(e - 0.2, 1.3)` | `grow(i, new_ease)` |
| Good | unchanged | `grow(i, e)` |
| Easy | `min(e + 0.1, 3.5)` | `grow(i, new_ease)` |

- Interval is then clamped to 1..180; `next_review = local today + interval`.
- Write (`commands_m3.rs:412-438`): ease, interval, next_review, mastery, streak, `attempt_count += 1`; `last_correct = today` only if all correct; `last_latency_ms = max latency` if present.

**Session build** (`session.rs:81-128, 216-394`); defaults are `new_concepts_per_session = 3` (1..10) and `daily_goal_minutes = 30` (one of 15/30/45/60) (`settings.rs:99,144,148`):
1. `cap = clamp(goal // 8, 3, 12)`.
2. `budget = min(clamp(new_per, 1, 10) + max(goal - 15, 0) // 15, 12, cap)`.
3. Frontier domain = the domain with the highest `(rank, name)` among rows with `attempt_count > 0 or placement_seeded or mastery_score > 0`. Rank is the 1-based index in `[algebra, trigonometry, precalculus, single_variable_calculus, multivariable_calculus, linear_algebra, differential_equations, classical_mechanics, electromagnetism, thermodynamics, quantum_mechanics, astrophysics]`; unknown domains rank 0.
4. New = rows with `attempt_count == 0`, not seeded, all prerequisites `eff >= 0.8`; sorted frontier-domain first, then rank ascending, then id; take `budget`.
5. Review = rows with `attempt_count > 0` and any of:
   - `next_review <= today`, or `next_review` missing or unparseable
   - `days_since(last_correct) >= 60`
   - `eff < 0.6`

   Stable sort: same domain as any chosen new concept first, then `eff` ascending; take `cap - len(new)`. Reviews do not check the lock.
6. If both lists are empty, put into `new` the first row (same ordering as step 4) that is not seeded, is unlocked and is not Completed. If none exists the session is empty.
7. `interleaved = n1, r1, n2, r2, …` then the remainder; `estimated_minutes = 8 * len`.

**Grading** (`grading/mod.rs`, `grading/math_eq.rs`)
- **Multiple choice** (`mod.rs:40-62`): correct iff `trim(answer)` equals, ASCII case-insensitively, the id of the first option with `isCorrect`. Score 1 or 0; `correct_answer` is that option's text.
- **Fill in blank** (`mod.rs:64-85`): correct iff any accepted `blank` is `equivalent` to the answer. `correct_answer = " or ".join(blanks)`.
- **`equivalent(a, b)`** (`math_eq.rs:18-40`): if both evaluate to finite numbers, equal iff `x == y or d <= 1e-9 or d <= 1e-9 * max(|x|, |y|)`. Otherwise compare normalised text: trim, strip trailing `=`, trim, delete `$` and spaces, ASCII-lowercase.
- **`eval`** (`math_eq.rs:44-64`): trim; strip a leading `x=` then `x =`; delete `$`, `,` and all whitespace; empty → None; tokenise; parse; reject leftover tokens or a non-finite result.
  - Tokens (`:79-140`): `+ - * / ^ ( )`, numbers as runs of digits and `.`, and the lowercase identifiers `pi`, `e`, `sqrt`. Anything else returns None.
  - Grammar (`:161-234`): `expr := term ((+|-) term)*`; `term := factor ((*|/) factor)*`; `factor := unary ('^' factor)?`; `unary := '-' unary | atom`; `atom := Num | '(' expr ')' | 'sqrt' '(' expr ')'`.
- **Free response** (`mod.rs:91-109`, `commands_ai.rs:847-870, 971-983`): Claude grades against `rubric` (default "Grade for correctness.") and returns `{score 0–1, feedback, error_pattern | null}`. Score is clamped; `is_correct = score >= 0.7`; blank feedback becomes None. `error_pattern` is sanitised: drop `<`, `>` and backticks, collapse whitespace, cap at 120 characters.
- **Explanation**: the question's `explanation` is returned as feedback only after grading.
- **Quiz score** (`commands_ai.rs:961-966`): `sum(score) / canonical question count`. Display only.
- **Input bounds** (`validate.rs:54-58`): answer at most 4000 characters; latency None or 0..600000 ms.

**Fixtures to carry over**
- Mastery: `[] → 0.0`; all correct → 1.0; `[(T,tr),(T,tr),(F,-),(T,-)] → 0.6875`; `[(F,tr),(F,tr),(T,-),(T,-)] → 0.25`.
- Decay: `eff(0.9, 0, 2.5) = 0.9`; `eff(0.7, None, 2.5) = 0.7`; `eff(0.9, 30, 3.0) > eff(0.9, 30, 1.5)`; `eff(0.95, 120, 1.3) ≈ 0.0013` (dependent Locked); seeded 0.85 at 30 days stays 0.85, attempted gives ≈ 0.361.
- SM-2: `Failed(2.5, 30) → (2.3, 1)`; `Failed(1.35, 10) → ease 1.3`; `Easy(2.5, 6) → ease 2.6`; `Easy(3.45, 6) → ease 3.5`; `Good(2.5, 1) → 6`, then `→ 15`; Good at ease 3.0 from 120 saturates at 180.
- Classify: `(F, 5, 100) → Failed`; `(T, 3, 100) → Easy`; `(T, 1, 99999) → Hard`; `(T, 1, 100) → Good`. Thresholds for tiers 0/1/5/99 are 20000/20000/60000/60000.
- Session: `cap(15, 30, 45, 60, 120) = 3, 3, 5, 7, 12`; `budget(3, 15) = 3`; `budget(3, 60) = 6`; `interleave([n1, n2], [r1, r2, r3]) = n1, r1, n2, r2, r3`.
- Session scenarios in `session.rs:677-790`: 20 overdue plus 2 new at goal 15 gives 2 new and 1 review; frontier ordering gives `[svc_002, alg_010, astr_001]`; the fallback picks the in-progress concept, and an all-completed curriculum gives an empty session.
- Math: `1/2 == 0.5 == 0.50 == "$1/2$"`; `sqrt(2)/2 == 1/sqrt(2)`; `2^3 == 8`; `-(3-5) == 2`; `2*pi == 6.283185307179586`; `1/2 != 1/3`; `undefined == Undefined`; `undefined != infinity`.
- Grading: multiple choice `b` correct with `correct_answer "y"`; blanks `["1/2", "0.5"]` with answer `7` gives `"1/2 or 0.5"` and feedback None; free response 0.8 passes, and whitespace-only feedback becomes None.

## Safe to drop in a skill (and why)
- SQL loading, transactions, retry tokens and the pending-persist stash: a JSON state file written once per quiz replaces them.
- Quiz-nonce pinning, the exact-permutation gate, wire redaction of `isCorrect`/`blanks`/`rubric`: these defend against an untrusted webview. Keep only "do not reveal the key or explanation before grading" and "one answer per question".
- Concurrent free-response API calls, key and model lookup, XML-escaped grading prompt, code-fence-tolerant JSON parsing: Claude grades inline.
- `mastery_band`: only a cache key.
- Latency validation and probably latency itself (see open questions).
- XP and streak calls inside the record path: a separate slice.

## Gotchas / invariants the port must keep
- Rust `round` is half-away-from-zero; Python `round` is banker's. `5 * 2.5` must give 13, so use `floor(x + 0.5)`.
- Unary minus binds tighter than `^`: `-2^2` evaluates to 4, unlike Python's `-2**2`. A hand-rolled parser is needed, not `eval`.
- Commas are deleted before parsing, so `(1,2)` and `2, 3` evaluate as 12 and 23. Ordered pairs and multi-root answers are graded wrongly.
- Not parsed: `X=4`, `y=4`, `2pi`, `1e5`, `π`, `√`, `×`, `sin`, `%`. These fall back to exact text comparison, so `2x+1` does not match `1+2x`.
- Tolerance is 1e-9, so `0.33` does not match `1/3`. Rounded decimals must be listed in `blanks`.
- Gating and Completed use effective mastery; raw mastery is what is stored.
- The decay clock is last activity of any outcome. The 60-day force rule uses `last_correct` only, and is `>= 60` although the comment says ">60".
- Placement-seeded rows (`commands_placement.rs:361-401`) get mastery `max(current, 0.85)`, keep `attempt_count` 0, and get `next_review` 60 days out. They never decay, never appear as new or review, and show as Completed until really attempted. The placement target gets 0.0, 0.3 or 0.5 and stays "new".
- Mastery is not monotonic at the bottom: 0 of 5 correct gives 0.25, 1 of 5 gives 0.24. With no transfer items, Completed needs about 88% window accuracy; below about 73% the concept re-enters review.
- Streak is incremented before classifying, so the third consecutive perfect quiz is Easy, and Easy overrides slow.
- `last_attempt_at` is a UTC date while `last_correct` and "today" are local.

## Open questions
- **Review starvation.** At the defaults (3 new, 30 minutes) the cap is 3 and the budget is 3, so whenever three unlocked new concepts exist the review budget is 0. At 45 minutes it is also 0; at 60 minutes it is 1. Keep it, or reserve review slots?
- **All-or-nothing Failed.** One wrong answer in a quiz resets the interval to 1, drops ease by 0.2 and zeroes the streak. Keep it, or use a score threshold?
- **Decay versus schedule.** Mastery 1.0 at ease 2.5 falls below 0.8 on day 8, but the second interval is 15 days and re-entry (<0.6) comes on day 18. Dependents re-lock in that gap while the prerequisite is not queued; only the empty-session fallback surfaces it. Is that intended?
- **Latency in chat.** There is no reliable per-answer timing in Cowork. Either pass None (Hard is then never produced) or have Claude judge hesitancy.
- **Mastery timing.** A single perfect one-question quiz gives mastery 1.0 and Completed. Is a minimum quiz length enforced elsewhere?
- **Math checker.** Port its quirks faithfully, or let Claude judge equivalence with the script as a first pass?