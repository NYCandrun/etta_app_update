# Quizzes

Contents: kinds · the quiz file · authoring rules · presenting the sheet · collecting answers · verifying and judging · the judgements file · reviewing results · amending · one-at-a-time style

## Kinds

| Kind | When | Questions | Notes |
|---|---|---|---|
| `standard` | First quiz on a concept after its lesson, and any full re-quiz | 10 (8 to 12) | Mix below |
| `review` | A concept that is due for spaced review | 5 (4 to 6) | Must include a transfer question |
| `retry` | Same sitting, after a quiz that was not a pass and after you explained the misses | 4 (3 to 5) | Aimed at what they missed |
| `testout` | The learner says they already know an unstarted concept | 8 (6 to 10) | Pass at 80%; a fail records nothing |
| `placement` | First run only | exactly 6 | One per probe concept, see `onboarding.md` |

The brief's `plan` gives the count, the mix and the difficulty range for this learner. Standard mix for ten: four at the learner's level, two a little below (reinforcement), two a little above (stretch), two transfer questions that use the concept in an unfamiliar context. Transfer questions matter: a quarter of mastery comes from them, so every standard, review and test-out quiz needs at least one, and two where the count allows.

## The quiz file

A JSON array of question objects. Three types.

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

Fields: `prompt` (required), `explanation` (shown only after grading), `difficulty` 1 to 5, `is_transfer`. Ids are assigned by the engine (`q1`, `q2`, ...) in file order. `misconception` on a wrong option and `common_wrong` on a fill-in are optional but valuable: they let the engine name the misconception automatically when the learner picks that answer. Use labels from the brief's `error_patterns` where one fits; otherwise a short snake_case label of your own. Placement questions also carry `"concept_id"`.

## Authoring rules

These protect fairness. A learner marked wrong by a badly built question loses trust in the whole record.

- **Multiple choice:** four options, exactly one correct. Wrong options should each be what a specific misconception produces, not random numbers. Vary the position of the correct option.
- **Fill in the blank:** only when the answer is a single number or a short unambiguous token. List every accepted form you can think of in `blanks` (`"1/2"` and `"0.5"` already match each other; a rounded decimal such as `"0.33"` does not match `"1/3"`, so list it if you would accept it). State the expected form or precision in the prompt ("round to two decimal places", "give an exact value"). If the answer is an expression, a pair, several roots, or could be written many ways, use `free_response` instead; the engine compares non-numeric blanks as text and will send anything it cannot read to you to judge.
- **Free response:** for explanations, derivations, multi-part problems. Always write the rubric as enumerated points, as in the example: it keeps grading consistent over months and makes partial credit explainable. Suit it to the learner: at low mastery, avoid long proofs and multi-step derivations; answers should be achievable in one to three minutes.
- **Difficulty by band:** low mastery, difficulty 1 to 2, more conceptual and definitional; mid, 2 to 3, procedural and applied; high, 3 to 5, analysis, proof and transfer.
- **Type mix:** at least two different types in a standard quiz. Computational topics lean on fill-in and multiple choice; conceptual topics on multiple choice; derivations on free response.
- **Aim at this learner:** if the brief has `mistakes`, include two or three questions probing those exact misunderstandings, worded differently from the originals.
- **Fresh every time:** never reuse a previous quiz's questions. The last review revealed those answers; the engine rejects an identical set.
- **No charts in questions** and no answer-revealing hints in prompts. Never require unreasonable precision.
- **Check your own key** as you write: work each question before you seal it. Then `quiz new`. Warnings in its result are worth acting on (for example a blank the checker can only compare as text).

Write the quiz file with a file-writing tool, not by echoing JSON through the shell.

## Presenting the sheet

`quiz new` returns the learner-safe `questions` (ids, prompts, options). Present exactly those:

- Number them 1 to N. For multiple choice, list the options with their letters.
- Ten questions read best as two messages of five ("part 1 of 2"); wait for the answers to part 1 before sending part 2, **without commenting on part 1**. Five or fewer go in one message.
- Say once: answer all of them in one reply, any clear format ("1. b, 2. 4, 3. ..."), working on paper is encouraged, and a blank is fine.
- Do not reveal which questions are stretch or transfer, and do not show difficulty.
- Between the sheet and the final submit, your replies contain no verdicts, no hints, no "nice", no "careful with number 3". A neutral "Got it, here is part 2" is right.

## Collecting answers

Map the learner's reply to ids and write the answers file with a file-writing tool:

```json
{"answers": {"q1": "b", "q2": "4", "q3": "Rate is 2 per km because ... so the fee is 5."}}
```

- Multiple choice: the option letter.
- Copy typed answers exactly as written, including their working for free response. Do not tidy, correct or complete them.
- If an answer is unreadable or it is unclear which question it belongs to, ask once, neutrally.
- If questions are missing, ask once whether they want to answer or leave them blank. Then `quiz submit --file <answers.json> --blank-rest`.
- If the learner asks for a hint or whether something is right: "I'll go through everything with you as soon as you've finished. If you're stuck, leave it blank and we'll look at it together afterwards."
- If the learner wants to stop mid-quiz, leave it pending; `quiz status` restores it next time (it expires after 48 hours with no penalty). `quiz discard` abandons it.

## Verifying and judging

`quiz submit` returns three lists, for you only. Do this work silently, before telling the learner anything.

**`to_verify`** - objective answers the key marks wrong. For each, solve the question yourself from scratch, then compare:
- The key is right and the learner is wrong: leave it, and diagnose the misconception.
- Your key was wrong, or the question was ambiguous enough that the learner's reading is reasonable: override with basis `key_error`.
- The learner's answer is mathematically equivalent to the key in a form the checker did not recognise: override with basis `equivalent_answer`.

**`to_judge`** - free responses and fill-ins the checker could not read.
- Free response: score from 0 to 1 as the fraction of rubric points earned. Judge the mathematics, not the handwriting: accept any valid method, notation or level of formality that the question did not explicitly constrain. Do not give credit for a correct final answer with reasoning that is wrong where the rubric asks for reasoning. 0.7 or above counts as correct. Be consistent: the same answer should get the same score next month. If you genuinely cannot tell what they meant, score what is clearly demonstrated and say so in the feedback.
- Uncertain fill-in: decide `correct` or `incorrect` by whether it matches an accepted answer in substance.

**Every answer that ends up wrong** gets a diagnosis: an `error_pattern` (prefer a label from the concept's `error_patterns`; otherwise a short snake_case label) and a one-line `note` saying what they actually did ("divided only the first term by 2"). These become the `mistakes` in future briefs, so write the note for the tutor who teaches this learner next week. A blank answer needs no pattern.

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

- A free response needs `score` (and should have `feedback`).
- An uncertain fill-in needs `verdict`.
- An override needs `override: "correct"` and a `basis`.
- A wrong objective answer may carry `error_pattern` and `note` (do supply them).
- Items that were automatically correct need nothing.
- `felt` is optional: `"hard"` if the learner said the quiz was a struggle or needed two or more extra explanations in the lesson. It makes the next review come a little sooner.

Then `quiz record --file <judgements.json>`.

## Reviewing results

The record result contains `score`, `passed`, `review` (one entry per question), `mastery`, `schedule`, `xp`, `unlocked`, `next_up` and `say`.

1. Lead with the score, stated plainly.
2. Go through the wrong answers only: the question, what they wrote, the correct answer (the result includes it for objective questions), and a short explanation aimed at the diagnosed misconception. For free responses, say what earned credit and what was missing. If the same misconception caused several misses, treat them together and name the pattern.
3. One line on what they did well, if it is specific and true.
4. Say what the result means, using `say`: whether the concept is complete, when it comes back, what opened up. Be straightforward about a non-pass: it is information, not failure, and the review tomorrow is how the method works.
5. Mention XP or a level only if `xp` is non-empty, and briefly.

The learner's `quizzes/` folder gets a written report of the same review, which they can reread.

A pass is 80% or better. Completing a concept needs a little more than a bare pass on the first quiz (for a ten-question quiz, nine right with both transfer questions among them, or a pass followed by a good review), because mastery also weighs consistency and transfer. `engine.md` has the details if a learner asks.

## Amending

If the learner disputes a result after the review, take it seriously and re-derive. If they are right:

```json
{"q4": {"verdict": "correct", "basis": "key_error"}}
```

`ETTA quiz amend <quiz_id> --file <changes.json>` with basis `key_error`, `equivalent_answer`, or `regrade` (for a free response: add `"score": 0.8`). The engine recomputes the concept from before that quiz. Amending works only on the most recent quiz of a concept and only upwards. If they are not right, explain why with the working; do not amend to be agreeable, because an inflated record sends them into material they are not ready for.

## One-at-a-time style

If `quiz_style` is `one` (the learner prefers a conversational quiz, or is on a phone), ask one question per message and collect each answer, still with no verdict or comment on any of them, and still submit them all together at the end in one `quiz submit`. Everything else is the same.
