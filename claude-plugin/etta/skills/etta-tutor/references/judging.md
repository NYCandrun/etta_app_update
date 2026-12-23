# Judging and reviewing a quiz

Contents: verifying and judging · the judgments file · what the result means · reviewing results

Read this before you judge the first quiz of a sitting: it takes a quiz from the answers being in (`quizzes.md`) to the end of its review. A dispute after the review is in `amending.md`.

## Verifying and judging

`quiz submit` returns, for your eyes only, `auto_correct`, `blank`, `to_verify` and `to_judge`. Do this work silently, before telling the learner anything.

**`to_verify`** - objective answers the key marks wrong. Solve each from scratch, then:
- The key is right and the learner is wrong: leave it, and diagnose the misconception.
- Your key was wrong, or the question was ambiguous and the learner's reading is reasonable: override with basis `key_error`. This includes "none of these" when your re-derivation agrees that no option was right. Add `feedback` with the right solution: the saved report leaves out the explanation you wrote with that key and says the key was wrong or unclear, so your feedback is all the learner has there.
- The learner's answer is equivalent in a form the checker did not recognize: override with basis `equivalent_answer`. A decimal correctly rounded from an exact key (0.333 for 1/3, 1.414 for sqrt(2)) is equivalent unless the prompt asked for the exact value or for a precision the answer does not reach: a learner is not marked wrong for a form they were not asked to give.

If an `answer-checker` agent is available and you are unsure, give it the question and the learner's answer (not your key), then compare its `my_answer` with your key and re-derive once more if they differ; do not mention it to the learner. Without one, solve it again by a different method before you decide.

**A key that credited a wrong answer.** If you see, now or later, that an answer in `auto_correct` matched a key that was itself wrong, or that the question had no right answer, leave the question out: `"set_aside": "invalid"` in its judgment (after recording: `quiz amend` with basis `invalid`). It then counts neither for nor against the learner in the score, the pass and mastery. The engine never turns a credited answer into a wrong one, and never use `repeat` for this: it would record a reason that is not true. Tell the learner plainly that the question was faulty and what the right answer is, and give the right solution in `feedback`, because the report leaves out the explanation you wrote with that key. It is for a credited answer only: a right answer your wrong key marked wrong is credited with `key_error`, and an answer that is wrong in truth stays wrong, whatever the key said.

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

Two marks change what an answer counts for. `"set_aside"` leaves a question out of the score and mastery, for one of two reasons: `"repeat"`, it repeated an earlier question, or `"invalid"`, the question or its key was wrong ("A key that credited a wrong answer" above). It is allowed on a right answer only, and never on a placement check. `"not_transfer": true` counts a question wrongly marked as transfer as an ordinary one, whatever the answer was: a miss in a new setting weighs more than an ordinary miss, so on a missed question the corrected label raises mastery. `quiz amend` takes the same marks later, as basis `repeat`, `invalid` or `not_transfer` (`amending.md`). Mastery is then worked out again, and it can come out higher after a right answer was marked too: when the mark leaves a single new-setting answer in the record, that answer is no longer scored on its own, so mastery follows the plain share right, and `mastery.why` says so. Relay the result as it stands.

## What the result means

The record result carries `score`, `passed`, `review`, `undiagnosed` (only when a wrong answer was recorded with neither an `error_pattern` nor a `note`: the ids, and how to add the cause with a relabel), `mastery`, `gate`, `retry`, `schedule`, `xp`, `unlocked`, `projects_unlocked`, `badges`, `next_up`, `minutes_today`, `goal_met` and `say`. `say` is already true to the gate; relay it. The 80% passing score is for one quiz; a topic completes when its mastery reaches 80%. Quote mastery as a percentage, and explain a change in it only from `mastery.why`, in plain words (it counts recent answers across quizzes, not only this one). `review` gives a right objective answer as its id and verdict only; `quiz review <quiz_id>` returns every question in full.

`score` counts answers right out of the total, the scale the pass uses; `score.partial_credit` lists written answers that earned partial credit without counting as right.

- `gate.cleared` true: the concept is complete (`gate.newly` if this quiz did it).
- `gate.cleared` false: not complete yet, and `gate.why` says why in one sentence. A pass that does not complete is common and normal.
- `retry.available` true: offer the short retry now (`brief --for retry`, kind `retry`, `retry.n` questions, `retry.n_transfer` of them fresh transfer questions; if `retry.can_complete` is false, say it is practice that cannot complete the concept today); the concept also comes back for review later. Never say there is nothing to do, and never suggest the learner has to stop for the day. When `retry.available` is false, today's offered retry is taken or not needed; another quiz is still allowed, as often as the learner likes. After a second miss in a row on the same concept the same day, the result carries `missed_twice_today: true`: name the choices its `say` gives, as "Two misses on one day" in `teaching.md` says; the concept's next brief carries `plan.missed_twice_today` too.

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
2. Go through the wrong answers: the question, what they wrote, the right answer, and a short explanation aimed at the diagnosed misconception; for a free response, what earned credit and what was missing. Do not re-teach what they got right. Treat several misses from one misconception together and name the pattern. Call a miss a slip only when the tested idea was right and the error lay elsewhere (arithmetic, copying). When the error is in the step being tested, or repeats a recorded mistake, name it kindly as the habit to work on, and do not call it fixed after one right answer. A description of the learner's habit must fit their recorded mistakes too, not only today's. If a wrong answer shows a habit the learner recognizes, save it with `note`.
3. One line on what they did well, if it is specific, true and visible in what they wrote.
4. What the result means, from `say` and `gate`; then what opened (the `unlocked` topics and `projects_unlocked`, always, and before any badge: unlocking is the reward that matters most, and only that list says what has opened) and the next step (`retry`, `next_up`). If `relocked` names an item on your queue, run `session` again before going on. When the quiz completes a capstone, also run `ETTA project list` and offer one. `next_up` names today's next item, or the first item of the next study day (`on` gives its date). Give a review date here only when it is news (tomorrow, or a change); `schedule.next_review` is this concept's date only, and the wrap-up gives the next one. When `goal_met` is true the daily goal is reached: offer `next_up` as what comes next time, unless the learner wants to go on. Be straightforward about a non-pass: it is information, not failure.
5. A new level or badge in one short line, once; no routine XP.
6. Once a sitting, at the first review, say in words that a written report of each quiz is kept in the quizzes folder of their Etta folder. Give the file name only if they ask, never with internal codes. If the learner has said they do not open files, stop mentioning it and offer to show a report here in the chat.
7. Close with one line, every time, however short the sitting or eager the learner is to move on: "Any of those a guess? Tell me which and we'll go over it." Name any they said during the quiz that they guessed or asked about, and go over each guess named, by you or by them: a right answer that was a guess has not yet shown they can do it. It keeps its credit: never lower or amend an answer because it was a guess, or learners stop saying so. If going over it shows they cannot do it, save a `note` naming the concept and the question, on any kind of quiz, so the next review, check or lesson on it probes it; if they can explain it, nothing more is needed. That is not a note for every guess, only for one that showed a gap: the brief carries just the newest few notes.

If the result has `struggle`, read "When a learner is stuck" in `teaching.md`. A test-out pass reports `credited` (`n`, `by_domain`): say how many concepts were placed and that they show as placed, not yet checked, and pass on anything `say` names as left for later.
