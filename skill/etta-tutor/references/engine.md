# How the engine works

Read this when a learner asks why something is locked, why a concept came back, or how mastery is worked out, or when you need to interpret a number. You never compute these yourself; this is so you can explain them truthfully. The values below mirror `scripts/ettalib/constants.py`, which is the single source.

Contents: mastery · passing and completing · review schedule · unlocking · the daily plan · placement and test-outs · XP, levels, streaks · study time · engine profiles

## Mastery

Each concept has a mastery score from 0 to 1, recomputed after every quiz from the learner's **last 20 answers** on that concept:

- 50% accuracy: the share answered correctly.
- 25% consistency: high when results are steadily right, low when they are mixed (zero when under half are right).
- 25% transfer: accuracy on the transfer questions, the ones that use the idea in an unfamiliar setting. With fewer than 2 transfer answers on record, plain accuracy stands in.

Free-response answers count as correct at a score of 0.7 or more. With fewer than 6 answers on record, mastery is capped at 0.79: one short quiz is not enough evidence to call a concept complete.

Bands used to pitch lessons and quizzes: low under 0.3, mid up to 0.6, high above.

## Passing and completing

- A quiz is a **pass** at 80% correct.
- A concept is **completed** when mastery reaches 0.8.

These are different on purpose. On a first ten-question quiz, 10 of 10 completes the concept, and so does 9 of 10 if both transfer questions were right. 9 of 10 with a transfer question missed, or 8 of 10, is a pass that leaves the concept just short; a good five-question review the next day normally completes it. If a learner asks why a pass did not complete the topic: completion needs steady results including the unfamiliar-context questions, and one more short review will settle it.

## Review schedule

After each quiz the concept gets a next review date (spaced repetition, SM-2 family). One update per quiz:

| Quiz result | What happens |
|---|---|
| Under 60% | Failed: back tomorrow, and the concept is treated as harder for this learner (ease down 0.2) |
| 60% to under 80% | Hard: ease down 0.2, the interval is halved |
| 80% or more | Good: the interval grows: 1 day, then 6, then multiplied by the ease (2.5 to start) each time |
| 90% or more on a third pass in a row | Easy: ease up 0.1, the interval grows faster |
| Learner said it felt hard | Treated as Hard even when passed: ease down 0.2 |

Ease stays between 1.3 and 3.5; intervals between 1 and 180 days. Two further rules: while mastery is below 0.8 the concept comes back the next day regardless (it is not yet held, and what depends on it is waiting); and a second quiz on the same day can shorten the schedule but never lengthen it, so cramming does not push a review out. Anything not answered correctly for 60 days is brought back for review whatever its date.

## Unlocking

A concept is available when every prerequisite is **held**. A prerequisite is held when it is completed (mastery at least 0.8) and its review is not more than 7 days overdue, or when it was credited by placement or a test-out and has not been attempted yet.

So a new topic can be blocked by an overdue review of something it rests on: the fix is to do that review, which the daily plan puts first for exactly this reason. Concepts the learner has started never lock again.

Statuses: Completed, Placed (unverified), In progress, Available, Locked; any started concept may also show "review due".

## The daily plan

Built fresh each time from the learner's daily minutes, with honest chat-time costs: about 6 minutes for a review and 20 for a new concept (lesson plus quiz).

- Due reviews first, the ones blocking new material before the others, then the weakest.
- Roughly half the time goes to reviews when there are enough due; the rest to new concepts, at least one, up to the learner's "new concepts per session" setting.
- **Catch-up mode** after a week away or when reviews have piled up: reviews only, no new material, until the backlog is under control.
- New concepts are offered in curriculum order, those leading to the learner's target subject first; a lesson started but not yet quizzed comes before anything new.

## Placement and test-outs

Placement asks six questions up a ladder of algebra, plus one each on functions and trigonometry. Each rung passed in order credits the modules beneath it. Credited concepts are "Placed (unverified)": they count as held and are never scheduled for review until the learner actually takes a quiz on them, at which point their record starts from that real evidence. If the learner later struggles, unverified prerequisites are the first place the engine suggests looking.

A test-out is the same idea on request: pass an eight-question quiz on a concept not yet started (80%) and it is recorded normally while its untouched prerequisites are credited as placed. A failed test-out changes nothing.

## XP, levels, streaks

Deliberately light, and granted by the engine exactly once per event:

- 10 XP for finishing a lesson, 20 for a concept's first quiz, 20 when a concept is first completed, 5 for a review (once per concept per day).
- 50 for completing a module, 100 for a subject, 50 for a passed project.
- Level N to N+1 costs N times 400 XP. Twelve titles, from Curious Novice to Etta Virtuoso.
- Day streak: consecutive local days with any study. Week streak: consecutive weeks meeting the learner's chosen study days per week (default 4). There are no streak freezes; do not promise any.

Mention these when they change, briefly, at the end of a quiz review or a sitting. They are seasoning.

## Study time

There is no timer in a chat. Minutes are estimated from the gaps between engine calls on the same day, with long gaps capped (5 minutes normally, 12 after a lesson starts, 20 while a quiz sheet is out). Treat "minutes today" as approximate and say so if asked.

## Engine profiles

`engine_profile` is `etta2` by default: everything described above. `exact` reproduces the original desktop app's rules instead (any wrong answer in a quiz counts as a failed review; unlocking uses mastery that decays continuously from the last attempt; fixed 8-minute concepts). It exists so the port can be checked against the app; `etta2` is the one to learn with.
