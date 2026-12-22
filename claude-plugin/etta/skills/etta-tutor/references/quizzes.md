# Quizzes

A quiz is a measurement: the record it feeds decides what the learner is shown next, so an unfair, leaky or mis-graded quiz does lasting harm. That is why the key is sealed and nothing is said until every answer is in.

Contents: kinds · the quiz file · authoring rules · numbers, units and tolerance · figures · presenting the sheet · collecting answers · verifying and judging · the judgments file · what the result means · reviewing results · checks · mixed and milestone sheets · amending · one-at-a-time style

## Kinds

| Kind | When | Questions | Notes |
|---|---|---|---|
| `standard` | First quiz after a lesson, or a full re-quiz | 10 (8 to 12) | Mix below; at least one transfer question |
| `review` | A concept due for review | 5 (4 to 6) | At least one transfer question |
| `retry` | Same day, after going through the misses of a quiz that did not complete the concept | 4 (3 to 5) | Aimed at the misses; counts like any quiz, so mastery can fall; the plan offers one a day, and there is no daily limit if the learner wants to keep going |
| `testout` | The learner says they already know a concept never quizzed | 8 (6 to 10); a capstone 10 | Pass at 80% with at least 6 counted answers; one a day per concept, and a longer wait after each fail; a fail changes no mastery or schedule |
| `check` | A placed concept, before something that builds on it | exactly 6 | At most 1 transfer question; ask without teaching |
| `placement` | First run, or later after a skip | exactly 6 | One per probe concept, see `onboarding.md` |
| `mixed` | Three or more reviews due | 3 per concept (2 to 4) | Sheet: needs `quiz plan` first |
| `milestone` | Monthly look back, when `session` shows it due | 2 per concept (1 to 3) | Sheet: needs `quiz plan` first |

The brief's `plan` gives the count, the mix and the difficulty range for this learner; follow it. Standard mix for ten: four at the learner's level, two a little below, two a little above, and two transfer questions. `plan.difficulty` is the span for the whole quiz, and the mix sits inside it: "a little below" at the bottom of the span, at-level questions across it, "a little above" at its top. "Level" means this learner's band on this concept, not their place in the course, and "below" always means an easier question on this same concept, never a question on a prerequisite. A transfer question uses a setting this learner has not met on this concept, in a lesson or a quiz (the brief's `recent_transfer` lists recent ones), and leaves them to find the mathematics: it does not name the method or hand over the expression. A missed question retested in its own setting is at-level, not transfer. Transfer questions carry a quarter of mastery, so a standard, review or test-out quiz without one is rejected, and a standard quiz or a test-out with one where the plan asks for two draws a warning.

**A capstone's quizzes** stand for a whole subject: its standard quiz, reviews and test-out spread their questions across the modules in `plan.modules`. With more modules than questions, not every module gets its own question, and each transfer question combines modules; describe it to the learner that way. A test-out pass places the subject's concepts and the earlier subjects' concepts beneath them. A capstone test-out may be taken in any order; before one, tell the learner what the plan's note says a pass would place, subject by subject, so they decide knowingly. Give each test-out question the `"concept_id"` it tests, so a miss is kept as a mistake on that concept, pass or fail. `quiz new` warns, without refusing, when questions name no concept or the named concepts sit in under half of the modules the questions could reach: for a warning that applies, `quiz discard` and seal a fairer spread. After a pass, name the questions missed, say their topics are placed, not taught, and offer a lesson or a check on them now; never promise they will be taught later. A placed concept is checked later only when a new lesson builds directly on it, so the test-out itself has to be a fair test of the subject.

A test-out never credits anything that rests on a later subject, because passing one subject is no evidence for a later one. Only thermodynamics is affected: its quantum-statistics topics rest on quantum mechanics, so its capstone test-out leaves them out (`plan.leave_out` lists them) and asks nothing about them. A pass credits neither those topics nor the capstone itself; they are taught once quantum mechanics is held. Pass on what the result's `say` explains, so the gap does not look like a failure.

**A test-out on a single concept** credits its unstarted prerequisites in its own subject only (a prerequisite whose lesson has begun is not unstarted: it stays in progress), and is refused (`E_TESTOUT_TOO_FAR`) while it rests on another subject the learner does not hold; the fix names that subject's capstone test-out. A fail is still information: its mistakes are kept for the lesson and its questions count as used, so a second test-out needs new ones. It opens the next day, the one after that 3 days after the second fail, and from the third fail on 7 days later (`E_TESTOUT_LIMIT` until then; the result's `say` and the refusal's fix name the day). Tell the learner the day, and offer the lesson meanwhile.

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

Write the file with a file-writing tool, not by echoing JSON through the shell. It holds the answer key, and some hosts show what a tool writes (in a permission prompt, the transcript or an expandable tool block). So write it to the scratch folder, seal it after any teaching and before you present the sheet, and never quote or summarize it. Once `quiz new` has sealed the quiz the engine deletes the file (`input_removed: true`), so the key does not linger. A file in the learner's Etta folder or the skill's folder is refused (`E_BAD_FILE`) and nothing is sealed; a refused quiz (`E_BAD_QUIZ`, say) leaves the file for you to fix. The learner hears about this file once, at setup (`onboarding.md`, step 4); never repeat it.

## Authoring rules

These protect fairness: a learner marked wrong by a badly built question loses trust in the whole record.

- **American English:** the engine refuses a quiz whose prompt, options, explanation or rubric is not in American English (spelling, wording, or a date with the day first), and says what to write instead. Rewrite it and call `quiz new` again. Accepted answers in `blanks` are not checked, so a learner's British spelling can still be accepted.
- **Multiple choice:** four options, exactly one correct, each wrong one what a specific misconception produces. Vary the position of the correct option: with four or more multiple-choice questions, the right option in the same place every time draws a warning. Two options with the same text are refused (`E_BAD_QUIZ`), and a wrong option equal in value to the right one (`0.5` beside `1/2`) draws a warning: the learner who picks it would be marked wrong.
- **Fill in the blank:** only for a single number or a short unambiguous token. List every accepted form in `blanks` (`"1/2"` and `"0.5"` match each other; `"0.33"` does not match `"1/3"`, so list it if you would accept it), and state the expected form in the prompt ("exact value", "to two decimal places"). The list holds the ways of writing one answer, never one entry for each gap or each root: any one entry alone earns full credit, so `quiz new` warns when two entries are different values and refuses a prompt with two gaps keyed that way. A blank is compared by value, so it cannot test a form ("simplify", "in lowest terms", "in scientific notation" or "factor" in a fill-in prompt draws a warning): ask about a form with multiple choice or free response. An expression, a pair, several roots or anything that could be written many ways is a `free_response`; non-numeric blanks are compared as text.
- **Free response:** for explanations, derivations and multi-part problems. The rubric is enumerated points, one for each thing the prompt asks for (a reason asked for is a point), weighted so that a wrong final answer cannot reach 0.7. A part that builds on an earlier one says "use your answer from (a)", and its rubric credits correct work on the learner's own earlier result ("1 point: applies Pythagoras correctly to the legs found in (a)"), so one early slip costs only its own points; a part that must not depend on an earlier slip gets its own starting data. At low mastery, or when the profile notes ask for short work, keep to one part and one to three minutes.
- **Difficulty by band:** low 1 to 2, conceptual and definitional; mid 2 to 3, procedural and applied; high 3 to 5, analysis and proof (transfer questions belong to every band). The number describes a question on this concept: 1 recalls a definition or a fact, 2 takes one familiar step, 3 takes several steps, 4 combines ideas in a way not yet practiced, 5 asks for a proof or a derivation.
- **Type mix:** at least two types in a standard quiz.
- **Every question a different one:** the engine refuses (`E_BAD_QUIZ`, naming both) a quiz in which two questions are word for word the same; the same thing asked twice measures it once and counts it twice.
- **Stay on the concept, aimed at this learner:** every marked question tests one of `concept.objectives` and needs nothing beyond this concept and its prerequisites; a transfer question changes the setting, not the skills. Probe two or three of the brief's `mistakes` that fall within those objectives, as new problems, not reworded copies; one marked `settled` is background, not a target. A mistake in a skill a later concept teaches (sign rules or reducing fractions under Real Number System, for example) gets a sentence of re-teaching, never a marked question here.
- **Test what was taught:** a quiz straight after a lesson asks only kinds of problem the lesson showed or the learner tried; if an objective was cut short, teach it first rather than testing it cold.
- **Fresh every time:** a review shows the learner every answer, so each quiz needs new problems, not new wording: new numbers and a new setting, never a lesson's worked example or "your turn" problem. The engine refuses (`E_STALE_QUIZ`, naming the id and the earlier quiz) a question from any of the concept's last six quizzes or its last test-out, even under new wording when it keeps the earlier numbers or options and answer. A repeat you only notice when grading is set aside ("The judgments file").
- **No answer-revealing hints** anywhere on the sheet: not in a prompt or an option (write every option in the same form, with no note that applies the lesson's test), and no question's prompt or options may give away another's answer (check whenever questions share a function, figure or setting). No unreasonable precision.
- **Check every option, not only the key,** before you seal: work the right answer; make sure each wrong option is false (an unsimplified, rearranged or looser but still true form of the answer is right) and no two options are equal in value; and apply each named misconception to the problem to confirm it gives exactly that answer, or drop the label. A quiz that draws a warning is not sealed: `quiz new` refuses it (`E_QUIZ_WARNINGS`), lists the warnings and keeps the file. Correct the file for each warning that applies and call `quiz new` again. When the ones left do not fit what the questions ask, call it again with `--accept-warnings`; an accepted warning comes back in `warnings`, and it is not a flaw to mention to the learner.
- **A test-out's key is checked twice.** A test-out places topics the learner will never be taught (a capstone's, a whole subject), and an answer that matches a wrong key is credited with nothing to notice it. So after `quiz new` and before you present the sheet, solve every returned question again without looking at your key, or, when there is an `answer-checker` agent, give it the questions without the key and compare. If an answer differs from your key, find which is right; if the key was wrong, `quiz discard`, correct the question and seal it again. An ordinary quiz does not need this.

## Numbers, units and tolerance

- Say in the prompt what form and precision you want, and the unit if the answer is a measured quantity ("in m/s, to 3 significant figures"). When a rounding rule can be read two ways (the nearest power of ten, say), state the rule or choose numbers where both readings agree. Do not mark a learner wrong for a unit they were not asked to give; do mark a wrong unit or an answer off by a power of ten.
- For a measured quantity (the physics subjects especially), add a relative tolerance to the fill-in, above 0 and at most 0.05 (`"tolerance": 0.01`): the checker accepts anything within that fraction of the key, so 9.8 and 9.81 both pass for g, and `quiz new` warns when a physics blank has none. A tolerance absorbs differences in constants and in rounded intermediate values. When the answer comes from exact numbers and the prompt names a rounding, leave it out or keep it under half a unit in the last place asked for, so that a wrong rounding is not accepted (`quiz new` warns when it is wider). With no tolerance the key must itself accept the rounded answer: `quiz new` warns when a prompt names a rounding and its key, rounded that way, would be marked wrong (`sqrt(2)` under "to 3 decimal places" needs `1.414` in `blanks`).
- Write numbers in blanks as `6.67*10^(-11)`; the checker does not read e-notation (`6.67e-11`), so a learner's e-notation comes to you to judge.
- A mixed number is read as one, in a blank and in an answer: `1 1/2` is 1.5. Any other two numbers side by side (`3 4`, `1 000`, `0,125`) are not read as a number, so write a large number in a blank as `12500`. Such an answer comes to you to judge, and so do an answer whose arithmetic divides by zero on the way (`1/(1/0)`) and a tiny nonzero answer to a key of exactly 0, with a tolerance or without (rounding residue, or a wrong small number: you decide which).
- In `to_verify` and `to_judge` a toleranced key reads like "9.81 (within 1%)".

## Figures

A question may show a graph: put a chart spec (the format in `charts.md`) in its `"chart"` field, never as a fenced block in the prompt. `quiz new` draws it to `charts/<quiz_id>-<qid>.svg`, and the question it returns carries `"figure": {"path", "table"}`: show the file where the host can display it, and the table where it cannot.

- The chart is validated strictly: anything that cannot be drawn exactly as written, an unknown key included, is an error naming it. So is a picture that would not show what the spec asks for: a curve with nothing inside the plot, a one-point line, bar names cut until two read the same (`charts.md` has the rules).
- Titles, labels and series names are shown, so use neutral ones that do not give the answer away ("A", "B", "curve 1").
- The table is all a learner has where the picture cannot be shown. For a function plot it lists the values at a few round x, so a "read the value at x = 2" question can be answered from it. For a data chart it lists every point in full, up to 40 rows; past that it says how many rows it shows, so keep a figure's data to 40 points. Prefer questions about shape, intercepts, comparison and trend.

## Presenting the sheet

`quiz new` returns the learner-safe `questions` (ids, prompts, options, figures). Present exactly those, word for word, keeping each prompt's answer-form sentence ("Give a single number."), which lets the checker mark the answer; add only numbers and option letters:

- Number them 1 to N; list multiple-choice options with their letters.
- Send the whole sheet in one message, under "Part 1" and "Part 2" headings when there are more than six questions, so it is easier to read; it is still answered in one reply. A learner who wants one question at a time can have the one-at-a-time style (below).
- Say how to answer using the `say` that `quiz new` returns: all answers in one reply, numbered to match the questions; working on paper welcome; a photo of it fine; a blank allowed but marked wrong. Never write an example answer with letters or numbers in it: one made up straight after writing the key tends to copy the key, and in testing it did in most sittings.
- Do not reveal which questions are stretch or transfer, and do not show difficulty.
- Between the sheet and the submit, say nothing that grades: no "nice", no "careful with number 3", and no general reminder such as "check your signs": habits are coached in lessons and in the review of results, where a slip can be shown. A neutral "Got it" is right. If the learner asks for a hint: "I'll go through everything with you as soon as you've finished. If you're stuck, leave it blank and we'll look at it together afterward."

## Collecting answers

Map the reply to ids and write the answers file:

```json
{"answers": {"q1": "b", "q2": "4", "q3": "Rate is 2 per km because ... so the fee is 6."}}
```

- Multiple choice: the option letter (the report shows that option's text). If the learner also restated their choice ("c, i.e. x in (1, 7)") and it does not match the option, ask once, neutrally, which they meant. A value or words written instead of a letter are recorded exactly: an option's exact text is matched automatically, letter case included (`5 mW` is not `5 MW`), and anything else, the right option in another capitalization too ("I think b" and "b?" as well), comes to you in `to_verify` with the `options`, the right option's `key_id` and a `note`, where you override with `equivalent_answer` when it equals or plainly means the right option (and tell the learner once that writing the value is fine). "None of these" is recorded as written and marked wrong; `to_verify` is where you find out whether they caught a broken key.
- Copy typed answers character for character, units and working included: "3.77 m/s" is recorded as "3.77 m/s", not "3.77". Do not tidy, correct or complete them; the checker hands anything it cannot read to you, and the units are part of the record. One answer holds at most 4,000 characters; a longer one is refused, never cut (`E_BAD_ANSWERS` names the question and its length, and nothing is saved): send it again without what does not count toward the answer (the question copied out, crossed-out attempts), keeping every step and the conclusion as the learner wrote them.
- **A photo is an answer.** Transcribe what the learner actually wrote, faithfully, including slips; do not read it charitably into the right answer. If something is illegible, ask once, neutrally, which they meant.
- If an answer is unclear, or it is unclear which question it belongs to, ask once.
- If a question asks for a number and the reply is an expression still to be worked out (`12+8`, or the question's own `3*4+2^3`), ask once, neutrally, for a single number before you submit: the checker compares values, so it would credit the expression.
- If questions are missing, ask once whether they want to answer or leave them blank, then `quiz submit --file <answers.json> --blank-rest`. A blank counts as wrong.
- A second `quiz submit` replaces the answers, and it is only for your own transcription mistakes (an answer mapped to the wrong question, a slip in copying): never for an answer the learner changes after anything has been said about the results.
- If the learner has to stop mid-quiz (they have to go, rather than being done with it), leave it pending and keep what they gave with `quiz save --file <answers.json>`. Next time `quiz status` shows the questions and the saved answers: present the unanswered ones, and say the saved ones stand unless the learner wants to change them. An unsubmitted quiz expires 48 hours after it was written, with nothing recorded, and saving answers does not extend that: when `status` shows `expired_quiz`, or the next `quiz new` or `quiz plan` warns that the expired quiz held saved answers, tell the learner plainly that those answers were not graded and do not count, before the fresh quiz; `quiz discard` abandons it, for a learner who would rather start something else. Submitted answers are a measurement already taken: the quiz never expires and cannot be discarded (`E_ANSWERS_IN`), and `quiz submit` with no file shows the lists again so that it can be recorded. Those lists, and `quiz record`, check the answers afresh, so they hold for answers submitted before the skill was updated. If the corrected checker now marks wrong an answer it credited at submission, `quiz record` waits for you (`E_MISSING_JUDGMENT` names it): find it in `to_verify`, re-derive it, and give its `error_pattern`, or override it if it is right.

## Verifying and judging

`quiz submit` returns, for your eyes only, `auto_correct`, `blank`, `to_verify` and `to_judge`. Do this work silently, before telling the learner anything.

**`to_verify`** - objective answers the key marks wrong. Solve each from scratch, then:
- The key is right and the learner is wrong: leave it, and diagnose the misconception.
- Your key was wrong, or the question was ambiguous and the learner's reading is reasonable: override with basis `key_error`. This includes "none of these" when your re-derivation agrees that no option was right. Add `feedback` with the right working: the saved report leaves out the explanation you wrote with that key and says the key was wrong or unclear, so your feedback is all the learner has there.
- The learner's answer is equivalent in a form the checker did not recognize: override with basis `equivalent_answer`. A decimal correctly rounded from an exact key (0.333 for 1/3, 1.414 for sqrt(2)) is equivalent unless the prompt asked for the exact value or for a precision the answer does not reach: a learner is not marked wrong for a form they were not asked to give.

If an `answer-checker` agent is available and you are unsure, give it the question and the learner's answer (not your key); do not mention it to the learner. Without one, solve it again by a different method before you decide.

**A key that credited a wrong answer.** If you see, now or later, that an answer in `auto_correct` matched a key that was itself wrong, or that the question had no right answer, leave the question out: `"set_aside": "invalid"` in its judgment (after recording: `quiz amend` with basis `invalid`). It then counts neither for nor against the learner in the score, the pass and mastery. The engine never turns a credited answer into a wrong one, and never use `repeat` for this: it would record a reason that is not true. Tell the learner plainly that the question was faulty and what the right answer is, and give the right working in `feedback`, because the report leaves out the explanation you wrote with that key. It is for a credited answer only: a right answer your wrong key marked wrong is credited with `key_error`, and an answer that is wrong in truth stays wrong, whatever the key said.

**`to_judge`** - free responses, fill-ins the checker could not read, and fill-ins that equal the key but only write back an expression the prompt shows (these carry a `note`).
- Free response: score 0 to 1 as the fraction of rubric points earned, not a percentage or a count of points: a score outside 0 to 1 is refused (`E_MISSING_JUDGMENT`; `E_BAD_AMEND` in an amendment), never cut down to 1. Judge the mathematics, not the handwriting; accept any valid method or notation the question did not constrain. Give follow-through credit at first grading, whether or not the learner asks for it. No credit for a right final answer reached by wrong reasoning where the rubric asks for reasoning. 0.7 or above counts as right. (Tell the learner "partly right, but not enough to count as correct", not the threshold.) Be consistent: the same answer should get the same score next month.
- Uncertain fill-in: `verdict` correct or incorrect, by whether it matches an accepted answer in substance (including within the stated tolerance and unit). A text answer that matches only when letter case, or a space between two letters, is ignored comes here too, since each can carry meaning (mW and MW, m s and ms); judge whether it does in this question.
- An answer that only restates the question (`3/8` for "Write 3/8 as a decimal") is incorrect: nothing was worked out. Mark it correct only when the question did not ask for that.
- Items may carry `misconception` when the answer matched a `common_wrong` entry.

**Every answer that ends up wrong** gets an `error_pattern` and a one-line `note` saying what they actually did ("divided only the first term by 2"). Work back from their answer: name a cause only if redoing the question with that slip gives exactly what they wrote. For the label: a habit already on this learner's record (the brief's `mistakes` or `recurring_patterns`) keeps that label, even from another concept. Otherwise use one of the concept's `error_patterns` only when it names what the learner actually did, and a short snake_case label of your own when none does: a near miss is worse than a new label, because later lessons aim at the wrong habit. Reuse an option's `misconception` only when it matches what they did. If no single slip fits, or the answer alone (a letter, a bare number) does not show how they got there, write "cause unclear" in the note and ask the learner in the review rather than guess. These become the `mistakes` in the future briefs, so write the note for the tutor who teaches this learner next week. A blank needs no pattern.

## The judgments file

```json
{"judgments": {
   "q3": {"score": 0.67, "feedback": "Equations and rate are right; the fee step has an arithmetic slip.", "error_pattern": "arithmetic_slip_in_back_substitution", "note": "found the rate 2, then wrote 11 - 6 = 6 for the fee"},
   "q5": {"override": "correct", "basis": "equivalent_answer", "feedback": "x = 4 is the same as 4."},
   "q7": {"verdict": "incorrect", "error_pattern": "confuses_slope_with_intercept", "note": "gave the y-intercept when asked for the rate"},
   "q8": {"error_pattern": "drops_negative_when_distributing", "note": "wrote 3x + 6 for 3(x - 2)"}
 },
 "felt": "hard"}
```

A free response needs `score`; an uncertain fill-in needs `verdict`; an override needs `"override": "correct"` and a `basis`; a wrong answer, objective or a free response under 0.7 (q3 above earned 4 of its 6 rubric points), should carry `error_pattern` and `note`. A blank is never credited, by the key, by override or by amendment (`E_BAD_JUDGMENT`). Give each question one entry: an answers, judgments or changes file that names a question twice (`q1` and `1`) is refused (`E_BAD_FILE`), and so is any file that writes one key twice in an object (`"q8"` twice, or two `score` keys in one judgment). A judgment holds only the keys named here and in the next paragraph: any other (`pattern` for `error_pattern`, say), or a judgment that is not an object, is refused by name (`E_BAD_JUDGMENT`) and nothing is recorded. `felt` is optional: `"hard"` (or `--felt hard`) if the learner said it was a struggle. It lowers the concept's ease, so its intervals grow more slowly from then on and a very solid concept loses its 30-day push; it does not bring the first review sooner. Then `quiz record --file <judgments.json>`, or `quiz record` alone when nothing needed judging.

Two marks change what an answer counts for. `"set_aside"` leaves a question out of the score and mastery, for one of two reasons: `"repeat"`, it repeated an earlier question, or `"invalid"`, the question or its key was wrong ("A key that credited a wrong answer" above). It is allowed on a right answer only, and never on a placement check. `"not_transfer": true` counts a question wrongly marked as transfer as an ordinary one, whatever the answer was: a miss in a new setting weighs more than an ordinary miss, so on a missed question the corrected label raises mastery. `quiz amend` takes the same marks later, as basis `repeat`, `invalid` or `not_transfer`. Mastery is then worked out again, and it can come out higher after a right answer was marked too: when the mark leaves a single new-setting answer in the record, that answer is no longer scored on its own, so mastery follows the plain share right, and `mastery.why` says so. Relay the result as it stands.

## What the result means

The record result carries `score`, `passed`, `review`, `undiagnosed` (only when a wrong answer was recorded with neither an `error_pattern` nor a `note`: the ids, and how to add the cause with a relabel), `mastery`, `gate`, `retry`, `schedule`, `xp`, `unlocked`, `projects_unlocked`, `badges`, `next_up`, `minutes_today`, `goal_met` and `say`. `say` is already true to the gate; relay it. `review` gives a right objective answer as its id and verdict only; `quiz review <quiz_id>` returns every question in full.

`score` counts answers right out of the total, the scale the pass uses; `score.partial_credit` lists written answers that earned partial credit without counting as right.

- `gate.cleared` true: the concept is complete (`gate.newly` if this quiz did it).
- `gate.cleared` false: not complete yet, and `gate.why` says why in one sentence. A pass that does not complete is common and normal.
- `retry.available` true: offer the short retry now (`brief --for retry`, kind `retry`, `retry.n` questions, `retry.n_transfer` of them fresh transfer questions; if `retry.can_complete` is false, say it is practice that cannot complete the concept today); the concept also comes back for review later. Never say there is nothing to do, and never suggest the learner has to stop for the day. When `retry.available` is false, today's offered retry is taken or not needed; another quiz is still allowed, as often as the learner likes. After a second miss in a row on the same concept the same day, the result carries `missed_twice_today: true` and its `say` gives the advice (re-teaching it from a different angle, a break, or another topic for a while, with the choice left to the learner); the concept's next brief carries `plan.missed_twice_today` too.

Values just after a first ten-question quiz with two transfer questions, for explaining a result, not predicting one (mastery to two places):

| Score | Mastery | Complete? |
|---|---|---|
| 10 of 10 | 1.0 | yes |
| 9 of 10 | 0.925; exactly 0.8 if the miss was a transfer question | yes |
| 8 of 10 | 0.85; 0.725 if a transfer question was missed | yes; no |
| 7 of 10 | 0.775 | no |
| 7 of 10 with a transfer question missed | 0.65 | no |

What a retry or review could do depends on the learner's whole recent record: relay `outlook` (in the result, and in review and retry briefs); never predict it. `mastery.why` says which answers entered and left the last 20.

## Reviewing results

1. Lead with the score as `say` gives it: answers right out of the total, which is what decides the pass. If `score.partial_credit` is present, name those questions in the same sentence and say that partial credit does not change the count ("9 of 10 right, plus half credit on question 10").
2. Go through the wrong answers: the question, what they wrote, the right answer, and a short explanation aimed at the diagnosed misconception; for a free response, what earned credit and what was missing. Treat several misses from one misconception together and name the pattern. Call a miss a slip only when the tested idea was right and the error lay elsewhere (arithmetic, copying). When the error is in the step being tested, or repeats a recorded mistake, name it kindly as the habit to work on, and do not call it fixed after one right answer. A description of the learner's habit must fit their recorded mistakes too, not only today's. If a wrong answer shows a habit the learner recognizes, save it with `note`.
3. One line on what they did well, if it is specific, true and visible in what they wrote.
4. What the result means, from `say` and `gate`; then what opened (the `unlocked` topics and `projects_unlocked`, always, and before any badge) and the next step (`retry`, `next_up`). `next_up` names today's next item, or the first item of the next study day (`on` gives its date). Give a review date here only when it is news (tomorrow, or a change); `schedule.next_review` is this concept's date only, and the wrap-up gives the next one. When `goal_met` is true the daily goal is reached: offer `next_up` as what comes next time, unless the learner wants to go on. Be straightforward about a non-pass: it is information, not failure.
5. A new level or badge in one short line, once; no routine XP.
6. Once a sitting, at the first review, say in words that a written report of each quiz is kept in the quizzes folder of their Etta folder. Give the file name only if they ask, never with internal codes. If the learner has said they do not open files, stop mentioning it and offer to show a report here in the chat.
7. Close with one line, every time, however short the sitting or eager the learner is to move on: "Any of those a guess? Tell me which and we'll go over it." Name any they said during the quiz that they guessed or asked about, and go over each guess named, by you or by them: a right answer that was a guess has not yet shown they can do it. It keeps its credit: never lower or amend an answer because it was a guess, or learners stop saying so. If going over it shows they cannot do it, save a `note` naming the concept and the question, on any kind of quiz, so the next review, check or lesson on it probes it; if they can explain it, nothing more is needed. That is not a note for every guess, only for one that showed a gap: the brief carries just the newest few notes.

If the result has `struggle`, read "When a learner is stuck" in `teaching.md`. A test-out pass reports `credited` (`n`, `by_domain`): say how many concepts were placed and that they show as placed, not yet checked, and pass on anything `say` names as left for later.

## Checks

A check measures whether a placed concept is really known, just before a lesson that builds on it. `brief <placed concept> --for check --before <the concept that builds on it>` gives the plan: 6 questions at the concept's own level, at most 1 transfer question.

- Say what it is in one line ("placement (or a test-out) counted this as known; six quick questions to confirm before we build on it"). The learner may skip it: the concept stays placed, and the check is offered again before the lesson that builds on it goes ahead.
- Only the first never-quizzed placed prerequisite is checked by quiz (one check a day); any other stays unverified, gets the spoken check in the lesson, and is checked by quiz only if a later new concept rests on it first. Never promise a check the plan has not queued.
- Ask without teaching first; it is a measurement. Teach afterward from what the answers show.
- `quiz new <placed concept> --kind check --file <quiz.json>`, then the usual protocol. Write new questions: the placement check's own question on this concept counts as already asked (`E_STALE_QUIZ`), since its review showed the answer.
- 5 or 6 right confirms it. 4 or fewer: `relocked` lists what now waits, and `say` explains it ("you'll want X first, because Y builds on it"). Then teach X properly, as a first lesson built from the check's mistakes (its brief carries `plan.after_check`); if that waits, it comes back as a `relearn` item. A check that did not hold up has no retry: `retry.available` is false, and `next_up`, `status` and the dashboard name the lesson, never a retry.
- A check left with fewer than 6 counted answers, because a question was set aside (a repeat, or a wrong key), cannot confirm the concept however many were right. When those answers passed, it is an answer short, not failed: `say` says so, the short retry is offered and settles it, and until then what builds on the concept waits.

## Mixed and milestone sheets

Both cover several concepts in one sheet, and the engine picks the concepts:

1. `quiz plan --kind mixed` (or `milestone`) returns `concepts` (each with `id`, `title`, `objectives`, `error_patterns` and the newest `mistakes`) and `questions` (`per_concept`, `per_concept_range`, `total`, `min`, `max`). The plan is stored with the pending quiz so the sheet can be checked against it; `quiz status` shows it (`phase: "planned"`). Starting any other quiz first replaces the plan (the reply says `plan_replaced`): run `quiz plan` again before writing the sheet. A sheet that `session` offered can always be planned, whatever time or subject that `session` call was given; the planned sheet may hold one concept more or one fewer than the offer named, because the plan is sized for the daily goal, not for the time that `session` call was given (a concept left off stays due as a review of its own). If its concepts differ from what you told the learner, say so as you present the sheet.
2. Write questions only for those concepts, `per_concept` each, every question with its `"concept_id"`. Go down to two for a concept only when time forces it, and then tell the learner that on two questions one slip brings that topic back the next day. Where a concept lists `mistakes`, one of its questions probes one of them (within its objectives). Mix the order so neighboring questions need different ideas; that is the point of interleaving.
3. `quiz new --kind mixed --file <sheet.json>`, with no concept. Then the usual protocol.
4. The result has `concepts[]`, one entry per concept with its own score, mastery, gate, retry and schedule (the top-level `passed` compares the whole sheet with 80% and decides nothing: never relay it, and the learner's report names no pass for a sheet), and a `say` naming what held up, what passed (on a milestone, was answered right) but is no longer complete, and what needs another look, where a concept that fell from complete is said to be no longer complete, with its mastery. A concept's share of a mixed sheet is short, so on a share of three or more questions one slip still passes (scheduled as a "good" review, never an "easy" one), and `say` names the slip.

Offer a mixed sheet when `session` shows `mixed_option` (the plan's minutes already assume it; separate reviews make the sitting longer). Offer the milestone when `session.milestone.due` is true, as a monthly look back with no passing score: a slip brings that concept back sooner (its review interval is halved; `say` gives the day). Its answers do count toward mastery, though, so on a concept that was only just complete a slip can leave mastery under 80%: that concept is then no longer complete, it comes back the next day, and the topics that build on it and are not yet started wait until it is complete again. `say` says so and names them; relay that plainly, without alarm, and do not promise beforehand that nothing can change. With `milestone.counted: true` its `est_minutes` are already in the plan's estimate; with `counted: false` they are not, so offer it as an extra with its minutes said, or for another sitting.

## Amending

If the learner disputes a result after the review, take it seriously and re-derive. If they are right:

```json
{"q4": {"verdict": "correct", "basis": "key_error", "feedback": "You were right: the rate is 3, not 2 as my key had it."}}
```

`quiz amend <quiz_id> --file <changes.json>` with basis `key_error`, `equivalent_answer` or `regrade` (a free response: add `"score": 0.8`). Send `feedback` with every correction that raises a result: it replaces what the first grading said about that answer in the review and the report. When a wrong answer becomes right and you send none, the earlier feedback is taken out and nothing stands in its place; a regrade that leaves the answer wrong keeps the earlier feedback unless you send new words with it. A question can be corrected only once, so the words cannot be added afterward. With basis `key_error` the report also leaves out the question's explanation, which was written with the wrong key, so give the right working in `feedback`. A regrade is for rubric points the first grading missed, follow-through included; it is never a concession to an argument. Basis `repeat` or `invalid` (a right answer only) and basis `not_transfer` (any answer to a question wrongly marked as transfer) work as the marks in the judgments file do, and need no `verdict`; `feedback` sent with one replaces the earlier words. With basis `invalid` the report says the question was not counted and leaves out its explanation, so send the right answer in `feedback`. A result is never lowered: not a credited answer to wrong, and not a written answer's score.

Basis `relabel` corrects only the stored diagnosis of a wrong answer: `{"q4": {"basis": "relabel", "error_pattern": "...", "note": "...", "reason": "..."}}`. It changes no score, mastery or schedule, works on any recorded quiz still on file except a placement check, and is refused on a right or blank answer. If the stored diagnosis of a wrong answer is wrong, even when the grade stands, correct it this way. Say exactly what you did: "I've corrected the label on that answer" after a relabel, "I've added a note" after a note; a note never replaces a stored mistake.

If `quiz amend` fails with `E_WRITE_FAILED`, the change may already be saved while the quiz's record file and report are not written: send the same command again, on its own and exactly as before. The engine then only writes the two files, saves nothing a second time, and returns the result the change earned, with `saved_earlier` (when it was saved); until then any other change to that quiz is refused (`E_BAD_AMEND`, naming the change to repeat), and `doctor` lists the quiz under `quiz_files_behind`.

The engine recomputes from before that quiz, and the history records each changed question with its basis and its old verdict. Except for a relabel, it works only on the most recent quiz of a concept (`E_AMEND_TOO_LATE` otherwise: explain the correction instead; the next quiz records where they stand), once per question, and a verdict or a score only moves upward (`repeat`, `invalid` and `not_transfer` change neither). A failed test-out counts here too: once the concept has been tested out of again, the older test-out can no longer be amended. If the learner is not right, explain why, showing the work; do not amend to be agreeable, because an inflated record sends them into material they are not ready for.

A placement check is never amended or relabeled (`E_AMEND_TOO_LATE`), so do not send `quiz amend` for one. If it did not credit a concept the learner knows, offer a test-out of that concept. If it credited one they do not know, teach that concept and quiz it now (a lesson, then a standard quiz): that quiz's result replaces the placement. In either case do not promise that a check will come: the plan checks a placed concept only when a new lesson builds on it directly, and not every one then ("Checks" above).

A passed test-out that basis `repeat` or `invalid` brings under 80%, or leaves with fewer than 6 counted answers, is no longer a pass, and the engine takes the pass back: the concept returns to where it was before the test-out, every concept the pass placed that has not been quizzed since is no longer placed (one quizzed since keeps its own result, and one that another passed test-out also covers stays placed), and the sitting counts as a failed test-out, so another needs fresh questions and another day. The result's `taken_back` gives the counts and `say` explains it; tell the learner plainly, including what is locked again. XP and badges already given stay.

## One-at-a-time style

If `quiz_style` is `one` (a conversational quiz, or a learner on a phone), ask one question per message and collect each answer, still with no verdict or comment, and submit them all together at the end in one `quiz submit`.
