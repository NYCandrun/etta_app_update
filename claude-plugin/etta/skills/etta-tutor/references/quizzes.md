# Writing and giving a quiz

A quiz is a measurement: the record it feeds decides what the learner is shown next, so an unfair, leaky or mis-graded quiz does lasting harm. That is why the key is sealed and nothing is said until every answer is in.

Contents: kinds · the quiz file · authoring rules · numbers, units and tolerance · figures · presenting the sheet · collecting answers · one-at-a-time style

Read this before you write the first quiz of a sitting. It takes a quiz as far as the answers being in; `judging.md` takes it from there (read it before you judge the first quiz of a sitting). A test-out, a check, a mixed or milestone sheet and any quiz on a capstone have rules of their own on top of these, in `quiz-kinds.md`; correcting a quiz after it is recorded is in `amending.md`.

## Kinds

| Kind | When | Questions | Notes |
|---|---|---|---|
| `standard` | First quiz after a lesson, or a full re-quiz | 10 (8 to 12) | Mix below; at least one transfer question |
| `review` | A concept due for review | 5 (4 to 6) | At least one transfer question |
| `retry` | Same day, after going through the misses of a quiz that did not complete the concept | 4 (3 to 5) | Aimed at the misses; counts like any quiz, so mastery can fall (when it is offered: "What the result means" in `judging.md`) |
| `placement` | First run, or later after a skip | exactly 6 | One per probe concept, see `onboarding.md` |
| `testout`, `check`, `mixed`, `milestone` | | | In `quiz-kinds.md`: read its section first |

The brief's `plan` gives the count, the mix and the difficulty range for this learner; follow it. Standard mix for ten: four at the learner's level, two a little below, two a little above, and two transfer questions. `plan.difficulty` is the span for the whole quiz, and the mix sits inside it: "a little below" at the bottom of the span, at-level questions across it, "a little above" at its top. "Level" means this learner's band on this concept, not their place in the course, and "below" always means an easier question on this same concept, never a question on a prerequisite. A transfer question uses a setting this learner has not met on this concept, in a lesson or a quiz (the brief's `recent_transfer` lists recent ones), and leaves them to find the mathematics: it does not name the method or hand over the expression. A missed question retested in its own setting is at-level, not transfer. Transfer questions carry a quarter of mastery, so a standard, review or test-out quiz without one is rejected, and a standard quiz or a test-out with one where the plan asks for two draws a warning.

## The quiz file

A JSON array of question objects (or `{"questions": [...]}`), of three types:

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
   "prompt": "A taxi charges a fixed fee plus a rate per kilometer. Two trips cost 11 for 3 km and 17 for 6 km. Find the fee and the rate, showing your reasoning.",
   "rubric": "1 point: sets up two equations in two unknowns. 2 points: finds the rate (2 per km). 2 points: finds the fee (5). 1 point: reasoning is shown and coherent.",
   "explanation": "17 - 11 = 6 for 3 extra km, so 2 per km; 11 - 3(2) = 5 fixed fee.",
   "difficulty": 2, "is_transfer": true}
]
```

Fields: `prompt` (required), `explanation` (shown only after grading), `difficulty` 1 to 5, `is_transfer`. The engine numbers questions `q1`, `q2`, ... in file order. `misconception` on a wrong option and `common_wrong` on a fill-in are optional but valuable: they name the misconception automatically when the learner picks that answer. Use a label from the brief's `error_patterns` only where it fits exactly, and judge with the same label when the learner picks that option; otherwise write a short snake_case label. Placement, mixed, milestone and capstone test-out questions also carry `"concept_id"`. A fill-in may carry `"tolerance"`; any question may carry `"chart"` (both below). A key the engine does not know, in a question, an option or a `common_wrong` entry, is refused by name (`E_BAD_QUIZ`), and so is an `is_transfer` that is not `true` or `false`: a misspelled field is never dropped in silence.

Write the file with a file-writing tool, not through the shell. It holds the answer key, and some hosts show what a tool writes: Claude Code prints the first ten lines of a new file and every change to an old one. So start the file with 12 empty lines, and write a corrected quiz whole, under a new name, never as an edit. Write it to the scratch folder, seal it after any teaching and before you present the sheet, and never quote or summarize it. `quiz new` deletes the file once the quiz is sealed (`input_removed: true`). A file in the learner's Etta folder or the skill's folder is refused (`E_BAD_FILE`) and nothing is sealed; a refused quiz leaves the file. The learner hears about this file once, at setup (`onboarding.md`, step 4); never repeat it.

**If the learner saw the key.** If they say, or it is plain, that they saw the file or an answer before `quiz submit`, do not submit: `quiz discard` (it works after `quiz save` too), say in one neutral sentence that a fresh quiz is coming, and write new problems, not reworded copies. If it comes out only after `quiz submit`, record the quiz, say plainly that the result may show more than they know, save a `note`, and quiz the concept afresh next sitting. Never mark a seen answer `set_aside`: the report would give a false reason.

## Authoring rules

These protect fairness: a learner marked wrong by a badly built question loses trust in the whole record.

- **American English:** the engine refuses a quiz whose prompt, options, explanation or rubric is not in American English (spelling, wording, or a date with the day first), and says what to write instead. Accepted answers in `blanks` are not checked, so a learner's British spelling can still be accepted.
- **Multiple choice:** four options, exactly one correct, each wrong one what a specific misconception produces. Vary the position of the correct option: with four or more multiple-choice questions, the right option in the same place every time draws a warning. Two options with the same text are refused (`E_BAD_QUIZ`), and a wrong option equal in value to the right one (`0.5` beside `1/2`) draws a warning: the learner who picks it would be marked wrong.
- **Fill in the blank:** only for a single number or a short unambiguous token. List every accepted form in `blanks` (`"1/2"` and `"0.5"` match each other; `"0.33"` does not match `"1/3"`, so list it if you would accept it), and state the expected form in the prompt ("exact value", "to two decimal places"). The list holds the ways of writing one answer, never one entry for each gap or each root: any one entry alone earns full credit, so `quiz new` warns when two entries are different values and refuses a prompt with two gaps keyed that way. A blank is compared by value, so it cannot test a form ("simplify", "in lowest terms", "in scientific notation" or "factor" in a fill-in prompt draws a warning): ask about a form with multiple choice or free response. An expression, a pair, several roots or anything that could be written many ways is a `free_response`; non-numeric blanks are compared as text.
- **Free response:** for explanations, derivations and multi-part problems. The rubric is enumerated points, one for each thing the prompt asks for (a reason asked for is a point), weighted so that a wrong final answer cannot reach 0.7. A part that builds on an earlier one says "use your answer from (a)", and its rubric credits correct work on the learner's own earlier result ("1 point: applies Pythagoras correctly to the legs found in (a)"), so one early slip costs only its own points; a part that must not depend on an earlier slip gets its own starting data. At low mastery, or when the profile asks for short work, keep to one part and one to three minutes.
- **Difficulty by band:** low 1 to 2, conceptual and definitional; mid 2 to 3, procedural and applied; high 3 to 5, analysis and proof (transfer questions belong to every band). On this concept, 1 recalls a definition or a fact, 2 takes one familiar step, 3 takes several steps, 4 combines ideas in a way not yet practiced, 5 asks for a whole proof or derivation (one step of one is 3).
- **Type mix:** at least two types in a standard quiz.
- **Every question a different one:** the engine refuses (`E_BAD_QUIZ`, naming both) a quiz in which two questions are word for word the same; the same thing asked twice measures it once and counts it twice.
- **Stay on the concept, aimed at this learner:** every marked question tests one of `concept.objectives` and needs nothing beyond this concept and its prerequisites; a transfer question changes the setting, not the skills. Probe two or three of the brief's `mistakes` that fall within those objectives, as new problems, not reworded copies; one marked `settled` is background, not a target. A mistake in a skill a later concept teaches (sign rules or reducing fractions under Real Number System, for example) gets a sentence of re-teaching, never a marked question here.
- **Test what was taught:** a quiz straight after a lesson asks only kinds of problem the lesson showed or the learner tried; if an objective was cut short, teach it first rather than testing it cold.
- **Fresh every time:** a review shows the learner every answer, so each quiz needs new problems, not new wording: new numbers and a new setting, never a lesson's worked example or "your turn" problem. The engine refuses (`E_STALE_QUIZ`, naming the id and the earlier quiz) a question from any of the concept's last six quizzes or its last test-out, even under new wording when it keeps the earlier numbers or options and answer. A repeat you only notice when grading is set aside ("The judgments file" in `judging.md`).
- **No answer-revealing hints** anywhere on the sheet: not in a prompt or an option (write every option in the same form, with no note that applies the lesson's test), and no question's prompt or options may give away another's answer (check whenever questions share a function, figure or setting). No unreasonable precision.
- **Check every option, not only the key,** before you seal: work the right answer; make sure each wrong option is false (an unsimplified, rearranged or looser but still true form of the answer is right) and no two options are equal in value; and apply each named misconception to the problem to confirm it gives exactly that answer, or drop the label. A quiz that draws a warning is not sealed: `quiz new` refuses it (`E_QUIZ_WARNINGS`), lists the warnings and keeps the file. Correct each one that applies and call `quiz new` again. When those left do not fit what the questions ask, call it with `--accept-warnings`; an accepted warning comes back in `warnings`, and it is not a flaw to mention to the learner.

## Numbers, units and tolerance

- Say in the prompt, for each part, the form and precision you want, and the unit of a measured quantity ("in m/s, to 3 significant figures"). When a rounding rule can be read two ways (the nearest power of ten, say), state the rule or choose numbers where both readings agree. Do not mark a learner wrong for a unit they were not asked to give; do mark a wrong unit or an answer off by a power of ten.
- For a measured quantity (the physics subjects especially), add a relative tolerance to the fill-in, above 0 and at most 0.05 (`"tolerance": 0.01`): the checker accepts anything within that fraction of the key, so 9.8 and 9.81 both pass for g, and `quiz new` warns when a physics blank has none. A tolerance absorbs differences in constants and in rounded intermediate values. When the answer comes from exact numbers and the prompt names a rounding, leave it out or keep it under half a unit in the last place asked for, so that a wrong rounding is not accepted (`quiz new` warns when it is wider). With no tolerance the key must itself accept the rounded answer: `quiz new` warns when a prompt names a rounding and its key, rounded that way, would be marked wrong (`sqrt(2)` under "to 3 decimal places" needs `1.414` in `blanks`).
- Write numbers in blanks as `6.67*10^(-11)`; the checker does not read e-notation (`6.67e-11`), so a learner's e-notation comes to you to judge.
- A mixed number is read as one, in a blank and in an answer: `1 1/2` is 1.5. Any other two numbers side by side (`3 4`, `1 000`, `0,125`) are not read as a number, so write a large number in a blank as `12500`. Such an answer comes to you to judge, and so do an answer whose arithmetic divides by zero on the way (`1/(1/0)`) and a tiny nonzero answer to a key of exactly 0, with a tolerance or without (rounding residue, or a wrong small number: you decide which).
- In `to_verify` and `to_judge` a toleranced key reads like "9.81 (within 1%)".

## Figures

A question may show a graph: put a chart spec (the format in `charts.md`) in its `"chart"` field, never as a fenced block in the prompt. `quiz new` draws it to `charts/<quiz_id>-<qid>.svg`, and the question it returns carries `"figure": {"path", "table"}`: show the file where the host can display it. Always give the table with the question, shown or not.

- The chart is validated strictly: anything that cannot be drawn exactly as written, an unknown key included, is an error naming it. So is a picture that would not show what the spec asks for: a curve with nothing inside the plot, a one-point line, bar names cut until two read the same (`charts.md` has the rules).
- Titles, labels and series names are shown, so use neutral ones that do not give the answer away ("A", "B", "curve 1").
- Where the picture cannot be shown the table is all a learner has: for a function plot the values at a few round x; for a data chart every point in full, up to 40 rows; past that it says how many rows it shows, so keep a figure's data to 40 points.
- Write a figure question only when the returned `figure.table` alone answers it, or the learner has said they can see figures: a value or a comparison at a point always; shape, a root or an asymptote only when the rows show it (choose `domain` so it falls on a round x). After `quiz new`, read each figure's table against its question; if the table cannot settle it, `quiz discard` and ask without a figure.
- A quiz figure is only ever a chart spec. An objective that says "draw" or "sketch" is tested by a free response describing the figure, or by questions about it.

## Presenting the sheet

`quiz new` returns the learner-safe `questions` (ids, prompts, options, figures). Present exactly those, word for word, keeping each prompt's answer-form sentence ("Give a single number."), which lets the checker mark the answer; add only numbers and option letters:

- Number them 1 to N; list multiple-choice options with their letters.
- Send the whole sheet in one message, under "Part 1" and "Part 2" headings when there are more than six questions, so it is easier to read; it is still answered in one reply. A learner who wants one question at a time can have the one-at-a-time style (below).
- (With `first_quiz` in the status, first do step 6 of `onboarding.md`.) Say how to answer using the `say` that `quiz new` returns: all answers in one reply, numbered to match the questions; work on paper welcome; a photo of it fine; a blank allowed but marked wrong. Never write an example answer with letters or numbers in it: one made up straight after writing the key tends to copy the key, and in testing it did in most sittings.
- Do not reveal which questions are stretch or transfer, and do not show difficulty.
- From the sheet's message to the submit, say nothing that grades or reminds: no "careful with number 3", no "check your signs". A rule repeated above the sheet is a hint too: say there only that their last answer was right; more goes in a message before it. "Got it" is neutral. If the learner asks for a hint: "I'll go through everything with you as soon as you've finished. If you're stuck, leave it blank and we'll look at it together afterward."

## Collecting answers

Map the reply to ids and write the answers file:

```json
{"answers": {"q1": "b", "q2": "4", "q3": "Rate is 2 per km because ... so the fee is 6."}}
```

- Multiple choice: the option letter (the report shows that option's text). If the learner also restated their choice ("c, i.e. x in (1, 7)") and it does not match the option, ask once, neutrally, which they meant. A value or words written instead of a letter are recorded exactly: an option's exact text is matched automatically, letter case included (`5 mW` is not `5 MW`), and anything else, the right option in another capitalization too ("I think b" and "b?" as well), comes to you in `to_verify` with the `options`, the right option's `key_id` and a `note`, where you override with `equivalent_answer` when it equals or plainly means the right option (and tell the learner once that writing the value is fine). "None of these" is recorded as written and marked wrong; `to_verify` is where you find out whether they caught a broken key.
- Copy typed answers character for character, units and work included: "3.77 m/s" is recorded as "3.77 m/s", not "3.77". Work written beside a short answer is part of the answer ("8, since the root of 30 is between 5 and 6" stays whole); that it then comes to you to judge is never a reason to trim it. Do not tidy, correct or complete them; the checker hands anything it cannot read to you, and the units are part of the record. One answer holds at most 4,000 characters; a longer one is refused, never cut (`E_BAD_ANSWERS` names the question and its length, and nothing is saved): send it again without what does not count toward the answer (the question copied out, crossed-out attempts), keeping every step and the conclusion as the learner wrote them.
- **A photo is an answer.** Transcribe what the learner actually wrote, faithfully, including slips; do not read it charitably into the right answer. If something is illegible, ask once, neutrally, which they meant.
- If an answer is unclear, or it is unclear which question it belongs to, ask once.
- If they saw an answer: "If the learner saw the key" above, before you submit.
- If a question asks for a number and the reply is an expression still to be worked out (`12+8`, or the question's own `3*4+2^3`), ask once, neutrally, for a single number before you submit: the checker compares values, so it would credit the expression.
- If questions are missing, ask once whether they want to answer or leave them blank, then `quiz submit --file <answers.json> --blank-rest`. A blank counts as wrong. Say which you are doing.
- A second `quiz submit` replaces the answers, and it is only for your own transcription mistakes (an answer mapped to the wrong question, a slip in copying): never for an answer the learner changes after anything has been said about the results.
- If the learner has to stop mid-quiz (they have to go, rather than being done with it), leave it pending and keep what they gave with `quiz save --file <answers.json>`. Next time `quiz status` shows the questions and the saved answers: present the unanswered ones, and say the saved ones stand unless the learner wants to change them. An unsubmitted quiz expires 10 days after it was written, with nothing recorded, and saving answers does not extend that: when `status` shows `expired_quiz`, or the next `quiz new` or `quiz plan` warns that the expired quiz held saved answers, tell the learner plainly that those answers were not graded and do not count, before the fresh quiz; `quiz discard` abandons it, for a learner who would rather start something else. Submitted answers are a measurement already taken: the quiz never expires and cannot be discarded (`E_ANSWERS_IN`), and `quiz submit` with no file shows the lists again so that it can be recorded. Those lists, and `quiz record`, check the answers afresh, so they hold for answers submitted before the skill was updated. If the corrected checker now marks wrong an answer it credited at submission, `quiz record` waits for you (`E_MISSING_JUDGMENT` names it): find it in `to_verify`, re-derive it, and give its `error_pattern`, or override it if it is right.

## One-at-a-time style

If `quiz_style` is `one` (a conversational quiz, or a learner on a phone), ask one question per message and collect each answer, still with no verdict or comment, and submit them all together at the end in one `quiz submit`.
