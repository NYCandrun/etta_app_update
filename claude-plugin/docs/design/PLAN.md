# The daily plan

The daily plan (`session.build`, `session._plan`) is a pipeline of small steps, each with its own exception and time ceiling. This page gives the ceilings, where the rules contradict each other, and what the simulations pin.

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

## 2. The rules

`session._plan` applies them in order, one function each. The plan's reply says which of these shaped it: `why` on every item, `catch_up` in the mode, `consolidate` and `held_back`, `next_new`, `go_on`, `weekly_new`, `alone` on a check, `reviews_left_out`, and `milestone.counted`.

## 3. Where the rules contradict each other

There is one contradiction, and no rule was changed for it.

**The limit against the claims that have no ceiling.** `SPEC-2.md` 2.3 (d) says that estimated minutes never exceed goal + `NEW_MINUTES`, and `references/engine.md` told the tutor, until 1.15, that "an estimate may run over the goal by at most 20 minutes" and nothing more (the sentence now names the case below; no rule was changed). But three rules claim their minutes at any cost: the first review, the begun lesson and the begun lesson's check. Nothing tests the three together against the limit. The weekly new concept is the same case from another side: it is let in when the *urgent* reviews fit beside it and its check within the limit, but the first-review rule serves the first review whether it is urgent or not.

- At a 15-minute goal the limit is 35. A first review that is a refresh (10), a check (6) and a begun lesson or the weekly new concept (20) make 36; with a relearn (15) they make 41. So a plan can be over the limit by up to `REVIEW_MINUTES` (6), and `over_goal_by` can say 21 to 26 where the instructions said at most 20.
- From a 30-minute goal up the three always fit (41 is under 50), so this is a matter of the shortest daily goal. With `--minutes`, `_within_named_time` decides: the new material waits.
- It needs a placed concept that was never quizzed, because only that calls for a check. The simulation had no such learner until now, which is why promise (d) passed.
- How often: in the placed learner's sixteen runs (section 4) it happens twice on 1.20 (once on 1.15), always at 15 minutes for the learner who is right four times in five, and always 36 minutes. In 108 further runs of 300 days made while writing this page (15 and 30 minutes; every day, four days and twice a week; learners right 70%, 80% and 90% of the time; six seeds each) 32 plans were over the limit, every one of them 36 minutes at a 15-minute goal.

Whichever rule gives way is a decision about teaching, and each choice costs something: counting the check against the limit would make a begun lesson wait for its check, which the begun lesson's slot exists to prevent; letting the first review wait breaks promise (b); raising the limit by a check's minutes changes what the tutor is told. `tests/test_engine_session.py` (`test_claims_with_no_ceiling_can_take_a_short_plan_past_the_limit`) pins the plans as they are today, and `tests/test_engine_simulation.py` (class `PlacedLearner`) holds a plan with a check to one check's minutes over the limit. Whoever settles it changes those two tests, this section and the sentence in `engine.md`.

Two smaller things, neither a contradiction:

- **On a catch-up day a begun lesson still gets its check** (`_new_with_checks` has no test for catch-up). `engine.md` says a catch-up day is "reviews only, apart from a lesson already begun"; the check comes with that lesson.
- **A check that comes alone is not counted against any ceiling**. It is 6 minutes beside reviews that were held to half the goal, so on its own it cannot reach the limit.

## 4. What the simulations pin

`tests/test_engine_simulation.py` runs whole learners on the real curriculum for at least 300 days, doing everything in each day's plan, and checks five promises at every sitting: (a) no due review waits more than two sittings (three for a learner who makes mistakes); (b) a sitting with anything due serves a review; (c) the always-right learner finishes the course; (d) no plan is longer than goal + `NEW_MINUTES`; (e) nothing the learner has started shows as locked.

| Learners | Class | What is pinned beyond the promises |
|---|---|---|
| Always right, and right four times in five; nothing placed; 15 to 60 minutes; every day and four days a week | `Properties`, `SimulatedPaceTable` | `session.SIMULATED_PACE`, the figures `pace()` quotes to the learner, each within 15% of a fresh run. |
| The same two, once and twice a week | `SparseWeeks` | A learner keeping that rhythm is not treated as returning from a break. |
| The same two after a passed test-out on the algebra capstone (all of algebra placed) | `PlacedLearner` | The lessons each takes in 300 days (`PLACED_LESSONS`), within 15%; and that every rule about checks is reached by some run. |
| Two learners who forget between sittings, at 30 minutes four days a week | `ForgettingLearners` | That they complete fewer concepts, as `pace()` says beside the four-in-five figure. |

**Why the placed learner.** The rules about checks apply only when a new concept builds on a placed concept that was never quizzed. A learner who starts from nothing never has one, so before 1.15 the simulation never ran them, although the description of `_reviews_again` cited it. In the placed learner's sixteen runs a check is planned 394 times, comes alone 182 times, the next candidate takes the free slot in 44 plans and the reviews fill the goal in 137 (read again for 1.20). Promises (a), (b) and (e) hold in all sixteen; (d) holds except for the case of section 3.

**Why the forgetting learners.** The two learners the plan's promises were written for answer as well after a month as after a day. The model of forgetting is an assumption, not a measurement of real learners: the chance of a right answer is 30% (something wholly forgotten) plus what is known above that, and what is known falls to nine tenths over each scheduled interval since the concept was last quizzed. A struggling learner (right 70% of the time on the day of a quiz) completes 1 to 7 concepts in 300 days over six seeds, 4.8 on average; a strong one (90%) completes 90 to 103, 95.7 on average. Until 1.20 `pace()` quoted that range ("roughly 5 to 80"). It says so little about any one learner, and depends so much on the learner assumed, that the sentence now says only what the runs have in common: people forget, and complete fewer, perhaps far fewer. The promises hold for both learners.

**What is not pinned.** No test measures what one rule contributes on its own. The audit ran the simulation with single rules switched off (300 days, two learners, nothing placed, on the engine as it was then): without the weekly new concept the four-in-five learner completed 67, 34, 101 and 58 concepts where the plan then gave 71, 48, 115 and 67, so that rule earns its place; without one more review those runs broke no promise and moved two figures slightly (71 to 74, 48 to 49). Whether a rule that changes little should stay is the owner's decision, and was decided for 1.15: no policy changes. `SPEC-2.md` 2.3 records the measured reasons for the consolidation throttle, the weekly new concept and the order of overdue reviews.
