# Test-outs, checks and sheets

Contents: the kinds · a capstone's quizzes · test-outs · checks · mixed and milestone sheets

These quizzes follow `quizzes.md` and `judging.md` like any other, with the rules here on top. Read the section for the quiz at hand before you plan it.

| Kind | When | Questions | Notes |
|---|---|---|---|
| `testout` | The learner says they already know a concept never quizzed | 8 (6 to 10); a capstone 10 | Pass at 80% with at least 6 counted answers; one a day per concept, and a longer wait after each fail; a fail changes no mastery or schedule |
| `check` | A placed concept, before something that builds on it | exactly 6 | At most 1 transfer question; ask without teaching |
| `mixed` | Three or more reviews due | 3 per concept (2 to 4) | Sheet: needs `quiz plan` first |
| `milestone` | Monthly look back, when `session` shows it due | 2 per concept (1 to 3) | Sheet: needs `quiz plan` first |

## A capstone's quizzes

A capstone's quizzes stand for a whole subject: its standard quiz, reviews and test-out spread their questions across the modules in `plan.modules`. With more modules than questions, not every module gets its own question, and each transfer question combines modules; describe it to the learner that way. A test-out pass places the subject's concepts, the earlier concepts they build on, and algebra, trigonometry and precalculus whole where they come earlier, but no topic whose own question was missed. A capstone test-out may be taken in any order; before one, tell the learner what the plan's note says a pass would place, subject by subject, so they decide knowingly. Give each test-out question the `"concept_id"` it tests, so a miss is kept as a mistake on that concept, pass or fail. `quiz new` warns, without refusing, when questions name no concept or the named concepts sit in under half of the modules the questions could reach: for a warning that applies, `quiz discard` and seal a fairer spread. After a pass, name the topics missed: `say` tells which the plan will teach and what to offer (`ETTA next <concept>`, or a test-out for a slip). One that was placed already stays placed: offer a lesson or a check on it now. A placed concept is checked later only when a new lesson builds directly on it, so the test-out itself has to be a fair test of the subject.

The thermodynamics capstone's test-out leaves out the topics that wait for quantum mechanics (SKILL.md, "One subject is left and come back to"): ask nothing about the concepts `plan.leave_out` lists, and pass on what the result's `say` explains about what a pass did not credit.

## Test-outs

A capstone's test-out is described above; its key is checked twice too (below).

**A test-out on a single concept** credits its unstarted prerequisites in its own subject only (a prerequisite whose lesson has begun is not unstarted: it stays in progress), and is refused (`E_TESTOUT_TOO_FAR`) while it rests on another subject the learner does not hold; the fix names that subject's capstone test-out and, when they are few, the topics missing there: offer those first. A fail is still information: its mistakes are kept for the lesson and its questions count as used, so a second test-out needs new ones. It opens the next day, the one after that 3 days after the second fail, and from the third fail on 7 days later (`E_TESTOUT_LIMIT` until then; the result's `say` and the refusal's fix name the day). Tell the learner the day, and offer the lesson meanwhile.

**A test-out's key is checked twice.** A test-out places topics the learner will never be taught (a capstone's, a whole subject), and an answer that matches a wrong key is credited with nothing to notice it. So after `quiz new` and before you present the sheet, solve every returned question again without looking at your key, or, when there is an `answer-checker` agent, give it the questions without the key and compare. If an answer differs from your key, find which is right; if the key was wrong, `quiz discard`, correct the question and seal it again. An ordinary quiz does not need this.

## Checks

A check measures whether a placed concept is really known, just before a lesson that builds on it. `brief <placed concept> --for check --before <the concept that builds on it>` gives the plan: 6 questions at the concept's own level, at most 1 transfer question.

- Say what it is in one line ("placement (or a test-out) counted this as known; six quick questions to confirm before we build on it"). The learner may skip it: the concept stays placed, and the check is offered again before the lesson that builds on it goes ahead.
- Which placed concept the plan checks, and on which day, is in "Placed concepts and checks" in `engine.md`; promise no check the plan has not queued.
- Ask without teaching first; it is a measurement. Teach afterward from what the answers show.
- `quiz new <placed concept> --kind check --file <quiz.json>`, then the usual protocol. Write new questions: the placement check's own question on this concept counts as already asked (`E_STALE_QUIZ`), since its review showed the answer.
- 5 or 6 right confirms it. 4 or fewer: `relocked` lists what now waits, and `say` explains it ("you'll want X first, because Y builds on it"). Then teach X properly, as a first lesson built from the check's mistakes (its brief carries `plan.after_check`); if that waits, it comes back as a `relearn` item. A check that did not hold up has no retry: `retry.available` is false, and `next_up`, `status` and the dashboard name the lesson, never a retry.
- A check left with fewer than 6 counted answers, because a question was set aside (a repeat, or a wrong key), cannot confirm the concept however many were right. When those answers passed, it is an answer short, not failed: `say` says so, the short retry is offered and settles it, and until then what builds on the concept waits.

## Mixed and milestone sheets

**Offering them.** `mixed_option` in `session` means three or more plain reviews are due, and up to four (marked `in_mixed`) can be one interleaved mixed sheet. Offer it first: the plan's minutes assume it (about 4 minutes a concept on the sheet, 6 on its own), so one by one runs longer (four separate reviews are about 24 minutes, not 16). When `session.milestone.due` is true, offer the monthly milestone review, as a look back with no passing score: a slip brings that concept back sooner (its review interval is halved; `say` gives the day). Its answers do count toward mastery, though, so on a concept that was only just complete a slip can leave mastery under 80%: that concept is then no longer complete, it comes back the next day, and the topics that build on it and are not yet started wait until it is complete again. `say` says so and names them; relay that plainly, without alarm, and do not promise beforehand that nothing can change. With `milestone.counted: true` its `est_minutes` are already in the plan's estimate; with `counted: false` they are not, because there is no room for it today, so offer it as an extra with its minutes said ("about 20 more minutes"), or for another sitting.

Both cover several concepts in one sheet, and the engine picks the concepts:

1. `quiz plan --kind mixed` (or `milestone`) returns `concepts` (each with `id`, `title`, `objectives`, `error_patterns` and the newest unsettled `mistakes`) and `questions` (`per_concept`, `per_concept_range`, `total`, `min`, `max`). The plan is stored with the pending quiz so the sheet can be checked against it; `quiz status` shows it (`phase: "planned"`). Starting any other quiz first replaces the plan (the reply says `plan_replaced`): run `quiz plan` again before writing the sheet. A sheet that `session` offered can always be planned, whatever time or subject that `session` call was given; the planned sheet may hold one concept more or one fewer than the offer named, because the plan is sized for the daily goal, not for the time that `session` call was given (a concept left off stays due as a review of its own). If its concepts differ from what you told the learner, say so as you present the sheet.
2. Write questions only for those concepts, `per_concept` each, every question with its `"concept_id"`. Go down to two for a concept only when time forces it, and then tell the learner that on two questions one slip brings that topic back the next day. Where a concept lists `mistakes`, one of its questions probes one of them (within its objectives). Mix the order so neighboring questions need different ideas; that is the point of interleaving.
3. `quiz new --kind mixed --file <sheet.json>` (or `milestone`), with no concept. Then the usual protocol.
4. The result has `concepts[]`, one entry per concept with its own score, mastery, gate, retry and schedule (the top-level `passed` compares the whole sheet with 80% and decides nothing: never relay it, and the learner's report names no pass for a sheet), and a `say` naming what held up and what needs another look, where a concept that fell from complete is said to be no longer complete, with its mastery. A concept's share of a mixed sheet is short, so on a share of three or more questions one slip still passes (scheduled as a "good" review, never an "easy" one), and `say` names the slip. `quiz review <quiz_id>` of a sheet gives each topic's outcome again, under `concepts` (each with its `score` and, on a mixed sheet, `passed`), and its top-level `passed` decides nothing there either.
