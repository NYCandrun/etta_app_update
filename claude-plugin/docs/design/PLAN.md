# The daily plan as one table

Written for version 1.15 (issues C345 and C353 of the audit of 1.14). The daily plan (`session.build`, `session._plan`) is a pipeline of small steps, each with its own exception and its own time ceiling. Until now the only full statement of them was 85 lines of prose above a 15-line function, and their combined effect could be predicted only by running the code. This page states them once, as a table, and says what the simulations pin about their outcome.

The owner's decision for this issue was to change no policy. Nothing here changes what any plan holds: the table was written from the code as it is, and the code now reads its ceilings from one place. Code is named by module and function, never by line.

## 1. The ceilings

A plan is sized for a `goal`: the learner's daily goal, or today's `session --minutes`. `session.plan_ceilings(goal)` gives its four ceilings, and every step reads them from there (`_PlanFacts`).

| Name | Minutes | What answers to it |
|---|---|---|
| `half` | goal // 2 | The reviews, while new material is on offer; the one new concept that comes anyway. |
| `goal` | goal | The reviews, when nothing new is on offer; new material; reviews again. |
| `stretch` | goal + `REVIEW_MINUTES` | One more review; the next candidate. |
| `limit` | goal + `NEW_MINUTES` | Urgent reviews; every review of a catch-up day; the weekly new concept; the milestone. |

With `session --minutes`, `goal`, `stretch` and `limit` are all the time named plus `NAMED_TIME_SLACK` (`plan_ceilings(goal, named=True)`). The daily goal is a size the learner chose for an ordinary day, and running a little past it keeps reviews from waiting. A time named for today is all the time there is. Before 1.20 the two were treated alike: "I only have ten minutes" got a review and a whole lesson, 26 minutes, and `--minutes 30` up to 50.

Two rules are judged against the learner's **daily goal** instead, whatever time today has, because a backlog is measured against the normal goal: catch-up, and consolidation (which reads half of it).

Minutes are the honest chat-time costs in `constants.py`: a plain review `REVIEW_MINUTES`, a review after a quiz that was not a pass `REFRESH_MINUTES`, a relearn `RELEARN_MINUTES`, a check `REVIEW_MINUTES`, a new concept or a begun lesson `NEW_MINUTES` (`QUIZ_MINUTES` once the lesson is finished), a requested test-out `TESTOUT_MINUTES`. One pricing rule sits under all of them: once `MIXED_MIN_DUE` plain reviews are chosen, the first `MIXED_MAX_CONCEPTS` of them count `MIXED_MINUTES_PER_CONCEPT` each, as the one mixed sheet they can be given in (`session._review_minutes`).

## 2. The rules, in the order they are applied

This table is `session.PLAN_RULES`, row for row; `tests/test_engine_session.py` (class `ThePlanAsOneTable`) fails when the two differ, when a row names a function or a ceiling that does not exist, or when the rows are not in the order `_plan` reaches their functions. A ceiling of "none" means the rule claims its minutes whatever they cost.

| # | Rule | Function | Ceiling | What it claims |
|---|---|---|---|---|
| 1 | the order of the reviews | `_View.due_in_order` | none | Every due review, in the order it is served: the urgent ones first (already due at the learner's last sitting, or AGED_REVIEW_DAYS overdue), the longest waiting first; then those that hold back work not yet started, then the most faded, then course order. |
| 2 | catch-up | `_catch_up` | daily goal | A catch-up day: something is due and the due reviews take more than the daily goal and a half, or more than half of it after CATCHUP_AWAY_DAYS days away. Nothing new is then offered beyond the begun lesson, which still gets its check. |
| 3 | requests | `_with_requests` | none | What the learner asked for comes first among the new material, after a begun lesson; a locked topic too, when they want it all the same. A request never changes catch-up or consolidation. |
| 4 | the begun lesson | `_new_material` | none | The first lesson begun and not yet quizzed keeps its slot in every mode, a finished one before one that is not. Its minutes are set aside before any review is chosen. |
| 5 | consolidation | `_new_material` | daily goal | While the weak concepts bring more than half the daily goal of review to an average sitting, no lesson is started and no requested test-out is offered. A lesson already begun still comes. |
| 6 | the weekly new concept | `_weekly_new` | limit | During consolidation with no lesson begun, one new concept takes the begun lesson's slot when nothing new came for WEEKLY_NEW_AFTER_DAYS days, the recent quizzes mostly pass, and the urgent reviews, the concept and its check together stay within the ceiling. |
| 7 | the first review | `_reviews_that_fit` | none | When any review is due, the first in order is served. |
| 8 | urgent reviews, and every review of a catch-up day | `_reviews_that_fit` | limit | Each one after the first is served while the reviews and the begun lesson (or the weekly new concept with its check) together stay within the ceiling. |
| 9 | the other reviews, with new material on offer | `_reviews_that_fit` | half | Each one after the first is served while the reviews stay within the ceiling. |
| 10 | the other reviews, with nothing new on offer | `_reviews_that_fit` | goal | Each one after the first is served while the reviews stay within the ceiling. |
| 11 | one more review | `_one_more_review` | stretch | With nothing new on offer and the reviews and checks within half the goal, the next due review comes too while the reviews and checks stay within the ceiling. |
| 12 | a waiting quiz in a short time | `_quiz_comes_first` | limit | With --minutes, the quiz of a finished lesson comes before the reviews when it stays within the ceiling alone and not beside them; the reviews that still fit beside it come too. |
| 13 | the begun lesson's check | `_new_with_checks` | none | A begun lesson (or the weekly new concept) that builds on a placed concept never quizzed gets that concept's check just before it, while a check is left today (CHECKS_PER_SESSION). |
| 14 | new material | `_funded_new` | goal | After the begun lesson, each further new concept needs NEW_MINUTES of what the ceiling leaves after the reviews, the checks and the begun lesson: new_concepts_per_session at most, the begun lesson included. |
| 15 | one new concept anyway | `_new_slots` | half | With no begun lesson and no room for a new concept, one comes anyway while the reviews and checks stay within the ceiling. |
| 16 | the check before a new concept | `_new_with_checks` | goal | A new concept that builds on a placed concept never quizzed, unless the learner takes it ready or not, comes with that concept's check, counted with the reviews, when it still fits by the two rules above once the check is paid for. When it does not, the check comes alone and the concept waits; when today's check is used, the concept waits. |
| 17 | the next candidate | `_stand_in` | stretch | When a concept waits for its check, the next candidate in order that needs no check takes the free slot when everything chosen and it stay within the ceiling (or, with nothing else new chosen, while everything chosen stays within half the goal). |
| 18 | a time named for today | `_within_named_time` | limit | With --minutes, goal, stretch and limit are all the time named plus NAMED_TIME_SLACK. A lesson that would run past it leaves its quiz for the next sitting; what still does not fit waits, and the reviews go on by the next rule. The first item always stays. |
| 19 | reviews again | `_reviews_again` | goal | When new material was planned and none is left after the checks, outside catch-up, the reviews go on from where they stopped while the reviews and checks stay within the ceiling (an urgent one: within the limit); then one more review, by its rule above. With --minutes they do so whenever the plan holds nothing new. |
| 20 | the milestone | `_room_for_milestone` | limit | A due milestone sheet is counted in the plan's minutes when the total stays within the ceiling. Nothing gives way for it. |

The plan's reply says which of these shaped it: `why` on every item, `catch_up` in the mode, `consolidate` and `held_back`, `next_new`, `go_on`, `weekly_new`, `alone` on a check, `reviews_left_out`, and `milestone.counted`.

## 3. Where the rules contradict each other

Writing the table down showed one contradiction. It is reported here and to the owner; no rule was changed and no winner was picked.

**The limit against the claims that have no ceiling.** `SPEC-2.md` 2.3 (d) says that estimated minutes never exceed goal + `NEW_MINUTES`, and `references/engine.md` told the tutor, until 1.15, that "an estimate may run over the goal by at most 20 minutes" and nothing more (the sentence now names the case below; no rule was changed). But three rules claim their minutes at any cost: the first review (rule 7), the begun lesson (rule 4) and the begun lesson's check (rule 13). Nothing tests the three together against the limit. Rule 6 is the same case from another side: the weekly new concept is let in when the *urgent* reviews fit beside it and its check within the limit, but rule 7 serves the first review whether it is urgent or not.

- At a 15-minute goal the limit is 35. A first review that is a refresh (10), a check (6) and a begun lesson or the weekly new concept (20) make 36; with a relearn (15) they make 41. So a plan can be over the limit by up to `REVIEW_MINUTES` (6), and `over_goal_by` can say 21 to 26 where the instructions said at most 20.
- From a 30-minute goal up the three always fit (41 is under 50), so this is a matter of the shortest daily goal. With `--minutes` rule 18 decides: the new material waits.
- It needs a placed concept that was never quizzed, because only that calls for a check. The simulation had no such learner until now, which is why promise (d) passed.
- How often: in the placed learner's sixteen runs (section 4) it happens twice on 1.20 (once on 1.15), always at 15 minutes for the learner who is right four times in five, and always 36 minutes. In 108 further runs of 300 days made while writing this page (15 and 30 minutes; every day, four days and twice a week; learners right 70%, 80% and 90% of the time; six seeds each) 32 plans were over the limit, every one of them 36 minutes at a 15-minute goal.

Whichever rule gives way is a decision about teaching, and each choice costs something: counting the check against the limit would make a begun lesson wait for its check, which rule 4 exists to prevent; letting the first review wait breaks promise (b); raising the limit by a check's minutes changes what the tutor is told. `tests/test_engine_session.py` (`test_claims_with_no_ceiling_can_take_a_short_plan_past_the_limit`) pins the plans as they are today, and `tests/test_engine_simulation.py` (class `PlacedLearner`) holds a plan with a check to one check's minutes over the limit. Whoever settles it changes those two tests, this section and the sentence in `engine.md`.

Two smaller things the table makes visible, neither a contradiction:

- **On a catch-up day a begun lesson still gets its check** (rule 13 has no test for catch-up). `engine.md` says a catch-up day is "reviews only, apart from a lesson already begun"; the check comes with that lesson.
- **A check that comes alone is not counted against any ceiling** (rule 16). It is 6 minutes beside reviews that were held to half the goal, so on its own it cannot reach the limit.

## 4. What the simulations pin

`tests/test_engine_simulation.py` runs whole learners on the real curriculum for at least 300 days, doing everything in each day's plan, and checks five promises at every sitting: (a) no due review waits more than two sittings (three for a learner who makes mistakes); (b) a sitting with anything due serves a review; (c) the always-right learner finishes the course; (d) no plan is longer than goal + `NEW_MINUTES`; (e) nothing the learner has started shows as locked.

| Learners | Class | What is pinned beyond the promises |
|---|---|---|
| Always right, and right four times in five; nothing placed; 15 to 60 minutes; every day and four days a week | `Properties`, `SimulatedPaceTable` | `session.SIMULATED_PACE`, the figures `pace()` quotes to the learner, each within 15% of a fresh run. |
| The same two, once and twice a week | `SparseWeeks` | A learner keeping that rhythm is not treated as returning from a break. |
| The same two after a passed test-out on the algebra capstone (all of algebra placed) | `PlacedLearner` | The lessons each takes in 300 days (`PLACED_LESSONS`), within 15%; and that every rule about checks is reached by some run. |
| Two learners who forget between sittings, at 30 minutes four days a week | `ForgettingLearners` | That they complete fewer concepts, as `pace()` says beside the four-in-five figure. |

**Why the placed learner.** Rules 12, 15, 16 and 18 apply only when a new concept builds on a placed concept that was never quizzed. A learner who starts from nothing never has one, so before 1.15 the simulation never ran those four rules, although the description of `_reviews_again` cited it. In the placed learner's sixteen runs a check is planned 394 times, comes alone 182 times, the next candidate takes the free slot in 44 plans and the reviews fill the goal in 137 (read again for 1.20). Promises (a), (b) and (e) hold in all sixteen; (d) holds except for the case of section 3.

**Why the forgetting learners.** The two learners the plan's promises were written for answer as well after a month as after a day. The model of forgetting is an assumption, not a measurement of real learners: the chance of a right answer is 30% (something wholly forgotten) plus what is known above that, and what is known falls to nine tenths over each scheduled interval since the concept was last quizzed. A struggling learner (right 70% of the time on the day of a quiz) completes 1 to 7 concepts in 300 days over six seeds, 4.8 on average; a strong one (90%) completes 90 to 103, 95.7 on average. Until 1.20 `pace()` quoted that range ("roughly 5 to 80"). It says so little about any one learner, and depends so much on the learner assumed, that the sentence now says only what the runs have in common: people forget, and complete fewer, perhaps far fewer. The promises hold for both learners.

**What is not pinned.** No test measures what one rule contributes on its own. The audit ran the simulation with single rules switched off (300 days, two learners, nothing placed, on the engine as it was then): without the weekly new concept the four-in-five learner completed 67, 34, 101 and 58 concepts where the plan then gave 71, 48, 115 and 67, so that rule earns its place; without one more review those runs broke no promise and moved two figures slightly (71 to 74, 48 to 49). Whether a rule that changes little should stay is the owner's decision, and was decided for 1.15: no policy changes. `SPEC-2.md` 2.3 records the measured reasons for the consolidation throttle, the weekly new concept and the order of overdue reviews.
