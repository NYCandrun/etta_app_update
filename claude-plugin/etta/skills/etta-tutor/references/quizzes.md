# Quizzes

Read this before writing the first quiz of a sitting. A quiz is a measurement: the record it feeds decides what the learner is shown next, so a quiz that is unfair, leaky or mis-graded does lasting harm. That is why the key is sealed and nothing is said until every answer is in.

Contents: kinds · the quiz file · authoring rules · numbers, units and tolerance · figures · presenting the sheet · collecting answers · verifying and judging · the judgements file · what the result means · reviewing results · checks · mixed and milestone sheets · amending · one-at-a-time style

## Kinds

| Kind | When | Questions | Notes |
|---|---|---|---|
| `standard` | First quiz after a lesson, or a full re-quiz | 10 (8 to 12) | Mix below; at least one transfer question |
| `review` | A concept due for review | 5 (4 to 6) | At least one transfer question |
| `retry` | Same day, after a quiz that did not complete the concept and after you went through the misses | 4 (3 to 5) | Aimed at the misses; the plan offers one a day, and there is no daily limit if the learner wants to keep going |
| `testout` | The learner says they already know a concept never quizzed | 8 (6 to 10); a capstone 10 | Pass at 80%; one a day per concept; a fail changes no mastery or schedule |
| `check` | A placed concept, before something that builds on it | exactly 6 | At most 1 transfer question; ask without teaching |
| `placement` | First run, or later after a skip | exactly 6 | One per probe concept, see `onboarding.md` |
| `mixed` | Three or more reviews due | 3 per concept (2 to 4) | Sheet: needs `quiz plan` first |
| `milestone` | Monthly look back, when `session` shows it due | 2 per concept (1 to 3) | Sheet: needs `quiz plan` first |

The brief's `plan` gives the count, the mix and the difficulty range for this learner; follow it. Standard mix for ten: four at the learner's level, two a little below, two a little above, two transfer questions that use the concept in an unfamiliar setting. Transfer questions carry a quarter of mastery, so a standard, review or test-out quiz without one is rejected.

**A capstone test-out** stands for a whole subject: a pass credits the subject's concepts and the earlier subjects' concepts beneath them as placed. Before starting, tell the learner the number the plan's note gives ("a pass places N concepts"), so they decide knowingly; then sample every module listed in `plan.modules`, one question each where you can, with the two transfer questions combining modules. A placed concept is checked later only when a new lesson builds directly on it, so the test-out itself has to be a fair test of the subject.

A test-out never credits anything that rests on a later subject, because passing one subject is no evidence for the next. That matters only for thermodynamics, whose quantum-statistics topics rest on quantum mechanics: its capstone test-out leaves them out, and `plan.leave_out` lists them. Ask nothing about those topics. A pass credits the rest of the subject but neither those topics nor the capstone itself; they are taught once quantum mechanics is held, and the result's `say` explains what waits and why. Pass that on, so the gap does not look like a failure.

**A test-out on a single concept** credits its unstarted prerequisites in its own subject only, and is refused (`E_TESTOUT_TOO_FAR`) while it rests on another subject the learner does not hold; the fix names that subject's capstone test-out. A fail is still information: its mistakes are kept for the lesson, and its questions count as used, so a second test-out (tomorrow at the earliest, `E_TESTOUT_LIMIT`) needs new ones.

## The quiz file

A JSON array of question objects (or `{"questions": [...]}`). Three types:

```json
[
  {"type": "multiple_choice",
   "prompt": "Which expression is equivalent to $3(x - 2)$?",
   "options": [
     {"id": "a", "text": "$3x - 2$", "isCorrect": false, "misconception": "distributes_to_first_term_only"},
     {"id": "b", "text": "$3x - 6$", "isCorrect": true},
     {"id": "c", "text": "$3x + 6$", "isCorrect": false, "misconception": "drops_negative_when_distributing"},
     {"id": "d", "text": "$x - 6$", "isCorrect": false}
   ],
   "explanation": "Multiply both terms inside the bracket by 3.",
   "difficulty": 1, "is_transfer": false},

  {"type": "fill_in_blank",
   "prompt": "Solve for $x$: $2x + 6 = 14$. Give a single number.",
   "blanks": ["4"],
   "common_wrong": [{"answer": "10", "misconception": "adds_instead_of_subtracting_constant"}],
   "explanation": "Subtract 6 from both sides, then divide by 2.",
   "difficulty": 1, "is_transfer": false},

  {"type": "free_response",
   "prompt": "A taxi charges a fixed fee plus a rate per kilometre. Two trips cost 11 for 3 km and 17 for 6 km. Find the fee and the rate, showing your reasoning.",
   "rubric": "1 point: sets up two equations in two unknowns. 1 point: solves correctly (rate 2 per km). 1 point: finds the fee (5). 1 point: reasoning is shown and coherent.",
   "explanation": "17 - 11 = 6 for 3 extra km, so 2 per km; 11 - 3(2) = 5 fixed fee.",
   "difficulty": 2, "is_transfer": true}
]
```

Fields: `prompt` (required), `explanation` (shown only after grading), `difficulty` 1 to 5, `is_transfer`. The engine numbers questions `q1`, `q2`, ... in file order. `misconception` on a wrong option and `common_wrong` on a fill-in are optional but valuable: they name the misconception automatically when the learner picks that answer. Use labels from the brief's `error_patterns` where one fits, otherwise a short snake_case label. Placement, mixed and milestone questions also carry `"concept_id"`. A fill-in may carry `"tolerance"`; any question may carry `"chart"` (both below).

Write the file with a file-writing tool, not by echoing JSON through the shell. It holds the answer key, and some hosts show what a tool writes: Claude Code can show the whole file in a permission prompt and its first lines in the transcript, and Cowork in an expandable tool block. So write it to the scratch folder and seal it while you prepare, before you present the sheet, and never quote or summarise it. Once `quiz new` has sealed the quiz the engine deletes the file it was given (`input_removed: true` in the reply), so the key does not linger; a file in the learner's Etta folder or the skill's folder is refused (`E_BAD_FILE`) and nothing is sealed, and a refused quiz (`E_BAD_QUIZ`, say) leaves the file for you to fix. Before the learner's first quiz, say once that each quiz is saved with its answers to a scratch file for the engine to seal, so if their app shows them that file, approving it without reading keeps the quiz fair.

## Authoring rules

These protect fairness. A learner marked wrong by a badly built question loses trust in the whole record.

- **Multiple choice:** four options, exactly one correct. Each wrong option should be what a specific misconception produces. Vary the position of the correct option.
- **Fill in the blank:** only for a single number or a short unambiguous token. List every accepted form in `blanks` (`"1/2"` and `"0.5"` already match each other; `"0.33"` does not match `"1/3"`, so list it if you would accept it). State the expected form in the prompt ("exact value", "to two decimal places"). A blank is compared by value, so it cannot test a form: "simplify", "in lowest terms", "in scientific notation" or "factorise" in a fill-in prompt draws a warning, because any equal value would pass. Ask about a form with multiple choice or free response. If the answer is an expression, a pair, several roots or could be written many ways, use `free_response`: the engine compares non-numeric blanks as text and hands anything it cannot read to you.
- **Free response:** for explanations, derivations and multi-part problems. Always write the rubric as enumerated points; it keeps grading consistent over months and makes partial credit explainable. At low mastery keep answers to one to three minutes of work.
- **Difficulty by band:** low 1 to 2, conceptual and definitional; mid 2 to 3, procedural and applied; high 3 to 5, analysis, proof and transfer.
- **Type mix:** at least two types in a standard quiz.
- **Aim at this learner:** if the brief has `mistakes`, include two or three questions probing those exact misunderstandings, worded differently.
- **Fresh every time:** never reuse a question from the concept's last quiz, its last test-out or any quiz on it earlier today (the review revealed those answers); the engine rejects any such question with `E_STALE_QUIZ`, naming its id.
- **No answer-revealing hints** in prompts, and no unreasonable precision.
- **Check your own key** as you write: work each question before you seal it. Act on the `warnings` that `quiz new` returns.

## Numbers, units and tolerance

- Say in the prompt what form and precision you want, and the unit if the answer is a measured quantity ("in m/s, to 3 significant figures"). Do not mark a learner wrong for a unit they were not asked to give; do mark a wrong unit or an answer off by a power of ten.
- For a measured quantity (the physics subjects especially), add `"tolerance": 0.01` to the fill-in: a relative tolerance above 0 and at most 0.05. The checker then accepts anything within that fraction of the key, so 9.8 and 9.81 both pass for g. `quiz new` warns when a physics blank has none.
- Write numbers in blanks as `6.67*10^(-11)`; e-notation (`6.67e-11`) is not read by the checker. If the learner types e-notation the item comes to you to judge.
- In `to_verify` and `to_judge` a toleranced key reads like "9.81 (within 1%)".

## Figures

A question may show a graph: put a chart spec (the format in `charts.md`) in the question's `"chart"` field, never as a fenced block in the prompt. `quiz new` draws it to `charts/<quiz_id>-<qid>.svg` and the question it returns carries `"figure": {"path", "table"}`. Show the learner the file where the host can display it, and the table where it cannot.

- The chart is validated strictly: anything that cannot be drawn exactly as written, an unknown key included, is an error naming it.
- Titles, labels and series names are shown, so they must not give the answer away: use neutral labels such as "A", "B", "curve 1".
- The table lists values at round x, so a "read the value at x = 2" question can be answered from it. Prefer questions about shape, intercepts, comparison and trend.

## Presenting the sheet

`quiz new` returns the learner-safe `questions` (ids, prompts, options, figures). Present exactly those:

- Number them 1 to N; list multiple-choice options with their letters.
- Ten questions read best as two messages of five ("part 1 of 2"); wait for the answers to part 1 before sending part 2, without commenting on part 1.
- Say once: answer all of them in one reply, any clear format ("1. b, 2. 4, 3. ..."), working on paper is encouraged, a photo of handwritten working is fine, and a blank is fine.
- Do not reveal which questions are stretch or transfer, and do not show difficulty.
- Between the sheet and the submit, say nothing that grades: no "nice", no "careful with number 3". A neutral "Got it, here is part 2" is right. If the learner asks for a hint: "I'll go through everything with you as soon as you've finished. If you're stuck, leave it blank and we'll look at it together afterwards."

## Collecting answers

Map the reply to ids and write the answers file:

```json
{"answers": {"q1": "b", "q2": "4", "q3": "Rate is 2 per km because ... so the fee is 5."}}
```

- Multiple choice: the option letter. If the learner wrote "none of these" (or gave their own value), record exactly what they wrote; it will be marked wrong and come to you in `to_verify`, which is where you find out whether they caught a broken key.
- Copy typed answers exactly as written, including working for free response. Do not tidy, correct or complete them.
- **A photo is an answer.** Transcribe what the learner actually wrote, faithfully, including slips; do not read it charitably into the right answer. If something is illegible, ask once, neutrally, which they meant.
- If an answer is unclear or it is unclear which question it belongs to, ask once.
- If questions are missing, ask once whether they want to answer or leave them blank, then `quiz submit --file <answers.json> --blank-rest`. A blank counts as wrong.
- If the learner wants to stop mid-quiz, leave it pending; `quiz status` shows it again next time. An unanswered quiz expires after 48 hours with no penalty, and `quiz discard` abandons it. Once the answers are submitted the quiz is a measurement already taken: it never expires and cannot be discarded (`E_ANSWERS_IN`); `quiz submit` with no file shows the lists again, and it is recorded.

## Verifying and judging

`quiz submit` returns, for your eyes only, `auto_correct`, `blank`, `to_verify` and `to_judge`. Do this work silently, before telling the learner anything. (`quiz submit` with no file shows these lists again.)

**`to_verify`** - objective answers the key marks wrong. Solve each from scratch, then:
- The key is right and the learner is wrong: leave it, and diagnose the misconception.
- Your key was wrong, or the question was ambiguous and the learner's reading is reasonable: override with basis `key_error`. This includes "none of these" when your re-derivation agrees that no option was right.
- The learner's answer is equivalent in a form the checker did not recognise: override with basis `equivalent_answer`.

If an `answer-checker` agent is available and you are unsure, give it the question and the learner's answer (not your key).

**`to_judge`** - free responses and fill-ins the checker could not read.
- Free response: score 0 to 1 as the fraction of rubric points earned. Judge the mathematics, not the handwriting; accept any valid method or notation the question did not constrain. No credit for a right final answer reached by wrong reasoning where the rubric asks for reasoning. 0.7 or above counts as right. Be consistent: the same answer should get the same score next month.
- Uncertain fill-in: `verdict` correct or incorrect, by whether it matches an accepted answer in substance (including within the stated tolerance and unit). A text answer that matches only when letter case is ignored comes here too, since case can carry meaning (mW and MW); judge whether it does in this question.
- Items may carry `misconception` when the answer matched a `common_wrong` entry.

**Every answer that ends up wrong** gets an `error_pattern` (prefer a label from the concept's `error_patterns`) and a one-line `note` saying what they actually did ("divided only the first term by 2"). These become the `mistakes` in future briefs, so write the note for the tutor who teaches this learner next week. A blank needs no pattern.

## The judgements file

```json
{"judgements": {
   "q3": {"score": 0.75, "feedback": "Equations and rate are right; the fee step has an arithmetic slip.", "error_pattern": null},
   "q5": {"override": "correct", "basis": "equivalent_answer", "feedback": "x = 4 is the same as 4."},
   "q7": {"verdict": "incorrect", "error_pattern": "confuses_slope_with_intercept", "note": "gave the y-intercept when asked for the rate"},
   "q8": {"error_pattern": "drops_negative_when_distributing", "note": "wrote 3x + 6 for 3(x - 2)"}
 },
 "felt": "hard"}
```

A free response needs `score`; an uncertain fill-in needs `verdict`; an override needs `"override": "correct"` and a `basis`; a wrong objective answer should carry `error_pattern` and `note`. A blank is never credited, by override or amendment (`E_BAD_JUDGEMENT`). `felt` is optional: `"hard"` if the learner said it was a struggle (or pass `--felt hard`). It lowers the concept's ease, so its intervals grow more slowly from then on, and it cancels the 30-day push a very solid concept would get; it does not bring the first review sooner. Then `quiz record --file <judgements.json>`. When nothing needed judging, `quiz record` alone works.

## What the result means

The record result carries `score`, `passed`, `review`, `mastery`, `gate`, `retry`, `schedule`, `xp`, `unlocked`, `projects_unlocked`, `badges`, `next_up`, `minutes_today`, `goal_met` and `say`. `say` is already true to the gate; relay it. `review` gives a right objective answer as its id and verdict only; `quiz review <quiz_id>` returns every question in full.

- `gate.cleared` true: the concept is complete (`gate.newly` if this quiz did it).
- `gate.cleared` false: not complete yet, and `gate.why` says why in one sentence. A pass that does not complete is common and normal.
- `retry.available` true: offer the short retry now (`retry.n` questions, including one fresh transfer question when `retry.needs_transfer`); the concept also comes back for review later. Never say there is nothing to do, and never suggest the learner has to stop for the day. When `retry.available` is false, today's offered retry is taken or not needed; another quiz is still allowed if the learner wants one, as often as they like. After a second miss in a row on the same concept the same day, the result carries `missed_twice_today: true` and its `say` gives the advice: re-teaching it from a different angle, a break, or another topic for a while, with the choice left to the learner. The concept's next brief carries `plan.missed_twice_today` too.

Reference values for a first ten-question quiz with two transfer questions (mastery is shown to two places):

| Score | Mastery | Complete? |
|---|---|---|
| 10 of 10 | 1.0 | yes |
| 9 of 10 | 0.925; exactly 0.8 if the miss was a transfer question | yes |
| 8 of 10 | 0.85; 0.725 if a transfer question was missed | yes; no |
| 7 of 10 | 0.775 | no |

A perfect four-question retry then lifts 0.725 to about 0.81 and 0.775 to about 0.84, which completes both.

## Reviewing results

1. Lead with the score, plainly.
2. Go through the wrong answers: the question, what they wrote, the right answer, and a short explanation aimed at the diagnosed misconception. For free responses, say what earned credit and what was missing. If one misconception caused several misses, treat them together and name the pattern.
3. One line on what they did well, if it is specific and true.
4. What the result means, from `say` and `gate`; then the next step (`retry`, `unlocked`, `next_up`). `next_up` is empty only when there is nothing left to do; after today's plan it may name an open `retry`, or the concept that comes back soonest with its date (`on`). When `goal_met` is true the daily goal is reached: offer `next_up` as what comes next time, unless the learner wants to go on. Be straightforward about a non-pass: it is information, not failure.
5. Offer, once, to go through any question they got right but were unsure of; a lucky guess is worth catching.
6. Name the written report: the `.md` path under `quizzes/` in `dirty` (for example `quizzes/2026-12/q-20261220-153000-alg_026.md`), which they can reread.
7. XP, a level or a badge only if present, briefly.

If the result has `struggle`, read "When a learner is stuck" in `teaching.md`. A test-out pass reports `credited` (`n`, `by_domain`): say how many concepts were placed and that they show as placed, not yet checked.

## Checks

A check measures whether a placed concept is really known, just before a lesson that builds on it. `brief <placed concept> --for check --before <the concept it unlocks>` gives the plan: 6 questions at the concept's own level, at most 1 transfer question.

- Say what it is in one line ("placement counted this as known; six quick questions to confirm before we build on it"). The learner may skip it: the concept stays placed, and the check is offered again before the lesson that builds on it goes ahead.
- Ask without teaching first; it is a measurement. Teach afterwards from what the answers show.
- `quiz new <placed concept> --kind check --file <quiz.json>`, then the usual protocol.
- 5 or 6 right confirms it. 4 or fewer: `relocked` lists what now waits, and `say` explains it ("you'll want X first, because Y builds on it"). Then teach X properly, as a first lesson built from the check's mistakes (its brief carries `plan.after_check`); if that waits, it comes back as a `relearn` item.

## Mixed and milestone sheets

Both cover several concepts in one sheet, and the engine picks the concepts:

1. `quiz plan --kind mixed` (or `milestone`). It returns `concepts` (each with `id`, `title`, `objectives`, `error_patterns` and the newest `mistakes`) and `questions` (`per_concept`, `per_concept_range`, `total`, `min`, `max`). The plan is stored with the pending quiz so the sheet can be checked against it; `quiz status` shows it (`phase: "planned"`). Starting any other quiz first replaces the plan, and that reply says so (`plan_replaced`): run `quiz plan` again before writing the sheet.
2. Write questions only for those concepts, `per_concept` each, every question with its `"concept_id"`. Mix the order so neighbouring questions need different ideas; that is the point of interleaving.
3. `quiz new --kind mixed --file <sheet.json>`, with no concept. Then the usual protocol.
4. The result has `concepts[]`, one entry per concept with its own score, mastery, gate, retry and schedule, and a `say` naming what held up and what needs another look. A concept's share of a mixed sheet is short, so on a share of three or more questions one slip still passes (scheduled as a "good" review, never an "easy" one), and `say` names the slip.

Offer a mixed sheet when `session` shows `mixed_option` (the plan's minutes already assume it); if the learner prefers separate reviews, the sitting runs longer. Offer the milestone when `session.milestone.due` is true, as a monthly look back; it is not a test they can fail, and a slip just brings that concept back sooner (its review interval is halved; `say` gives the day). Its minutes are `milestone.est_minutes`: with `counted: true` they are already in the plan's estimate; with `counted: false` they are not, so offer it as an extra with its minutes said, or for another sitting.

## Amending

If the learner disputes a result after the review, take it seriously and re-derive. If they are right:

```json
{"q4": {"verdict": "correct", "basis": "key_error"}}
```

`quiz amend <quiz_id> --file <changes.json>` with basis `key_error`, `equivalent_answer` or `regrade` (a free response: add `"score": 0.8`). The engine recomputes from before that quiz, and the history records each changed question with its basis and its old verdict. It works only on the most recent quiz of a concept (`E_AMEND_TOO_LATE` otherwise: explain the correction instead; the next quiz records where they stand), once per question, and only upwards. If the learner is not right, explain why with the working; do not amend to be agreeable, because an inflated record sends them into material they are not ready for.

## One-at-a-time style

If `quiz_style` is `one` (a conversational quiz, or a learner on a phone), ask one question per message and collect each answer, still with no verdict or comment, and submit them all together at the end in one `quiz submit`.
